"""可选离屏验证。用现有图集对照真实隐式选层、各向异性与 BC 压缩。

python tools/probe_atlas_gpu.py SOURCE NEW_OUTPUT
仅在独立进程运行。需要 Windows、ModernGL、NumPy、OpenGL 4.5、S3TC 和 16 倍各向异性。
SOURCE 为双矩形烘焙结果目录，含 ao_4.png、normal_4.png 及其 .profile.json。
不打开 Blender 或窗口。只比较实际采到的核心纹素中心，不对连续域作保证。
"""

import argparse
import ctypes as ct
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter


_SIZE = 128
_BC1, _BC3 = 0x83F0, 0x83F3  # COMPRESSED_RGB_S3TC_DXT1_EXT / COMPRESSED_RGBA_S3TC_DXT5_EXT
_TARGET = 0x0DE1  # TEXTURE_2D
_NAMES = ("isolated", "raw", "byte", "bc")
_FILES = tuple(k + ext for k in ("ao_4", "normal_4") for ext in (".png", ".profile.json"))


def _model():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from BlenderTools._atlas_projection import footprint
        return footprint
    finally:
        sys.path.pop(0)


def _check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def _cases():
    for distance in (1, 2, 4, 2**2.5, 8):
        for ratio in (1, 8):
            for af in (1, 4, 16):
                yield dict(distance=distance, aspect=ratio, anisotropy=af,
                           dx=[distance*ratio/_SIZE, 0], dy=[0, distance/_SIZE])


def _hashes(source):
    return {name: sha256((source/name).read_bytes()).hexdigest() for name in _FILES}


def _load(source, np):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from BlenderTools._atlas_edges import _scan, _unpack
    finally:
        sys.path.pop(0)
    inputs = []
    for name in ("ao_4", "normal_4"):
        profile = json.loads((source/(name+".profile.json")).read_bytes())
        core, w, h, p = _unpack(profile)
        _check((w, h, p) == (_SIZE, _SIZE, 4) and set(core) == {0, 1, 2}, "需要指定样例的双成员覆盖")
        buf = {}
        info = _scan(source/(name+".png"), core, w, h, p, 0, 1, buffers=buf)
        _check(info["status"] == "PASS" and all(info[k] == profile[k] for k in ("png_sha256", "core_sha256")),
               "图集或供体与回执不符")
        inputs.append((core, buf["members"], np.frombuffer(buf["pixels"], np.uint8).reshape(h, w, 3)))
    (core, members, ao), (owners, tags, normal) = inputs
    _check(core == owners and members == tags and np.all(ao == ao[..., :1]), "归属不一致或 AO 非灰度")
    pixels = np.concatenate((ao[..., :1], normal), axis=2).astype(np.float32)/255
    return pixels, np.frombuffer(members, np.uint8).reshape(h, w), np.frombuffer(core, np.uint8).reshape(h, w)


