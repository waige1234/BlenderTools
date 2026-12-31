"""可选 Windows 离屏实测。需要与 probe_atlas_gpu.py 相同的设备、依赖及双图集。

python tools/probe_visibility_gpu.py SOURCE NEW_OUTPUT
与 blender_atlas_visibility.py 约定相同的前后挡板、相机和坐标。独立投影，
不读取 Blender 渲染回执。只比较实际可见且在 UV 核心内的屏幕像素中心。
"""

import argparse
import ctypes as ct
from hashlib import sha256
from math import cos, radians, sin
from pathlib import Path

if __package__:
    from . import probe_atlas_gpu as gpu
else:
    import probe_atlas_gpu as gpu


# 128²，焦距等于横向传感器宽度。屏幕矩形半开，深度为正的相机轴向距离。
_RECTS = dict(target=(32, 32, 96, 96, 4), A=(32, 32, 72, 96, 2), B=(64, 48, 96, 80, 1),
              back=(32, 32, 96, 96, 6), full=(32, 32, 96, 96, 3))
_WRAP = dict(REPEAT=0x2901, MIRROR=0x8370, EXTEND=0x812F, CLIP=0x812D)
_BOTH = ("A", "B", "back")
# 前九项对应 Blender 场景。整块平移 -1 后，同一屏幕列在主块内对照几种边界采样。
_CASES = (("clear", (), "REPEAT"), ("left", ("A",), "REPEAT"), ("right", ("B",), "REPEAT"),
          ("overlap", _BOTH, "REPEAT"), ("mirror", _BOTH, "MIRROR"), ("extend", _BOTH, "EXTEND"),
          ("behind", ("back",), "REPEAT"), ("full", ("full",), "REPEAT"), ("coarse", (), "REPEAT"),
          ("clip", _BOTH, "CLIP"), ("coarse_local", (), "REPEAT"), ("coarse_extend", (), "EXTEND"),
          ("coarse_mirror", (), "MIRROR"), ("coarse_clip", (), "CLIP"),
          ("coarse_left", ("A",), "REPEAT"), ("coarse_overlap", _BOTH, "REPEAT"))
_VERTEX = """#version 450
in vec4 clip;
in vec2 mapped;
in float label;
out vec2 uv;
flat out float objectID;
void main() { gl_Position = clip; uv = mapped; objectID = label; }
"""
_FRAGMENT = gpu._HEADER + """
in vec2 uv;
flat in float objectID;
uniform int addressing;
layout(location=7) out vec4 screen;
void main() {
    // Only the owner lookup uses a folded index. Native filtering always sees unwrapped UVs.
    vec2 p = floor(uv*128.0);
    if (addressing == 0) p = mod(p,128.0);
    else if (addressing == 1) p = 127.5-abs(mod(p,256.0)-127.5);
    else p = clamp(p,0.0,127.0);
    sampleAtlas(uv, ivec2(p));
    gradient = vec4(dFdx(uv),dFdy(uv));
    screen = vec4(uv,objectID,textureQueryLod(weights,uv).x);
    if (addressing == 3) {
        // Transparent black has no owner. Border taps also attenuate a level ramp.
        influence.b += 1.0-dot(influence.rgb,vec3(1.0));
        influence.a = screen.a;
    }
}
"""


def _mapping(name):
    if name.startswith("coarse"):
        return (8, 1), 0, (.970703125 if name == "coarse" else -.029296875, .03125)
    return (1.25, .75), 30, (.125, -.25)


def _uv(mapping, u, v):
    (sx, sy), angle, (tx, ty) = mapping
    c, s = cos(radians(angle)), sin(radians(angle))
    return (sx*c*u-sy*s*v+tx, sx*s*u+sy*c*v+ty)


def _vertices(order, mapping):
    out = []
    for name in order:
        a, b, c, d, z = _RECTS[name]
        for u, v in ((0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1)):
            x, y = a+(c-a)*u, b+(d-b)*v
            out.append(((x/64-1)*z, (y/64-1)*z, (100.1*z-20)/99.9, z,
                        *_uv(mapping, u, v), tuple(_RECTS).index(name)+1))
    return out


def _expected(np, order):
    labels = np.zeros((128, 128), np.uint8)
    depth = np.ones((128, 128))
    for name in sorted(order, key=lambda k: -_RECTS[k][4]):
        a, b, c, d, z = _RECTS[name]
        labels[b:d, a:c] = tuple(_RECTS).index(name)+1
        depth[b:d, a:c] = 100*(z-.1)/(99.9*z)
    return labels, depth


