"""在已知双三角形上核对 Blender 实测相机和原生 GL 投影、隐式选层、明暗。

python tools/probe_camera_gpu.py SOURCE CAMERA_RESULT NEW_OUTPUT
SOURCE 同 probe_atlas_gpu.py。CAMERA_RESULT 需来自 blender_atlas_camera.py。
只计 UV 落在原始核心纹素内的屏幕像素。轮廓保留，不模拟多重采样抗锯齿。
"""

import argparse
from hashlib import sha256
import json
from math import cos, radians, sin
from pathlib import Path

if __package__:
    from . import probe_atlas_gpu as gpu, review_atlas_camera as camera
else:
    import probe_atlas_gpu as gpu
    import review_atlas_camera as camera


_VERTEX = """#version 450
in vec4 clip;
in vec2 coords;
out vec2 projected;
void main() { gl_Position = clip; projected = coords; }
"""
_FRAGMENT = gpu._HEADER + """
in vec2 projected;
layout(location=7) out vec4 screen;
void main() {
    sampleAtlas(projected, ivec2(floor(projected*textureSize(raw, 0))));
    gradient = vec4(dFdx(projected), dFdy(projected));
    screen = vec4(projected, textureQueryLod(weights, projected).x, 1.0);
}
"""


def _vertices(setup, width, height):
    """使用相同的水平传感器、近远裁面与平面旋转。GL 完成裁剪和透视校正插值。"""
    _, kind, z, tilt, shift = setup
    angle = radians(tilt)
    vertices = []
    for s, t, u, v in ((-1, -1, .125, .1875), (1, -1, .875, .0625),
                       (1, 1, .9375, .625), (-1, 1, .1875, .75)):
        x, y = shift+cos(angle)*s, t*width/height
        d = z+sin(angle)*s
        if kind == "PERSP":
            clip = (2*x, 2*y, (100.1*d-20)/99.9, d)
        else:
            clip = (x/2, y/2, (2*d-100.1)/99.9, 1)
        vertices.append((*clip, u, v))
    return [vertices[i] for i in (0, 1, 2, 0, 2, 3)]


def _reference(np, setup, raw, w, h):
    # Blender 图中蓝色代表覆盖，RG 为 UV。解析导数用于模型预测。
    rgb = np.frombuffer(raw, np.uint8).reshape(h, w, 3)[::-1]
    mask = rgb[..., 2] >= 128
    values = np.zeros((h, w, 6))
    for y, x in np.argwhere(mask):
        point = camera._intersection(setup, int(x), int(y))
        values[y, x] = (*point["uv"], *point["dx"], *point["dy"])
    return rgb, mask, values


def _compare(np, footprint, read, reference, case, core):
    rgb, mask, values = reference
    screen = read[7]
    covered = screen[..., 3] > .5
    gpu._check(np.array_equal(covered, mask), "屏幕覆盖与 Blender 不符")
    uv = screen[..., :2].astype(np.float64)
    uv_gap = float(abs(uv[mask]-values[mask, :2]).max())
    rgb_gap = float(abs(uv[mask]*rgb[mask, 2:]-rgb[mask, :2]).max())
    gpu._check(uv_gap < 1e-5 and rgb_gap <= 1, "屏幕 UV 与解析交点或 Blender 实测不符")
    # 归属按基础纹素取整。距离归属边界 0.002 个纹素内可能受浮点舍入影响，单列并排除。
    def owner(u):
        x, y = np.floor(u*128).astype(int).transpose(2, 0, 1)
        return core[y, x]

    labels = owner(uv)
    uncertain = np.zeros_like(mask)
    for x in (-1, 1):
        for y in (-1, 1):
            offsets = np.array([x, y])*.002/128
            uncertain |= mask & (owner(np.where(mask[..., None], uv+offsets, 0)) != labels)
    owners = np.where(mask & ~uncertain, labels, 0)
    valid = owners > 0
    gpu._check(valid.any() and np.all(owner(values[..., :2])[valid] == labels[valid]), "核心归属不符")
    row = gpu._row(np, case, read, owners)
    xy = np.argwhere(valid)[:, ::-1]
    lod = read[4][..., 3][valid].astype(np.float64)
    observed, expected = read[6][valid].astype(np.float64), values[valid, 2:]
    row.update(covered_pixels=int(mask.sum()), mask_mismatch=0, max_uv_gap=uv_gap, max_rgb_gap=rgb_gap,
               outside_core=int((mask & ~uncertain & (labels == 0)).sum()), uncertain=int(uncertain.sum()),
               max_derivative_gap=float(abs(observed-expected).max()),
               max_query_gap=float(abs(screen[valid, 2]-lod).max()))
    for key, gradients in (("analytic", expected), ("screen", observed)):
        predicted = np.array([footprint(g[:2], g[2:], (128, 128), case["anisotropy"])["lod"]
                              for g in gradients])
        gap = abs(predicted-lod)
        i = int(gap.argmax())
        row[key] = dict(lod_range=[float(predicted.min()), float(predicted.max())],
                        gap=gpu._stats(np, gap, xy), worst_lod=float(lod[i]), predicted=float(predicted[i]))
    return row, owners


def _camera_hashes(folder):
    paths = ["receipt.json"]+[setup[0]+"/main.png" for setup in camera.SETUPS]
    return {name: sha256((folder/name).read_bytes()).hexdigest() for name in paths}


def probe(source, folder, output):
    folder = Path(folder).resolve()
    before = _camera_hashes(folder)
    receipt = json.loads((folder/"receipt.json").read_bytes())
    camera.review(folder, receipt)

    def run(ctx, gl, mgl, np, pixels, tags, core):
        program, textures, report = gpu._setup(ctx, gl, mgl, np, pixels, tags, _VERTEX, _FRAGMENT)
        footprint, timer = gpu._model(), ctx.query(time=True)
        rows, boards = [], []
        for setup, item in zip(camera.SETUPS, receipt["cases"], strict=True):
            w, h = item["size"]
            raw = camera.decode((folder/setup[0]/"main.png").read_bytes(), w, h)
            reference = _reference(np, setup, raw, w, h)
            buf = ctx.buffer(np.array(_vertices(setup, w, h), np.float32))
            vao = ctx.vertex_array(program, [(buf, "4f 2f", "clip", "coords")])
            frame = ctx.framebuffer([ctx.texture((w, h), 4, dtype="f4") for _ in range(8)])
            for af in (1, 4, 16):
                case = dict(name=setup[0], size=[w, h], anisotropy=af)
                read = gpu._draw(ctx, gl, np, frame, textures, vao, case, timer, 6, 1)
                row, owners = _compare(np, footprint, read, reference, case, core)
                rows.append(row)
                # 不拉伸相机图。每格为 160×128，画面左下对齐，空白及非核心区填黑。
                strip = np.zeros((128, 4, 160, 5), np.float32)
                fields = gpu._strip(np, read)
                fields[np.tile(owners == 0, (1, 4))] = 0
                strip[:h, :, :w] = fields.reshape(h, 4, w, 5)
                boards.append(strip.reshape(128, -1, 5))
        gpu._check(before == _camera_hashes(folder), "相机证据已改变")
        return dict(report, rows=rows, camera_sha256=before, camera_build=receipt["build"],
                    cell_size=[160, 128], boundary_texels=.002), boards

    return gpu.probe(source, output, run=run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "camera", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    result = probe(args.source, args.camera, args.output)
    print(result["device"]["GL_RENDERER"], len(result["rows"]), "rows", args.output/"report.json")
