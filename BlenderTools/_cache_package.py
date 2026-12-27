"""独立布料缓存包。可信清单在已知源中建立，接收端可不加载 Blender 逐文件核对。"""

from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import os
import re
import struct

from . import _cache_disk as disk, _cache_preflight as preflight
from ._compositor_paths import destination, identity
from ._core import QueryError, checked, check_time
from ._physics import _arguments
from ._plans import digest, _validate_uid
from ._queries import _host, _invalid, _page, _target
from ._still_files import _regular


FORMAT = "BT_CLOTH_1"


def _valid(ok):
    if not ok:
        _invalid("manifest", "需要来源可信、未改动的完整缓存包清单")


def _hash(value):
    return type(value) is str and bool(re.fullmatch("[0-9a-f]{64}", value))


def _validate(m):
    _valid(type(m) is dict and set(m) == {
        "format", "build", "scene", "object", "modifier", "slot", "blend", "blend_sha256", "name",
        "index", "frame_start", "frame_end", "vertices", "frames", "digest"})
    _valid(all(type(m[k]) is str and 0 < len(m[k]) <= 255 for k in
               ("blend", "name", "scene", "object", "modifier", "build")))
    _valid(m["format"] == FORMAT and re.fullmatch(r"[A-Za-z0-9_-]{1,48}", m["name"])
           and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}\.blend", m["blend"]) and not m["blend"].startswith("."))
    _valid(all(type(m[k]) is int for k in ("frame_start", "frame_end", "index", "vertices", "slot")))
    _valid(1 <= m["frame_start"] <= m["frame_end"] <= 999999 and 0 <= m["index"] <= 99
           and m["vertices"] > 0 and m["slot"] >= 0 and type(m["frames"]) is list
           and len(m["frames"]) == m["frame_end"]-m["frame_start"]+1 <= disk.MAX_FILES)
    _valid(_hash(m["blend_sha256"]) and all(_hash(x) for x in m["frames"]) and _hash(m["digest"]))
    _valid(m["digest"] == digest({k: v for k, v in m.items() if k != "digest"}))
    return deepcopy(m)


def _folder(m):
    return "blendcache_"+Path(m["blend"]).stem


def _directory(raw):
    if type(raw) is not str or not raw.strip() or "\x00" in raw:
        _invalid("directory", "需要本地绝对目录")
    return raw


def _require(ok, code="UNSAFE_PACKAGE"):
    if not ok:
        raise QueryError(code, "缓存包不是独立普通目录、超出预算或读取中发生变化")


