"""只读本项目后台导出的独立片段。先确认输出清单，按每个通道的文件时间核对场景帧。"""

from bisect import bisect_left
from math import isfinite
from pathlib import Path
import re
import struct
import zlib

try:
    import tools.run_dependency_test as files
except ModuleNotFoundError as exc:
    if exc.name not in {"tools", "tools.run_dependency_test"}:
        raise
    import run_dependency_test as files  # 直接运行 tools 下的脚本


_TOL = 2e-5
_TICKS = 46186158000  # Blender 自带 io_scene_fbx，二进制 7400 的 KTime


def _check(ok, message):
    if not ok:
        raise ValueError(message)


def _gltf(path, fmt):
    g = files._helper("exchange_gltf")
    doc, data, bins = g._load(path, textured=True)
    image, = doc["images"]
    tex, = doc["textures"]
    mat, = doc["materials"]
    _check(g._integer(mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]) ==
           g._integer(tex["source"]) == 0 and image["mimeType"] == "image/png", "颜色纹理连接异常")
    views = g._records(doc, "bufferViews")
    for view in views:
        _check(g._integer(view["buffer"]) == 0 and g._integer(view.get("byteOffset", 0)) +
               g._integer(view["byteLength"], 1) <= len(data), "glTF 视图越界")
    if fmt == "GLTF":
        _check(bins == ["sample.bin"] and image.get("uri") == "BT_Color.png" and "bufferView" not in image,
               "glTF 外部引用错误")
    else:
        view = g._entry(views, image["bufferView"])
        offset = view.get("byteOffset", 0)
        _check(not bins and "uri" not in image and data[offset:offset+view["byteLength"]] == files.png(),
               "GLB 内嵌纹理错误")
    mesh, = doc["meshes"]
    primitive, = mesh["primitives"]
    _check(g._integer(primitive["material"]) == 0 and len(doc["skins"]) == 1, "网格或绑定数量错误")

    nodes = g._records(doc, "nodes")
    accessors = g._records(doc, "accessors")
    animations = g._records(doc, "animations")
    channels = []
    for animation in animations:
        inputs = []
        for sampler in g._records(animation, "samplers"):
            times = g._times(g._entry(accessors, sampler["input"]), views, data)
            output = g._entry(accessors, sampler["output"])
            _check(g._integer(output["count"], 1) == len(times), "片段输入输出长度不同")
            inputs.append(times)
        for channel in g._records(animation, "channels"):
            target = channel["target"]
            node = g._entry(nodes, target["node"])
            key = target["path"]
            _check(key in ("translation", "rotation", "scale", "weights"), "未知 glTF 通道")
            channels.append((node.get("name", target["node"]), key, g._entry(inputs, channel["sampler"])))
    return dict(container=fmt, sidecar=image.get("uri"), morph=len(primitive.get("targets", [])),
                animations=len(animations), fps=None, timecode_fps=None), channels


def _usd(path):
    info = files._usd(path)
    rate = info["rate"]
    _check(isfinite(rate) and rate > 0, "USD 时间码速率无效")
    text = path.read_text(encoding="utf8")
    fps = re.findall(r"^\s*framesPerSecond\s*=\s*(\S+)", text, re.M)
    _check(len(fps) <= 1, "重复定义 USD 帧率")
    info.update(fps=float(fps[0]) if fps else None, timecode_fps=rate)
    channels = []
    # 仅接收样本中唯一动画的四类数组，常量属性可以没有 timeSamples。
    for key in ("translations", "rotations", "scales", "blendShapeWeights"):
        matches = re.findall(r"\b"+key+r"\.timeSamples\s*=\s*\{([^}]+)\}", text)
        if matches:
            block, = matches
            codes = [float(t) for t in re.findall(r"^\s*([^\s:]+)\s*:", block, re.M)]
            channels.append(("SkelAnimation", key, [t/rate for t in codes]))
    return info, channels


def _fbx_string(value):
    return b"S"+struct.pack("<I", len(value))+value


def _key_times(raw, start):
    # 只接受本样本的短 int64 数组。校验长度后再解码，包括可能的 zlib 压缩。
    count, encoding, size = struct.unpack_from("<III", raw, start)
    _check(0 < count <= 1024 and encoding in (0, 1), "FBX 时间数组标记错误")
    content = raw[start+12:start+12+size]
    _check(len(content) == size, "FBX 时间数组截断")
    if encoding:
        reader = zlib.decompressobj()
        content = reader.decompress(content, 8*count+1)
        _check(reader.eof and not reader.unused_data, "FBX 时间数组压缩错误")
    _check(len(content) == 8*count, "FBX 时间数组长度不符")
    return [t/_TICKS for (t,) in struct.iter_unpack("<q", content)]


def _fbx(path):
    info = files._fbx(path)
    raw = path.read_bytes()

    def prop(key, kind, unit, tag, code):
        prefix = b"".join(map(_fbx_string, (key, kind, unit, b"")))+tag
        _check(raw.count(prefix) == 1, "FBX 帧率属性异常")
        return struct.unpack_from(code, raw, raw.index(prefix)+len(prefix))[0]

    fps = prop(b"CustomFrameRate", b"double", b"Number", b"D", "<d")
    mode = prop(b"TimeMode", b"enum", b"", b"I", "<i")
    info.update(fps=fps, time_mode=mode, timecode_fps=None, ticks_per_second=_TICKS)
    return info, fbx_channels(raw)


