"""可选 Windows 离屏实测。需要与 probe_atlas_gpu.py 相同的设备、依赖及双图集。

python tools/probe_visibility_gpu.py SOURCE NEW_OUTPUT [--cutouts]
与 blender_atlas_visibility.py 约定相同的前后挡板、相机和坐标。独立投影，
不读取 Blender 渲染回执。只比较实际可见且在 UV 核心内的屏幕像素中心。
--cutouts 改用实例化矩形、透明裁切与随帧变化的材质坐标。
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
_SURFACE = gpu._HEADER + """
in vec2 uv;
flat in float objectID;
uniform int addressing;
layout(location=7) out vec4 screen;
void surface() {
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
_FRAGMENT = _SURFACE + "void main() { surface(); }"


# 同一个单位矩形按实例变换，裁切纹理取原始 UV，图集另取随时间变化的 UV。
_PANELS = dict(target=_RECTS["target"], A=(32, 32, 64, 80, 2), B=(64, 48, 96, 96, 2),
               C=(48, 48, 80, 96, 1), back=(32, 32, 64, 80, 6), full=(32, 32, 96, 96, 2))
_STACK = ("A", "C", "back")
_CUTOUTS = (
    ("clear", 3, (), 1.), ("faint", 3, ("A",), .4), ("half", 3, ("A",), .7),
    ("single", 3, ("A",), 1.), ("spread", 3, ("A", "B"), 1.),
    ("overlap", 3, _STACK, 1.), ("reverse", 3, _STACK[::-1], 1.),
    ("full", 3, ("full",), 1.), ("start", 1, _STACK, 1.), ("turn", 2, _STACK, 1.),
    ("subframe", 2.5, _STACK, 1.), ("return", 1, _STACK, 1.), ("target", 3, (), 1.))
_ALPHA = tuple(tuple((0., .25, .625, 1.)[(x+y) % 4] for x in range(4)) for y in range(4))
_INSTANCE_VERTEX = """#version 450
in vec2 corner;
in vec4 rect;
in float z, label, opacity;
uniform vec4 transformUV;
uniform vec2 offsetUV;
out vec2 uv, localUV;
flat out float objectID, maskOpacity;
void main() {
    vec2 xy = mix(rect.xy, rect.zw, corner);
    gl_Position = vec4((xy/64.0-1.0)*z, (100.1*z-20.0)/99.9, z);
    localUV = corner;
    objectID = label;
    maskOpacity = opacity;
    float c = transformUV.z, s = transformUV.w;
    uv = mat2(c, s, -s, c)*(corner*transformUV.xy)+offsetUV;
}
"""
_CUTOUT_FRAGMENT = _SURFACE + """
in vec2 localUV;
flat in float maskOpacity;
uniform sampler2D maskImage;
void main() {
    // Evaluate implicit derivatives before any non-uniform discard.
    surface();
    float alpha = textureLod(maskImage, localUV, 0.0).a;
    if (maskOpacity >= 0.0 && alpha*maskOpacity <= 0.5) discard;
}
"""


def _animated(frame):
    """三帧线性关键帧。先插值角度，之后再算旋转矩阵。"""
    keys = ((1, 1, 0, 0, 0), (1.25, .75, 30, .125, -.25), (8, 1, 0, .970703125, .03125))
    i = min(int(frame)-1, 1)
    sx, sy, angle, u, v = (a+(frame-i-1)*(b-a) for a, b in zip(keys[i], keys[i+1]))
    return (sx, sy), angle, (u, v)


def _cases(cutouts):
    if cutouts:
        for name, frame, blockers, opacity in _CUTOUTS:
            yield dict(name=name, frame=frame, occluders=blockers, extension="REPEAT", opacity=opacity,
                       cut_target=name == "target", mapping=_animated(frame))
    else:
        for name, blockers, extension in _CASES:
            yield dict(name=name, occluders=blockers, extension=extension, mapping=_mapping(name))


def _mask_texture(ctx, mgl, np, program, unit):
    pixels = np.ones((4, 4, 4), np.float32)
    pixels[..., 3] = _ALPHA
    texture = ctx.texture((4, 4), 4, pixels.tobytes(), dtype="f4")
    texture.repeat_x = texture.repeat_y = False
    texture.filter = mgl.NEAREST, mgl.NEAREST
    texture.use(unit)
    program["maskImage"].value = unit
    gpu._check(texture.read() == pixels.tobytes() and texture.filter == (mgl.NEAREST, mgl.NEAREST)
               and not texture.repeat_x and not texture.repeat_y, "透明裁切纹理设置或读回错误")
    return texture


class _InstanceBatch:
    """同一顶点缓冲，保留输入的实例绘制顺序以验证深度测试。"""

    def __init__(self, ctx, np, program, quad, case):
        (sx, sy), angle, translation = case["mapping"]
        program["transformUV"].value = sx, sy, cos(radians(angle)), sin(radians(angle))
        program["offsetUV"].value = translation
        instances = []
        for name in (*case["occluders"], "target"):
            masked = case["cut_target"] if name == "target" else name != "full"
            instances.append((*_PANELS[name], tuple(_PANELS).index(name)+1, case["opacity"] if masked else -1.))
        buf = ctx.buffer(np.asarray(instances, np.float32))
        self.vao = ctx.vertex_array(program, [(quad, "2f", "corner"),
                                             (buf, "4f 1f 1f 1f /i", "rect", "z", "label", "opacity")])
        self.count = len(instances)

    def render(self, vertices):
        self.vao.render(vertices=vertices, instances=self.count)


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


def _regions(name, cutout):
    """用整数屏幕矩形独立核算每个最近邻纹素的覆盖。"""
    a, b, c, d, _ = (_PANELS if cutout else _RECTS)[name]
    if not cutout or name == "full" or (name == "target" and not cutout["cut_target"]):
        yield a, b, c, d
        return
    w, h = (c-a)//4, (d-b)//4
    for y, row in enumerate(_ALPHA):
        for x, alpha in enumerate(row):
            if alpha*cutout["opacity"] > .5:
                yield a+x*w, b+y*h, a+(x+1)*w, b+(y+1)*h


def _expected(np, order, cutout=None):
    panels = _PANELS if cutout else _RECTS
    labels = np.zeros((128, 128), np.uint8)
    depth = np.ones((128, 128))
    for name in sorted(order, key=lambda k: -panels[k][4]):
        z = panels[name][4]
        for a, b, c, d in _regions(name, cutout):
            labels[b:d, a:c] = tuple(panels).index(name)+1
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
    cutout = case if "cut_target" in case else None
    panels = _PANELS if cutout else _RECTS
    labels, expected = _expected(np, order, cutout)
    actual = read[7][..., 2]
    depth_gap = float(abs(depth-expected).max())
    gpu._check(np.array_equal(labels, actual) and depth_gap < 2e-6, "深度或最前层身份不符")
    visible = actual == 1
    counts = {name: int((actual == tuple(panels).index(name)+1).sum()) for name in order}
    owners, values, scope = _samples(np, read, visible, case["extension"], core, tags)
    count = int((owners > 0).sum())
    total = sum((c-a)*(d-b) for a, b, c, d in _regions("target", cutout))
    row = dict(case, **scope, valid_pixels=count, visible_pixels=len(values), occluded_pixels=total-len(values),
               depth_gap=depth_gap, front_pixels=counts)
    if cutout:
        row.update(target_pixels=total, instances_drawn=len(order))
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


def _check_cutouts(np, rows, tables):
    for af in (1, 4, 16):
        cases = {r["name"]: r for r in rows if r["anisotropy"] == af}
        gpu._check(len(cases) == len(_CUTOUTS) and all(r["actual_anisotropy"] == [af] for r in cases.values()),
                   "透明裁切对照缺项或过滤降级")
        counts = [cases[k]["visible_pixels"] for k in ("clear", "faint", "half", "single", "spread", "full", "target")]
        gpu._check(counts == [4096, 4096, 3712, 3328, 2560, 0, 2048], "透明裁切覆盖不符")
        gpu._check(cases["overlap"]["front_pixels"] == cases["reverse"]["front_pixels"]
                   and cases["overlap"]["front_pixels"]["back"] == 0, "遮挡顺序或后方深度异常")
        gpu._check(cases["start"]["lod_range"] == cases["return"]["lod_range"], "回到起始帧后层级不同")
        if af == 1:
            sequence = [cases[k]["lod_range"] for k in ("start", "turn", "subframe", "overlap")]
            gpu._check(all(a[1] < b[0] for a, b in zip(sequence, sequence[1:])), "动态层级对照异常")
    gpu._check(np.array_equal(tables["start"], tables["return"]), "回到起始帧后着色不同")
    clear = tables["clear"]
    x, y = clear[:, :2].astype(int).T
    for case in _cases(True):
        if case["frame"] == 3:
            labels, _ = _expected(np, ["target", *case["occluders"]], case)
            gpu._check(np.array_equal(clear[labels[y, x] == 1], tables[case["name"]]),
                       "裁切或实例遮挡改变了保留点的着色")


def probe(source, output, *, cutouts=False):
    tables = {}

    def run(ctx, gl, mgl, np, pixels, tags, core):
        shaders = (_INSTANCE_VERTEX, _CUTOUT_FRAGMENT) if cutouts else (_VERTEX, _FRAGMENT)
        program, textures, report = gpu._setup(ctx, gl, mgl, np, pixels, tags, *shaders)
        if cutouts:
            mask = _mask_texture(ctx, mgl, np, program, len(textures))
            quad = ctx.buffer(np.asarray([(0, 0), (1, 0), (1, 1), (0, 0), (1, 1), (0, 1)], np.float32))
            report.update(mask=dict(alpha=_ALPHA, filter="NEAREST", extension="EXTEND", uv="ORIGINAL",
                                    keep="alpha * opacity > 0.5"), instanced=True)
        ctx.enable(mgl.DEPTH_TEST)
        ctx.depth_func = "<"
        frame = ctx.framebuffer([ctx.texture((128, 128), 4, dtype="f4") for _ in range(8)],
                                depth_attachment=ctx.depth_renderbuffer((128, 128)))
        footprint, timer = gpu._model(), ctx.query(time=True)
        rows, boards = [], []
        for spec in _cases(cutouts):
            name, extension = spec["name"], spec["extension"]
            if cutouts:
                vao = _InstanceBatch(ctx, np, program, quad, spec)
                vertices = 6
                mask.use(len(textures))
            else:
                # 最近挡板先画，目标随后，后挡板最后。关闭深度测试会改变最前层。
                order = sorted(("target", *spec["occluders"]), key=lambda k: _RECTS[k][4])
                verts = _vertices(order, spec["mapping"])
                vertices = len(verts)
                buf = ctx.buffer(np.asarray(verts, np.float32))
                vao = ctx.vertex_array(program, [(buf, "4f 2f 1f", "clip", "mapped", "label")])
            _set_wrap(gl, textures, extension)
            program["addressing"].value = tuple(_WRAP).index(extension)
            for af in (1, 4, 16):
                case = dict(spec, anisotropy=af)
                read = gpu._draw(ctx, gl, np, frame, textures, vao, case, timer, vertices, 1)
                depth = np.frombuffer(frame.read(attachment=-1, components=1, dtype="f4"), np.float32).reshape(128, 128)
                row, values, owners = _measure(np, read, depth, case, core, tags, footprint)
                rows.append(row)
                if af == 1:
                    tables[name] = values
                strip = gpu._strip(np, read)
                strip[np.tile(owners == 0, (1, 4))] = 0
                boards.append(strip)
        if cutouts:
            _check_cutouts(np, rows, tables)
        else:
            _check_controls(np, rows, tables)
        return dict(report, rows=rows, rectangles=_PANELS if cutouts else _RECTS,
                    depth_test="LESS", depth_readback=True), boards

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
    parser.add_argument("--cutouts", action="store_true", help="实测透明裁切、实例遮挡与动态映射")
    args = parser.parse_args()
    result = probe(args.source, args.output, cutouts=args.cutouts)
    print(result["device"]["GL_RENDERER"], len(result["rows"]), "rows", args.output/"report.json")