def _mips(np, pixels, tags):
    """线性 BOX 在压缩前统一生成。参考颜色预乘各自归属，权重与颜色走相同的过滤。"""
    masks = np.stack([tags == i for i in (1, 2, 0)], axis=2).astype(np.float32)
    packed = np.concatenate((pixels, pixels*masks[..., :1], pixels*masks[..., 1:2], masks), axis=2)
    for level in range(_SIZE.bit_length()):
        size = len(packed)
        weights = np.full((size, size, 4), level, np.float32)
        weights[..., :3] = packed[..., 12:]
        raw = packed[..., :4]
        byte = np.floor(raw*255+.5).astype(np.uint8)
        yield dict(raw=raw, member1=packed[..., 4:8], member2=packed[..., 8:12], weights=weights,
                   rgb8=byte, ao_bc=np.repeat(byte[..., :1], 3, axis=2), normal_bc=byte[..., 1:])
        if size > 1:
            packed = packed.reshape(size//2, 2, size//2, 2, -1).mean(axis=(1, 3))


class _GL:
    """ModernGL 负责上下文。压缩上传和回读使用当前上下文的原生接口。"""

    def __init__(self):
        self.lib = ct.WinDLL("opengl32.dll")
        self.current = self.lib.wglGetCurrentContext
        self.current.restype = ct.c_void_p
        _check(not self.current(), "已有活动 WGL 上下文，请用独立进程")

    def prepare(self):
        gl = self.lib
        for name in ("glTexImage2D", "glTexParameteri", "glTexParameterf", "glGetTexParameterfv",
                     "glPixelStorei", "glGetTexLevelParameteriv"):
            getattr(gl, name).restype = None
        gl.wglGetProcAddress.restype = ct.c_void_p
        gl.wglGetProcAddress.argtypes = [ct.c_char_p]
        ptr = gl.wglGetProcAddress(b"glGetCompressedTexImage")
        _check(ptr and ptr > 3 and ptr != ct.c_void_p(-1).value, "无法回读压缩块")
        self.blocks = ct.WINFUNCTYPE(None, ct.c_uint, ct.c_int, ct.c_void_p)(ptr)
        gl.glTexImage2D.argtypes = [ct.c_uint] + [ct.c_int]*5 + [ct.c_uint, ct.c_uint, ct.c_void_p]
        gl.glPixelStorei(0x0CF5, 1)  # UNPACK_ALIGNMENT

    def upload(self, texture, name, level, image):
        gl = self.lib
        texture.use(0)
        fmt = dict(ao_bc=_BC1, normal_bc=_BC3, rgb8=0x8058).get(name, 0x8814)  # RGBA8 / RGBA32F
        n = len(image)
        gl.glTexParameteri(_TARGET, 0x813D, _SIZE.bit_length()-1)  # MAX_LEVEL
        gl.glTexImage2D(_TARGET, level, fmt, n, n, 0, 0x1907 if image.shape[2] == 3 else 0x1908,
                        0x1406 if image.dtype.kind == "f" else 0x1401, image.ctypes.data)

        def param(token):
            v = ct.c_int()
            gl.glGetTexLevelParameteriv(_TARGET, level, token, ct.byref(v))
            return v.value

        compressed = fmt in (_BC1, _BC3)
        _check(param(0x1003) == fmt and param(0x86A1) == int(compressed), "压缩状态或纹理格式不符")
        if compressed:
            size = param(0x86A0)
            _check(size == ((n+3)//4)**2*(8 if fmt == _BC1 else 16), "压缩块数量不符")
            raw = ct.create_string_buffer(size)
            self.blocks(_TARGET, level, raw)
            _check(gl.glGetError() == 0, "读取压缩块失败")
            return dict(level=level, size=n, format=hex(fmt), compressed=True, bytes=size,
                        sha256=sha256(raw).hexdigest())

    def bind(self, texture, unit, af):
        texture.use(unit)
        self.lib.glTexParameterf(_TARGET, 0x84FE, ct.c_float(af))
        value = ct.c_float()
        self.lib.glGetTexParameterfv(_TARGET, 0x84FE, ct.byref(value))
        _check(value.value == af, "各向异性设置未生效")
        return value.value


_VERTEX = """#version 450
void main() {
    gl_Position = vec4(gl_VertexID == 1 ? 3 : -1, gl_VertexID == 2 ? 3 : -1, 0, 1);
}
"""
_HEADER = """#version 450
uniform sampler2D raw, rgb8, ao_bc, normal_bc, member1, member2, weights;
layout(location=0) out vec4 isolated;
layout(location=1) out vec4 full;
layout(location=2) out vec4 quantized;
layout(location=3) out vec4 compressed;
layout(location=4) out vec4 influence;
layout(location=5) out vec4 light;
layout(location=6) out vec4 gradient;

float shade(vec4 value) {
    vec3 normal = normalize(2.0 * value.gba - 1.0);
    return value.r * max(dot(normal, normalize(vec3(0.25, 0.6, 1.0))), 0.0);
}
void sampleAtlas(vec2 uv, ivec2 cell) {
    influence = texture(weights, uv);
    float second = texelFetch(weights,cell,0).g;
    vec4 a = texture(member1, uv), b = texture(member2, uv);
    isolated = mix(a, b, second)/max(mix(influence.r, influence.g, second), 1e-8);
    full = texture(raw, uv);
    quantized = texture(rgb8, uv);
    compressed = vec4(texture(ao_bc,uv).r, texture(normal_bc,uv).rgb);
    light = vec4(shade(isolated), shade(full), shade(quantized), shade(compressed));
}
"""
_FRAGMENT = _HEADER + """
uniform vec2 stepUV;
void main() {
    // Each 2x2 group is a local projection, sampled at its lower-left fragment.
    ivec2 screen = ivec2(gl_FragCoord.xy);
    ivec2 cell = screen / 2;
    vec2 uv = (vec2(cell)+0.5)/textureSize(raw,0) + vec2(screen % 2)*stepUV;
    sampleAtlas(uv, cell);
    gradient = vec4(dFdx(uv.x), dFdy(uv.y), textureQueryLod(weights, uv));
}
"""


def _stats(np, values, xy):
    i = int(values.argmax())
    return dict(max=float(values[i]), mean=float(values.mean()), pixel=xy[i].tolist())


def _row(np, case, images, owners):
    valid = owners > 0
    xy = np.argwhere(valid)[:, ::-1]
    samples = np.array([img[valid] for img in images], dtype=np.float64)
    _check(np.isfinite(samples).all() and len(xy), "采样无效")
    colors, weights, lights = samples[:4], samples[4], samples[5]
    _check(np.allclose(weights[:, :3].sum(axis=1), 1, atol=1e-5), "过滤后的归属权重和异常")
    own = weights[np.arange(len(xy)), owners[valid]-1]
    foreign = weights[np.arange(len(xy)), 2-owners[valid]]
    _check(own.min() > 1e-6, "隔离参考缺少归属")
    vectors = 2*colors[..., 1:]-1
    norms = np.linalg.norm(vectors, axis=2)
    _check(norms.min() > 1e-6, "法线退化")
    v = vectors/norms[..., None]
    lamp = np.array([.25, .6, 1])
    check = colors[..., 0]*np.maximum(0, v@(lamp/np.linalg.norm(lamp)))
    _check(np.allclose(lights.T, check, atol=2e-6), "GPU 明暗复读不符")

    def error(a, b):
        angle = np.degrees(np.arctan2(np.linalg.norm(np.cross(v[a], v[b]), axis=1), (v[a]*v[b]).sum(axis=1)))
        return dict(ao=_stats(np, abs(colors[a, :, 0]-colors[b, :, 0])*255, xy),
                    angle_deg=_stats(np, angle, xy), light=_stats(np, abs(lights[:, a]-lights[:, b])*255, xy))

    return dict(case, valid_pixels=len(xy), lod_range=[float(weights[:, 3].min()), float(weights[:, 3].max())],
                foreign_pixels=int((foreign > 1e-6).sum()), background_pixels=int((weights[:, 2] > 1e-6).sum()),
                max_foreign_weight=float(foreign.max()), max_background_weight=float(weights[:, 2].max()),
                mean_light=dict(zip(_NAMES, (lights.mean(axis=0)*255).tolist())),
                interference=error(1, 0), quantization=error(2, 1), compression=error(3, 2),
                bc_vs_raw=error(3, 1), total=error(3, 0))


def _setup(ctx, gl, mgl, np, pixels, tags, vertex, fragment):
    gl.prepare()
    _check("GL_EXT_texture_compression_s3tc" in ctx.extensions and ctx.max_anisotropy >= 16,
           "需要 S3TC 和至少 16 倍各向异性")
    device = {name: ctx.info[name] for name in ("GL_VENDOR", "GL_RENDERER", "GL_VERSION")}
    device.update(max_anisotropy=ctx.max_anisotropy, moderngl=mgl.__version__, numpy=np.__version__)
    program = ctx.program(vertex_shader=vertex, fragment_shader=fragment)
    blocks = {"ao_bc": [], "normal_bc": []}
    textures = []
    for level, chain in enumerate(_mips(np, pixels, tags)):
        for unit, (name, img) in enumerate(chain.items()):
            if not level:
                tex = ctx.texture((_SIZE, _SIZE), 4)
                tex.repeat_x = tex.repeat_y = False
                tex.filter = mgl.LINEAR_MIPMAP_LINEAR, mgl.LINEAR
                textures.append(tex)
                program[name].value = unit
            log = gl.upload(textures[unit], name, level, np.ascontiguousarray(img))
            if log:
                blocks[name].append(log)
    _check(ctx.error == "GL_NO_ERROR", "GPU 初始化失败")
    return program, textures, dict(device=device, blocks=blocks)


def _draw(ctx, gl, np, frame, textures, vao, case, timer, vertices, step):
    frame.use()
    frame.clear()
    case["actual_anisotropy"] = sorted({gl.bind(tex, i, case["anisotropy"]) for i, tex in enumerate(textures)})
    started = perf_counter()
    with timer:
        vao.render(vertices=vertices)
    w, h = frame.size
    readback = [np.frombuffer(frame.read(components=4, attachment=i, dtype="f4"), np.float32)
                .reshape(h, w, 4)[::step, ::step] for i in range(len(frame.color_attachments))]
    case["draw_and_read_ms"] = (perf_counter()-started)*1000
    case["gpu_draw_ns"] = timer.elapsed
    _check(ctx.error == "GL_NO_ERROR", "GPU 离屏回读失败")
    return readback


def _strip(np, readback):
    return np.concatenate([np.concatenate((v, readback[5][..., i:i+1]), axis=2)
                           for i, v in enumerate(readback[:4])], axis=1)


def _run(ctx, gl, mgl, np, pixels, tags, core):
    footprint = _model()
    program, textures, report = _setup(ctx, gl, mgl, np, pixels, tags, _VERTEX, _FRAGMENT)
    vao = ctx.vertex_array(program, [])
    side = 2*_SIZE
    frame = ctx.framebuffer([ctx.texture((side, side), 4, dtype="f4") for _ in range(7)])
    rows, boards = [], []
    timer = ctx.query(time=True)
    for case in _cases():
        program["stepUV"].value = case["dx"][0], case["dy"][1]
        readback = _draw(ctx, gl, np, frame, textures, vao, case, timer, 3, 2)
        grad = readback[6][core > 0].astype(np.float64)
        _check(np.allclose(grad[:, :2], [case["dx"][0], case["dy"][1]], atol=2e-7), "局部导数错误")
        predicted = footprint(case["dx"], case["dy"], [_SIZE]*2, case["anisotropy"])["lod"]
        case.update(measured_dx=float(grad[:, 0].mean()), measured_dy=float(grad[:, 1].mean()),
                    query_lod=grad[:, 2:].mean(axis=0).tolist(), predicted_lod=predicted,
                    max_lod_gap=float(abs(readback[4][..., 3][core > 0]-predicted).max()))
        rows.append(_row(np, case, readback, core))
        boards.append(_strip(np, readback))
    return dict(report, rows=rows), boards


def _board(np, output, boards, core):
    # 左至右为隔离、未压缩、量化、BC，组内依次为 AO 灰度、法线 RGB、明暗。
    from struct import pack
    import zlib

    def chunk(name, data):
        return pack(">I", len(data))+name+data+pack(">I", zlib.crc32(name+data))

    lines = []
    for board in boards:
        cells = []
        for group in np.split(board, 4, axis=1):
            rgb = np.concatenate([np.repeat(group[..., :1], 3, axis=2), group[..., 1:4],
                                  np.repeat(group[..., 4:], 3, axis=2)], axis=1)
            rgb[np.tile(core == 0, (1, 3))] = 0
            cells.append(rgb[::-1])
        lines.append(np.rint(np.clip(np.concatenate(cells, axis=1)*255, 0, 255)).astype(np.uint8))
    image = np.concatenate(lines, axis=0)
    h, w = image.shape[:2]
    raw = b"".join(b"\0"+line.tobytes() for line in image)
    png = (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))+
           chunk(b"IDAT", zlib.compress(raw))+chunk(b"IEND", b""))
    with (output/"board.png").open("xb") as handle:
        handle.write(png)
    return dict(file="board.png", sha256=sha256(png).hexdigest(), groups=_NAMES, columns=["AO", "NORMAL", "LIGHT"],
                rows="same order as report", width=w, height=h)


def _verify(report, count):
    """要求所有投影使用同一批有效核心，拒收降级、截断或伪压缩的回执。"""
    for key, fmt, stride in (("ao_bc", _BC1, 8), ("normal_bc", _BC3, 16)):
        chain = report["blocks"][key]
        _check(len(chain) == _SIZE.bit_length(), "缩小层数错误")
        for level, row in enumerate(chain):
            size = _SIZE >> level
            _check(row["compressed"] and row["format"] == hex(fmt) and row["size"] == size and
                   row["level"] == level and row["bytes"] == ((size+3)//4)**2*stride, "压缩块记录不完整")
    rows = report["rows"]
    for row, case in zip(rows, _cases(), strict=True):
        _check(all(row[k] == v for k, v in case.items()) and row["valid_pixels"] == count and
               row["actual_anisotropy"] == [case["anisotropy"]], "采样矩阵缺项或降级")
        lo, hi = row["lod_range"]
        _check(-1e-5 <= lo <= hi <= _SIZE.bit_length()-1+1e-5, "层级标尺异常")
    _check(rows[0]["lod_range"] == [0, 0] and rows[-1]["lod_range"][0] > 0 and
           not rows[0]["foreign_pixels"] and any(r["foreign_pixels"] for r in rows), "缺少近远距离对照")


def probe(source, output, *, run=_run, write=None):
    """独立进程内验证，要求输出目录不存在。仅在这里加载可选依赖。"""
    started = perf_counter()
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists():
        raise FileExistsError(output)
    before = _hashes(source)
    import moderngl as mgl
    import numpy as np
    pixels, tags, core = _load(source, np)
    gl = _GL()
    ctx = mgl.create_standalone_context(require=450)
    try:
        report, boards = run(ctx, gl, mgl, np, pixels, tags, core)
    finally:
        ctx.release()
    _check(not gl.current() and before == _hashes(source), "上下文未释放或源文件发生变化")
    if run is _run:
        _verify(report, np.count_nonzero(core))
    else:
        core = np.ones((len(boards[0]), boards[0].shape[1]//4), np.uint8)
    output.mkdir()
    if write is not None:
        report.update(write(np, output))
    report.update(source_sha256=before, restored=True, context_released=True, max_anisotropy_requested=16,
                  size=[_SIZE, _SIZE], units=dict(ao="R*255", angle_deg="degrees", light="linear*255"),
                  light_direction=[.25, .6, 1], normal_y="POS_Y", origin="BOTTOM_LEFT",
                  comparisons=dict(interference=["raw", "isolated"], quantization=["byte", "raw"],
                                   compression=["bc", "byte"], bc_vs_raw=["bc", "raw"], total=["bc", "isolated"]),
                  board=_board(np, output, boards, core), seconds=perf_counter()-started)
    with (output/"report.json").open("x", encoding="utf8") as handle:
        json.dump(report, handle, ensure_ascii=False, allow_nan=False, indent=2)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = probe(args.source, args.output)
    print(result["device"]["GL_RENDERER"], len(result["rows"]), "rows", args.output/"report.json")
