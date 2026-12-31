"""用临时低模的实际面角剖分细分烘焙核心归属。仅提供补充证据。"""

from base64 import b64decode, b64encode
from hashlib import sha256
import json
import zlib

from ._atlas_limits import MAX_PIXELS
from ._core import QueryError, _deadline, check_time, checked, monotonic, time_budget
from ._queries import _invalid


_MAX_ISLANDS = 254
_MAX_TRIANGLES = 100_000
_MAX_ROWS = 1_000_000
_MAX_CELLS = 4 * MAX_PIXELS


class _Incomplete(Exception):
    pass


def _digest(profile, labels, mapping):
    header = [1, profile["size"], profile["margin_px"], profile["coverage_sha256"],
              profile["core_sha256"], profile["png_sha256"], mapping]
    result = sha256(json.dumps(header, separators=(",", ":")).encode("ascii"))
    result.update(labels)
    return result.hexdigest()


def _encode(profile, labels, mapping):
    return dict(profile, islands=dict(version=1, mapping=mapping,
                labels=b64encode(zlib.compress(labels)).decode("ascii"),
                sha256=_digest(profile, labels, mapping)))


def _agrees(labels, mapping, owners):
    # 无核心的岛不能当作已验证，空白和边距也不能冒充核心。
    table = bytes([0, *(row[0] for row in mapping)]).ljust(256, b"\0")
    return (set(labels).difference({0}) == set(range(1, len(mapping)+1))
            and labels.translate(table) == owners)


def decode_islands(profile, owners):
    """owners 必须先由 _atlas_edges._unpack 校验基本回执后取得。成员编号同 owners，从 1 起。"""
    item = profile.get("islands")
    if (type(item) is not dict or set(item) != {"version", "mapping", "labels", "sha256"}
            or type(item["version"]) is not int or item["version"] != 1):
        _invalid("profile", "岛归属记录不完整或版本不符")
    mapping, labels = item["mapping"], item["labels"]
    if (type(mapping) is not list or not 1 <= len(mapping) <= _MAX_ISLANDS
            or type(labels) is not str or not 0 < len(labels) <= 6_000_000
            or type(item["sha256"]) is not str or len(item["sha256"]) != 64):
        _invalid("profile", "岛归属超出范围")
    for i, pair in enumerate(mapping):
        if (type(pair) is not list or len(pair) != 2
                or type(pair[0]) is not int or not 1 <= pair[0] <= 16
                or type(pair[1]) is not int or not 0 <= pair[1] < 2**31
                or i and mapping[i-1] >= pair):
            _invalid("profile", "岛编号无效或重复")
    count = len(owners)
    if not 0 < count <= MAX_PIXELS:
        _invalid("profile", "岛覆盖尺寸超出范围")
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(b64decode(labels, validate=True), count+1)
    except (ValueError, zlib.error):
        _invalid("profile", "岛归属数据不可解码")
    if (not stream.eof or stream.unused_data or len(raw) != count
            or _digest(profile, raw, mapping) != item["sha256"]
            or not _agrees(raw, mapping, owners)):
        _invalid("profile", "岛归属与核心覆盖或回执不一致")
    return raw, [pair.copy() for pair in mapping]


