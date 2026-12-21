"""独立读取无纹理蒙皮样本的 glTF 2.0 文件与动画秒数。只用标准库，不导入宿主。"""

import json
from math import isclose, isfinite
from pathlib import Path
import re
import stat
from struct import unpack_from


def _require(valid, message):
    if not valid:
        raise ValueError(message)


def _integer(n, minimum=0):
    _require(type(n) is int and n >= minimum, "无效的索引、偏移或长度")
    return n


def _entry(items, index):
    _require(_integer(index) < len(items), "glTF 索引越界")
    return items[index]


def _records(doc, field):
    rows = doc.get(field)
    _require(isinstance(rows, list) and rows and all(isinstance(r, dict) for r in rows),
             f"样本缺少有效的 {field}")
    return rows


def _file(path, length=None):
    info = path.lstat()
    reparse = hasattr(info, "st_file_attributes") and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not reparse,
             "样本必须为独立普通文件")
    if length is not None:
        _require(info.st_size == length, "外部缓冲区长度不符")
    return path.read_bytes()


def _chunks(raw):
    _require(len(raw) >= 12 and unpack_from("<4sII", raw) == (b"glTF", 2, len(raw)), "GLB 文件头无效")
    offset = 12
    parts = []
    for expected in (b"JSON", b"BIN\0"):
        _require(offset+8 <= len(raw), "GLB 块头截断")
        size, tag = unpack_from("<I4s", raw, offset)
        offset += 8
        _require(tag == expected and size % 4 == 0 and offset+size <= len(raw), "GLB 块类型或长度错误")
        parts.append(raw[offset:offset+size])
        offset += size
    _require(offset == len(raw), "GLB 存在额外内容")
    return parts


def _unique(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs), "glTF 存在重复字段")
    return obj


def _invalid_number(token):
    raise ValueError(f"glTF 数值异常 {token}")


def _load(path, *, textured=False):
    raw = _file(path)
    suffix = path.suffix.lower()
    _require(suffix in (".gltf", ".glb"), "仅支持 glTF 或 GLB 样本")
    text, data = _chunks(raw) if suffix == ".glb" else (raw, None)
    doc = json.loads(text.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_number)
    _require(isinstance(doc, dict) and isinstance(doc.get("asset"), dict)
             and doc["asset"].get("version") == "2.0"
             and doc["asset"].get("minVersion", "2.0") == "2.0", "需要 glTF 2.0")
    if not textured:
        _require(not doc.get("images") and not doc.get("textures"), "本样本不应引用纹理")
    buffers = _records(doc, "buffers")
    _require(len(buffers) == 1, "本样本仅允许单个缓冲区")
    buf = buffers[0]
    size = _integer(buf.get("byteLength"), 1)
    if data is not None:
        _require("uri" not in buf and len(data) == (size+3)//4*4 and not any(data[size:]),
                 "GLB 缓冲区外链、长度或填充错误")
        return doc, data[:size], []
    name = buf.get("uri")
    _require(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*[.]bin", name)
             and not re.match(r"(?:con|prn|aux|nul|com[0-9]|lpt[0-9])[.]", name, re.I),
             "仅允许同目录的普通 .bin 文件名")
    data = _file(path.parent / name, size)
    _require(len(data) == size, "读取时外部缓冲区长度改变")
    return doc, data, [name]


def _times(accessor, views, data):
    _require(accessor.get("type") == "SCALAR" and accessor.get("componentType") == 5126
             and accessor.get("normalized", False) is False and "sparse" not in accessor,
             "动画时间须是非稀疏的浮点标量")
    view = _entry(views, accessor.get("bufferView"))
    offset = _integer(accessor.get("byteOffset", 0))
    count = _integer(accessor.get("count"), 1)
    stride = _integer(view.get("byteStride", 4), 4)
    start = view.get("byteOffset", 0) + offset
    _require(stride <= 252 and not (stride % 4 or start % 4 or offset % 4)
             and offset+(count-1)*stride+4 <= view["byteLength"], "时间访问器越界或未对齐")
    times = [unpack_from("<f", data, start+i*stride)[0] for i in range(count)]
    _require(all(isfinite(t) and t >= 0 for t in times) and all(a < b for a, b in zip(times, times[1:])),
             "每个时间访问器须为严格递增的有限非负秒数")
    for key, actual in (("min", times[0]), ("max", times[-1])):
        if key in accessor:
            bound = accessor[key]
            _require(isinstance(bound, list) and len(bound) == 1 and type(bound[0]) in (int, float)
                     and isclose(bound[0], actual, rel_tol=1e-6), "时间访问器标记与实际值不同")
    return times


def inspect_gltf(path: Path):
    """核对样本容器和引用。times 给出去重并集，time_sets 保留各输入访问器的时间序列。"""
    try:
        doc, data, sidecars = _load(path)
        views = _records(doc, "bufferViews")
        for v in views:
            _require(_integer(v.get("buffer")) == 0 and _integer(v.get("byteOffset", 0))
                     + _integer(v.get("byteLength"), 1) <= len(data), "缓冲区视图越界")
        accessors = _records(doc, "accessors")
        nodes = [n.get("name", "") for n in _records(doc, "nodes")]
        _require(all(isinstance(name, str) for name in nodes), "节点名必须为字符串")
        animations = _records(doc, "animations")
        inputs = set()
        for animation in animations:
            samplers = _records(animation, "samplers")
            for channel in _records(animation, "channels"):
                _entry(samplers, channel.get("sampler"))
                target = channel.get("target")
                _require(isinstance(target, dict), "缺少动画通道目标")
                _entry(nodes, target.get("node"))
            for sampler in samplers:
                _entry(accessors, sampler.get("output"))
                inputs.add(_integer(sampler.get("input")))
        tracks = [_times(_entry(accessors, i), views, data) for i in sorted(inputs)]
        return dict(version="2.0", container=path.suffix[1:].upper(), buffers=1, buffer_bytes=len(data),
                    meshes=len(_records(doc, "meshes")), skins=len(_records(doc, "skins")),
                    animations=len(animations), nodes=nodes, sidecars=sidecars, time_sets=tracks,
                    times=sorted({t for times in tracks for t in times}))
    except (OSError, OverflowError, RecursionError) as exc:
        raise ValueError("无法核对 glTF 样本") from exc