def _read(path, budget):
    stamp = _regular(path)
    _require(stamp[2] <= budget[0], "PACKAGE_LIMIT")
    budget[0] -= stamp[2]
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        _require(tuple(stamp) == (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        data = stream.read(stamp[2]+1)
    _require(len(data) == stamp[2] and stamp == _regular(path), "PACKAGE_CHANGED")
    check_time()
    return data, stamp, sha256(data).hexdigest()


def _header(data, vertices):
    if len(data) <= 20:
        return False
    magic, kind, count, _ = struct.unpack_from("<8sIII", data)
    return magic == b"BPHYSICS" and kind & 65535 == 2 and count == vertices


def _listing(folder):
    names = set()
    for path in checked(folder.iterdir()):
        _require(len(names) < disk.MAX_FILES+2, "PACKAGE_LIMIT")
        names.add(path.name)
    return names


def _scan(raw, m, capture=False):
    folder, parent = destination(raw, allow_existing=True)
    root = identity(folder)
    project, sub = m["blend"], _folder(m)
    cache = folder/sub
    top = _listing(folder)
    _require(project in top, "MISSING_PROJECT")
    stamp = identity(cache) if sub in top else None
    contents = _listing(cache) if stamp else set()
    budget = [disk.MAX_BYTES]
    data, info, blend_hash = _read(folder/project, budget)
    _require(bool(data))
    payload = {project: data} if capture else {}
    problems = []
    if m.get("blend_sha256", blend_hash) != blend_hash:
        problems.append("PROJECT_MISMATCH")
    if top-{project, sub}:
        problems.append("EXTRA_ROOT_ENTRY")
    expected = {}
    hashes, errors, stamps = [], [], {project: info}
    for frame in checked(range(m["frame_start"], m["frame_end"]+1)):
        name = disk.filename(m, frame)
        expected[name] = frame
        path = cache/name
        _require(len(os.fsencode(path)) < 250)
        if name not in contents:
            errors.append(dict(frame=frame, file=name, reason="MISSING"))
            hashes.append(None)
            continue
        body, stamps[name], value = _read(path, budget)
        if capture:
            payload[name] = body
        if not _header(body, m["vertices"]):
            errors.append(dict(frame=frame, file=name, reason="INVALID_HEADER"))
        elif "frames" in m and value != m["frames"][len(hashes)]:
            errors.append(dict(frame=frame, file=name, reason="CONTENT_MISMATCH"))
        hashes.append(value)
    if contents-set(expected):
        problems.append("EXTRA_CACHE_ENTRY")
    _require(root == identity(folder) and top == _listing(folder)
             and (stamp is None or (stamp == identity(cache) and contents == _listing(cache))), "PACKAGE_CHANGED")
    for name, file_stamp in checked(stamps.items()):
        _require(_regular((folder if name == project else cache)/name) == file_stamp, "PACKAGE_CHANGED")
    return dict(project=blend_hash, frames=hashes, problems=problems, errors=errors, root=root, cache=stamp,
                stamps=stamps, payload=payload, guard=digest(
                    [root, parent, stamp, sorted(top), sorted(contents), stamps, hashes, blend_hash]))


def scan(raw, m, capture=False):
    try:
        return _scan(raw, m, capture)
    except (ValueError, OSError, QueryError) as exc:
        if isinstance(exc, QueryError) and exc.code not in ("INVALID_RENDER", "UNSAFE_OUTPUT"):
            raise
        raise QueryError("UNSAFE_PACKAGE", "无法核实本地独立包、目录和普通文件身份") from exc


def cache_manifest(*, object_uid, modifier_uid):
    """在可信、已保存且干净的源场景为一个已烘焙的命名布料磁盘槽建立便携清单。
    只读取工程与帧文件。需独立目录、每帧一个文件、无额外项。来源正确性须另行确认。
    """
    _validate_uid("object_uid", object_uid)
    _validate_uid("modifier_uid", modifier_uid)

    def read():
        bpy, scene, layer = _host()
        if not bpy.data.filepath or bpy.data.is_dirty:
            raise QueryError("SAVED_SOURCE_REQUIRED", "请在已保存且未修改的可信独立源中读取")
        obj = _target(scene, layer, None, object_uid)
        rows, _, omitted = preflight._inventory(bpy, scene, False)
        selected = [r for r in rows if preflight._match(r, object_uid, modifier_uid, None)]
        if len(selected) != 1 or selected[0]["owner"]["kind"] != "CLOTH":
            raise QueryError("NO_TARGET", "没有唯一活动布料缓存")
        row = selected[0]
        other = [r for r in rows if r is not row and (r.get("use_disk_cache") or r.get("use_external"))]
        if (omitted or other or not row["disk"] or not row["is_baked"]
                or set(row["risks"])-{"ALREADY_BAKED", "CACHE_FILES_PRESENT"} or obj.data.is_editmode):
            raise QueryError("UNVERIFIED_SOURCE", "要求唯一、已烘焙且可验证的普通磁盘布料槽",
                             risks=row["risks"], others=len(other))
        path = Path(bpy.data.filepath)
        meta = dict(format=FORMAT, build=bpy.app.build_hash.decode(), scene=scene.name, object=obj.name,
                    modifier=row["owner"]["modifier"]["name"], blend=path.name, vertices=len(obj.data.vertices),
                    **{key: row[key] for key in ("slot", "index", "name", "frame_start", "frame_end")})
        source = scan(str(path.parent), meta)
        if source["problems"] or source["errors"]:
            raise QueryError("UNVERIFIED_SOURCE", "源包不完整或存在其他文件", issues=source["problems"])
        meta.update(blend_sha256=source["project"], frames=source["frames"])
        meta["digest"] = digest(meta)
        return _validate(meta)
    return read


def cache_package(*, directory, manifest, offset=0, limit=20):
    """离线比对独立包的工程及所有帧字节。分页返回缺帧、文件头错误和同名错配。
    清单必须来自可信源。完整仅表示与清单一致，不证明安全、宿主兼容或回放正确。
    """
    m = _validate(manifest)
    _directory(directory)
    _arguments(None, offset, limit)

    def read():
        result = scan(directory, m)
        return dict(complete=not (result["problems"] or result["errors"]), issues=result["problems"],
                    manifest_digest=m["digest"], checked_frames=len(m["frames"]), playback_verified=False,
                    **_page(result["errors"], offset, limit, lambda x: x))
    return read