def _spans(uv, width, height, budget, *, pixel_space=False):
    """逐行给出与三角形有正面积相交的像素区间。使用二进制浮点的精确有理数。"""
    values = [(u.as_integer_ratio(), v.as_integer_ratio()) for u, v in uv]
    scale = max(den for pair in values for _, den in pair)
    sx, sy = (1, 1) if pixel_space else (width, height)
    points = [(x*(scale//a)*sx, y*(scale//b)*sy) for (x, a), (y, b) in values]
    (x, y), (s, t), (u, v) = points
    cross = (s-x)*(v-y) - (u-x)*(t-y)
    if not cross:
        raise _Incomplete("INVALID_TRIANGLE")
    if cross < 0:
        points.reverse()
    xs, ys = zip(*points)
    left, right = max(0, min(xs)//scale), min(width, (max(xs)-1)//scale+1)
    first, end = max(0, min(ys)//scale), min(height, (max(ys)-1)//scale+1)
    if first >= end or left >= right:
        return
    budget[0] -= end-first
    if budget[0] < 0:
        raise _Incomplete("ROW_BUDGET")
    # 分离轴为图像的两坐标轴和三条边的法向。每个像素取沿内法向的最大投影，
    # 投影仅碰到边界时排除。沿内部公共边命中多个同岛三角形仍只有一名写者。
    planes = []
    for i, (a, b) in enumerate(points):
        c, d = points[i-1]
        nx, ny = d-b, a-c
        planes.append((nx*scale, ny*scale, scale*(max(nx, 0)+max(ny, 0))-nx*a-ny*b))
    for y in checked(range(first, end)):
        lo, hi = left, right
        for nx, ny, k in planes:
            z = ny*y+k
            if nx > 0:
                lo = max(lo, (-z)//nx+1)
            elif nx < 0:
                hi = min(hi, (z-1)//(-nx)+1)
            elif z <= 0:
                hi = lo
                break
        if lo < hi:
            budget[1] -= hi-lo
            if budget[1] < 0:
                raise _Incomplete("CELL_BUDGET")
            yield y*width+lo, y*width+hi


def _mark(owners, labels, member, label, start, stop):
    if (owners.count(member, start, stop) == stop-start
            and labels.count(0, start, stop)+labels.count(label, start, stop) == stop-start):
        labels[start:stop] = bytes([label])*(stop-start)
        return
    for i in range(start, stop):
        if not i % 8192:
            check_time()
        if owners[i] == member:
            if labels[i] not in (0, label):
                raise _Incomplete("AMBIGUOUS_CORE")
            labels[i] = label


def _triangles(child, layer, expected, budget):
    from . import _bake_copy as copies
    from ._geometry import MeshView
    from ._queries import _host, _uid
    from ._uv import inspect_uv
    from ._uv_self_overlap import capture_triangles

    bpy, _, _ = _host()
    target = copies._blocks(child, bpy, "objects")[0]
    if _uid(target) != child["copy"]:
        raise _Incomplete("COPY_MISMATCH")
    # 投射时读取冻结后的实际网格，绝不把修改器前的面号套到求值结果。
    mesh = target.data
    budget[2] -= len(mesh.loops)-2*len(mesh.polygons)
    if budget[2] < 0 or len(mesh.edges) > 3*_MAX_TRIANGLES:
        raise _Incomplete("GEOMETRY_BUDGET")
    view = MeshView(target, mesh, "ORIGINAL")
    geo = view.snapshot(topology=False, layer=view.uv_layer(layer))
    groups = {}
    inspect_uv(geo, 1e-6, 1, groups=groups)
    if len(groups) != expected:
        raise _Incomplete("COUNT_MISMATCH")
    triangles = capture_triangles(view)
    starts = [face.loop_start for face in checked(mesh.polygons)]
    for island in sorted(groups):
        for face in checked(groups[island]):
            if len(triangles[face]) != len(geo.faces[face])-2:
                raise _Incomplete("INVALID_TRIANGLE")
            for corners in checked(triangles[face]):
                yield island, [geo.uv[starts[face]+i] for i in corners]


def _locate(record, owners, width, height):
    counts = record["island_counts"]
    if sum(counts) > _MAX_ISLANDS:
        raise _Incomplete("ISLAND_BUDGET")
    budget = [_MAX_ROWS, _MAX_CELLS, _MAX_TRIANGLES]
    # 全部面已通过图集预检。单岛成员的唯一岛必含第 0 面，直接复用烘焙掩码。
    table = bytearray(256)
    for member, count in enumerate(counts, 1):
        if count == 1:
            table[member] = sum(counts[:member])
    labels, mapping = bytearray(owners.translate(table)), []
    for member, child in enumerate(record["members"], 1):
        count = counts[member-1]
        if count == 1:
            mapping.append([member, 0])
            continue
        for island, triangle in _triangles(child, record["atlas_layer"], count, budget):
            if not mapping or mapping[-1] != [member, island]:
                mapping.append([member, island])
            for a, b in _spans(triangle, width, height, budget):
                _mark(owners, labels, member, len(mapping), a, b)
    if len(mapping) != sum(counts) or not _agrees(labels, mapping, owners):
        raise _Incomplete("MISSING_CORE")
    return labels, mapping


def attach(record, profile, owners):
    """可选复核只消费有余量的时间，不能改变原边距回执或阻断已完成的烘焙。"""
    result = record["atlas_result"]
    try:
        end = _deadline.get()
        remaining = 5 if end is None else end-monotonic()
        if remaining < .5:
            raise _Incomplete("TIME_BUDGET")
        with time_budget(min(2, remaining*.4)):
            labels, mapping = _locate(record, owners, *profile["size"])
            enriched = _encode(profile, labels, mapping)
            check_time()
    except (_Incomplete, QueryError) as exc:
        reason = str(exc) if isinstance(exc, _Incomplete) else exc.code
    except Exception:
        reason = "UNAVAILABLE"
    else:
        result["island_check"] = dict(status="PASS", complete=True, island_count=len(mapping))
        result["island_profile"] = enriched
        return
    result["island_check"] = dict(status="INCOMPLETE", complete=False, reason=reason)