def _set_wrap(gl, textures, extension):
    mode = _WRAP[extension]
    for i, tex in enumerate(textures):
        tex.use(i)
        for token in (0x2802, 0x2803):  # TEXTURE_WRAP_S / T
            gl.lib.glTexParameteri(gpu._TARGET, token, mode)
            value = ct.c_int()
            gl.lib.glGetTexParameteriv(gpu._TARGET, token, ct.byref(value))
            gpu._check(value.value == mode, "寻址设置未生效")


def _address(i, extension):
    if extension == "REPEAT":
        return i % 128
    if extension == "MIRROR":
        t = i % 256
        return min(t, 255-t)
    if extension == "CLIP" and not 0 <= i < 128:
        return -1
    return min(127, max(0, i))


def _samples(np, read, mask, extension, core, tags):
    """保留原生浮点回读。未命中、挡住的点不入表，非核心点没有隔离参考。"""
    xy = np.argwhere(mask)[:, ::-1]
    uv = read[7][mask, :2]
    indices = np.floor(uv*128).astype(int)
    cell = np.array([[_address(int(v), extension) for v in pair] for pair in indices], int).reshape(-1, 2)
    outside = np.any(cell < 0, axis=1)
    x, y = cell.T
    owners = np.zeros_like(core)
    owners[mask] = np.where(outside, 0, core[y, x])
    members = np.where(outside, 0, tags[y, x])
    values = np.column_stack((xy, owners[mask], members, uv, cell, *(read[k][mask] for k in (4, 0, 1, 2, 3, 5))))
    return owners, values.astype(np.float32), dict(clipped_pixels=int(outside.sum()),
        margin_pixels=int(((owners[mask] == 0) & (members > 0)).sum()),
        blank_pixels=int(((members == 0) & ~outside).sum()))


def _measure(np, read, depth, case, core, tags, footprint):
    order = ["target", *case["occluders"]]
    labels, expected = _expected(np, order)
    actual = read[7][..., 2]
    depth_gap = float(abs(depth-expected).max())
    gpu._check(np.array_equal(labels, actual) and depth_gap < 2e-6, "深度或最前层身份不符")
    visible = actual == 1
    counts = {name: int((actual == tuple(_RECTS).index(name)+1).sum()) for name in order}
    owners, values, scope = _samples(np, read, visible, case["extension"], core, tags)
    count = int((owners > 0).sum())
    row = dict(case, **scope, valid_pixels=count, visible_pixels=len(values), occluded_pixels=4096-len(values),
               depth_gap=depth_gap, front_pixels=counts)
    gpu._check(count+sum(scope.values()) == len(values), "可见像素数不符")
    if not len(values):
        return dict(row, lod_range=None), values, owners
    xy = values[:, :2].astype(np.float64)
    base = (xy+.5-32)/64
    uv = _uv(case["mapping"], *base.T)
    uv_gap = float(abs(np.column_stack(uv)-values[:, 4:6]).max())
    dx = [v/64 for v in _uv((case["mapping"][0], case["mapping"][1], (0, 0)), 1, 0)]
    dy = [v/64 for v in _uv((case["mapping"][0], case["mapping"][1], (0, 0)), 0, 1)]
    grad_gap = float(abs(read[6][visible]-np.array(dx+dy)).max())
    gpu._check(uv_gap < 2e-6 and grad_gap < 2e-6, "UV 映射或原生屏幕导数不符")
    model = footprint(dx, dy, [128, 128], case["anisotropy"])["lod"]
    lod = values[:, 11].astype(np.float64)
    row.update(dx=dx, dy=dy, max_uv_gap=uv_gap, max_derivative_gap=grad_gap, predicted_lod=model,
               max_lod_gap=float(abs(lod-model).max()), max_query_gap=float(abs(lod-read[7][visible, 3]).max()),
               lod_source="QUERY" if case["extension"] == "CLIP" else "RAMP")
    row = gpu._row(np, row, read, owners) if count else dict(row, lod_range=None)
    if case["name"].startswith("coarse") and not case["occluders"]:
        # 屏幕 x=32、核心首列，远离上下边界与内部成员分界。
        left = np.zeros_like(owners)
        left[40:80, 32] = owners[40:80, 32]
        gpu._check((left == 1).sum() == 40, "接缝复核列不完整")
        row["seam"] = gpu._row(np, {}, read, left)
    return row, values, owners