def fbx_channels(raw):
    """读取工厂样本的 FBX 7400 时间数组，不要求存在特定材质或纹理。"""
    _check(raw.startswith(b"Kaydara FBX Binary  \x00\x1a\x00"+struct.pack("<I", 7400)), "FBX 版本异常")
    # FBX 的属性连接先从曲线指向通道节点，再从节点指向受驱动对象。
    links = {}
    for match in re.finditer(b"\x01C"+_fbx_string(b"OP")+b"L", raw):
        child, tag, parent, string, size = struct.unpack_from("<qcqcI", raw, match.end())
        offset = match.end()+22
        _check(tag == b"L" and string == b"S" and 0 < size <= len(raw)-offset, "FBX 属性连接异常")
        links[child] = parent, raw[offset:offset+size].decode("utf8")
    channels = []
    for match in re.finditer(b"\x0eAnimationCurveL", raw):
        # 7400 的记录头起始处有绝对结束偏移量。KeyTime 必须属于这一条曲线。
        stop, = struct.unpack_from("<I", raw, match.start()-12)
        uid, = struct.unpack_from("<q", raw, match.end())
        _check(match.end() < stop <= len(raw), "FBX 曲线范围无效")
        record = raw[match.end():stop]
        marker = b"\x07KeyTimel"
        _check(record.count(marker) == 1, "FBX 曲线缺失或重复时间数组")
        times = _key_times(record, record.index(marker)+len(marker))
        node, component = links[uid]
        owner, attribute = links[node]
        channels.append((f"{owner}.{component}", attribute, times))
    _check(len(channels) == raw.count(b"\x07KeyTimel"), "FBX 未识别的时间数组")
    return channels


def _distance(a, b):
    # 通道发生抽稀或多出键时，不把后续所有键按序号错配。
    def nearest(t):
        i = bisect_left(b, t)
        return min(abs(b[j]-t) for j in (i-1, i) if 0 <= j < len(b))
    return max(map(nearest, a))


def _report(info, channels, start, end, fps):
    issues, unverified = set(), []
    for key in ("fps", "timecode_fps"):
        rate = info[key]
        if rate is None:
            if key == "fps":
                unverified.append("FPS_NOT_DECLARED")
        else:
            _check(isfinite(rate) and rate > 0, "文件帧率无效")
            if abs(rate-fps) > _TOL:
                issues.add(key.upper())
    if info["animations"] != 1 or info["morph"] != 1:
        issues.add("CLIP_CONTENT")
    _check(channels, "没有可核实的动画时间")
    expected = range(start, end+1)
    rows = []
    for node, key, times in channels:
        frames = [t*fps for t in times]
        _check(frames and all(isfinite(t) for t in frames) and all(a < b for a, b in zip(frames, frames[1:])),
               "片段时间未严格递增或不是有限数值")
        error = max(_distance(frames, expected), _distance(expected, frames))
        if len(times) != len(expected):
            issues.add("SAMPLE_COUNT")
        if max(abs(frames[0]-start), abs(frames[-1]-end)) > _TOL:
            issues.add("SAMPLE_RANGE")
        if error > _TOL:
            issues.add("SAMPLE_TIME")
        rows.append(dict(target=node, path=key, count=len(times), seconds=times,
                         first_frame=frames[0], last_frame=frames[-1], max_error_frames=error))
    paths = {row["path"] for row in rows}
    if not paths.intersection({"weights", "blendShapeWeights", "DeformPercent"}):
        issues.add("MORPH_TIMES")
    if not paths.intersection({"translation", "translations", "Lcl Translation"}):
        issues.add("TRANSLATION_TIMES")
    return dict(info, source_fps=fps, channels=rows, issues=sorted(issues), unverified=unverified,
                first_frame=min(row["first_frame"] for row in rows),
                last_frame=max(row["last_frame"] for row in rows),
                max_error_frames=max(row["max_error_frames"] for row in rows))


def inspect_timing(folder, fmt, start, end, fps):
    """对同一个生成样本按源有效帧率核对每个时间序列，首尾和最大双向最近帧距离以帧计。

    未声明的名义帧率记在 unverified。导出时刻偏差记在 issues，结构和文件身份错误抛异常。
    """
    _check(fmt in files._SUFFIX and type(start) is int and type(end) is int and 0 <= start < end < start+1024
           and type(fps) in (int, float) and isfinite(fps) and fps > 0, "无效的片段范围、格式或帧率")
    folder = Path(folder).absolute()
    before = files.manifest(folder, fmt)
    path = folder/("sample"+files._SUFFIX[fmt])
    try:
        if fmt == "USD":
            info, channels = _usd(path)
        elif fmt == "FBX":
            info, channels = _fbx(path)
        else:
            info, channels = _gltf(path, fmt)
        if info["sidecar"]:
            _check((folder/info["sidecar"]).read_bytes() == files.png(), "外部纹理内容不符")
        _check(before == files.manifest(folder, fmt), "文件身份已变化")
        return _report(info, channels, start, end, fps)
    except (KeyError, TypeError, IndexError, struct.error, zlib.error) as exc:
        raise ValueError("片段时间结构无效") from exc