def _check_controls(np, rows, tables):
    for af in (1, 4, 16):
        cases = {r["name"]: r for r in rows if r["anisotropy"] == af}
        gpu._check(len(cases) == len(_CASES) and cases["full"]["visible_pixels"] == 0 and
                   cases["overlap"]["front_pixels"] == dict(target=768, A=2304, B=1024, back=0),
                   "遮挡对照缺项")
        if af == 1:
            for name in ("coarse", "coarse_local", "coarse_mirror", "coarse_extend"):
                seam = cases[name]["seam"]
                repeat = name in ("coarse", "coarse_local")
                gpu._check(seam["foreign_pixels"] == (40 if repeat else 0), "跨边界供体对照不符")
                gpu._check((seam["interference"]["angle_deg"]["max"] > .01) == repeat,
                           "法线跨边界混合未复现")
    gpu._check(np.array_equal(tables["clear"], tables["behind"]), "后方遮挡影响了可见着色")
    source = tables["coarse_local"]
    for name, blockers, _ in _CASES:
        if name not in ("coarse_left", "coarse_overlap"):
            continue
        labels, _ = _expected(np, ["target", *blockers])
        x, y = source[:, :2].astype(int).T
        gpu._check(np.array_equal(source[labels[y, x] == 1], tables[name]), "遮挡改变了可见核心的着色")
    a, b = tables["coarse"], tables["coarse_local"]
    gpu._check(np.array_equal(a[:, 6:], b[:, 6:]) and np.array_equal(a[:, 4]-1, b[:, 4]),
               "整块平移改变了重复寻址")


def probe(source, output):
    tables = {}

    def run(ctx, gl, mgl, np, pixels, tags, core):
        program, textures, report = gpu._setup(ctx, gl, mgl, np, pixels, tags, _VERTEX, _FRAGMENT)
        ctx.enable(mgl.DEPTH_TEST)
        ctx.depth_func = "<"
        frame = ctx.framebuffer([ctx.texture((128, 128), 4, dtype="f4") for _ in range(8)],
                                depth_attachment=ctx.depth_renderbuffer((128, 128)))
        footprint, timer = gpu._model(), ctx.query(time=True)
        rows, boards = [], []
        for name, blockers, extension in _CASES:
            mapping = _mapping(name)
            # 最近挡板先画，目标随后，后挡板最后。关闭深度测试会改变最前层。
            order = sorted(("target", *blockers), key=lambda k: _RECTS[k][4])
            verts = _vertices(order, mapping)
            buf = ctx.buffer(np.asarray(verts, np.float32))
            vao = ctx.vertex_array(program, [(buf, "4f 2f 1f", "clip", "mapped", "label")])
            _set_wrap(gl, textures, extension)
            program["addressing"].value = tuple(_WRAP).index(extension)
            for af in (1, 4, 16):
                case = dict(name=name, occluders=blockers, extension=extension, anisotropy=af, mapping=mapping)
                read = gpu._draw(ctx, gl, np, frame, textures, vao, case, timer, len(verts), 1)
                depth = np.frombuffer(frame.read(attachment=-1, components=1, dtype="f4"), np.float32).reshape(128, 128)
                row, values, owners = _measure(np, read, depth, case, core, tags, footprint)
                rows.append(row)
                if af == 1:
                    tables[name] = values
                strip = gpu._strip(np, read)
                strip[np.tile(owners == 0, (1, 4))] = 0
                boards.append(strip)
        _check_controls(np, rows, tables)
        return dict(report, rows=rows, rectangles=_RECTS, depth_test="LESS", depth_readback=True), boards

    def write(np, folder):
        # 每个键为 AF1 的一组，左下原点，先行后列。仅 core>0 时有隔离参考。
        path = folder/"samples.npz"
        with path.open("xb") as handle:
            np.savez_compressed(handle, **tables)
        with np.load(path, allow_pickle=False) as saved:
            gpu._check(set(saved.files) == set(tables) and all(np.array_equal(saved[k], v) for k, v in tables.items()),
                       "核心样本回读不一致")
        return dict(samples=dict(file=path.name, sha256=sha256(path.read_bytes()).hexdigest(), anisotropy=1,
                    columns=["x", "y", "core", "padded_owner", "u", "v", "i", "j", "member1", "member2",
                             "background", "lod"] + [k+"_"+v for k in gpu._NAMES for v in ("ao", "nx", "ny", "nz")]
                    + [k+"_light" for k in gpu._NAMES], dtype="float32", isolated_requires="core > 0"))

    return gpu.probe(source, output, run=run, write=write)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = probe(args.source, args.output)
    print(result["device"]["GL_RENDERER"], len(result["rows"]), "rows", args.output/"report.json")
