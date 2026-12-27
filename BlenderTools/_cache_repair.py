"""源包与供体始终只读。仅独占新建副本，恢复时仅回退本次补入的帧。"""

from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
from secrets import token_hex
import sys

from . import _cache_package as package, _compositor_paths as paths
from ._changes import _exclusive
from ._core import QueryError, check_time, checked, recovery_scope
from ._plans import digest
from ._queries import _invalid
from ._still_files import _regular


_records = {}


def _layout(source, donor, output):
    roots = [Path(p) for p in (source, donor, output)]
    if any(a.is_relative_to(b) for i, a in enumerate(roots) for j, b in enumerate(roots) if i != j):
        raise QueryError("OVERLAPPING_PACKAGES", "源包、供体及新目录必须彼此独立")
    _, parent = paths.destination(output)
    return dict(directory=output, parent=parent)


def _inspect(args, capture=False):
    m = args["manifest"]
    layout = _layout(args["source"], args["donor"], args["output_dir"])
    src = package.scan(args["source"], m, capture)
    good = package.scan(args["donor"], m, capture)
    blockers = list(src["problems"])
    if good["problems"] or good["errors"]:
        blockers.append("DONOR_MISMATCH")
    if not src["errors"]:
        blockers.append("NOTHING_TO_REPAIR")
    names = [x["file"] for x in src["errors"]]
    longest = Path(layout["directory"])/package._folder(m)/package.disk.filename(m, m["frame_end"])
    if len(os.fsencode(longest)) >= 250:
        blockers.append("PATH_TOO_LONG")
    plan = dict(args=args, ready=not blockers, blockers=blockers, count=len(names),
                sample=src["errors"][:10], guard=digest([layout, src["guard"], good["guard"]]))
    return plan, layout, src, good


def plan_cache_repair(*, source, donor, output_dir, manifest):
    """离线检查受损包与完整供体。要求同一可信工程、独立本地路径和不存在的新目录。
    返回完整 data 供 repair_cache_copy 使用。仅补缺帧、错误文件头和摘要不符的帧。
    """
    args = dict(source=package._directory(source), donor=package._directory(donor),
                output_dir=package._directory(output_dir), manifest=package._validate(manifest))
    return lambda: _inspect(args)[0]


def _require(ok):
    if not ok:
        raise QueryError("OUTPUT_CHANGED", "输出身份、内容或清单改变")


def _verify_dirs(record):
    root = record["root"]
    for parent in reversed(root.parents):
        paths.identity(parent)
    _require(paths.identity(root) == record["identity"])
    if "cache_identity" in record:
        _require(paths.identity(record["cache"]) == record["cache_identity"])


def _put(record, path, data):
    _verify_dirs(record)
    with path.open("xb") as stream:
        stat = os.fstat(stream.fileno())
        stream.write(data)
    stamp = _regular(path)
    _require(stamp[:2] == (stat.st_dev, stat.st_ino) and stamp[2] == len(data))
    record["owned"][path] = (stamp, sha256(data).hexdigest())


def _remove(record, path):
    _verify_dirs(record)
    stamp, checksum = record["owned"][path]
    _require(_regular(path) == stamp)
    _, actual, value = package._read(path, [package.disk.MAX_BYTES])
    _require(actual == stamp and value == checksum)
    path.unlink()
    del record["owned"][path]


def _cleanup(record):
    try:
        _verify_dirs(record)
        for path in reversed(list(record["owned"])):
            _remove(record, path)
        if "cache_identity" in record:
            _verify_dirs(record)
            record["cache"].rmdir()
            del record["cache_identity"]
        _verify_dirs(record)
        record["root"].rmdir()
        return True
    except (OSError, QueryError):
        return False


def _unchanged(raw, m, expected):
    _require(package.scan(raw, m)["guard"] == expected)


def _write(plan):
    args = plan["args"]
    m = args["manifest"]
    current, layout, src, good = _inspect(args, True)
    if digest(current) != digest(plan):
        raise QueryError("STALE_PLAN", "包内容、目录身份或预检数据已变化")
    if not current["ready"]:
        raise QueryError("REPAIR_BLOCKED", "不能生成修复副本", blockers=current["blockers"])
    root = Path(layout["directory"])
    cache = root/package._folder(m)
    changes = {r["file"]: src["payload"].get(r["file"]) for r in src["errors"]}
    record = dict(root=root, cache=cache, manifest=m, prior=changes, owned={},
                  before=src["frames"], had_cache=src["cache"] is not None)
    check_time()
    record["identity"] = paths.reserve(layout)
    try:
        _verify_dirs(record)
        cache.mkdir()
        record["cache_identity"] = paths.identity(cache)
        _put(record, root/m["blend"], src["payload"][m["blend"]])
        for n in checked(range(m["frame_start"], m["frame_end"]+1)):
            name = package.disk.filename(m, n)
            _put(record, cache/name, (good if name in changes else src)["payload"][name])
        _unchanged(args["source"], m, src["guard"])
        _unchanged(args["donor"], m, good["guard"])
        result = package.scan(str(root), m)
        _require(not result["errors"] and not result["problems"])
        _verify_dirs(record)
        _require(all(record["owned"][(root if name == m["blend"] else cache)/name][0] == stamp
                     for name, stamp in result["stamps"].items()))
        record["guard"] = result["guard"]
        check_time()
    except (Exception, KeyboardInterrupt) as exc:
        with recovery_scope():
            cleaned = _cleanup(record)
        code = exc.code if isinstance(exc, QueryError) else (
            "CANCELLED" if isinstance(exc, KeyboardInterrupt) else "REPAIR_FAILED")
        raise QueryError(code, "未交付，已停止写入，原包与供体未修改",
                         cleaned=cleaned, retained=None if cleaned else str(root)) from exc
    token = token_hex(16)
    _records[token] = record
    return dict(directory=str(root), repaired=len(changes), complete=True, recovery=token,
                manifest_digest=m["digest"], playback_verified=False)


def repair_cache_copy(*, plan):
    """仅写入预检指定的新目录，执行前复查源与供体，逐帧核实。保存 recovery 供同进程同模块恢复。"""
    if type(plan) is not dict or type(plan.get("args")) is not dict:
        _invalid("plan", "请传完整修复预检 data")
    try:
        digest(plan)
        supplied = deepcopy(plan)
        plan_cache_repair(**supplied["args"])
    except (TypeError, ValueError, OverflowError, RecursionError):
        _invalid("plan", "无效修复计划")

    def run():
        with _exclusive():
            return _write(supplied)
    return run


def _restore(record):
    root, cache, m = record["root"], record["cache"], record["manifest"]
    try:
        bpy = sys.modules.get("bpy")
        if bpy is not None and bpy.data.filepath:
            _require(not Path(bpy.data.filepath).samefile(root/m["blend"]))
        _verify_dirs(record)
        current = package.scan(str(root), m, True)
        _require(not current["problems"] and not current["errors"] and current["guard"] == record["guard"])
    except (QueryError, OSError) as exc:
        if isinstance(exc, QueryError) and exc.code == "TIMEOUT":
            raise
        raise QueryError("RESTORE_CONFLICT", "副本已打开、改变或不可验证，未开始恢复") from exc
    touched = []
    check_time()
    with recovery_scope():
        try:
            for name, old in record["prior"].items():
                _remove(record, cache/name)
                touched.append(name)
                if old is not None:
                    _put(record, cache/name, old)
            result = package.scan(str(root), m)
            _require(result["frames"] == record["before"] and not result["problems"])
            if not record["had_cache"]:
                _verify_dirs(record)
                cache.rmdir()
        except (Exception, KeyboardInterrupt) as exc:
            try:
                for name in reversed(touched):
                    path = cache/name
                    if path in record["owned"]:
                        _remove(record, path)
                    _put(record, path, current["payload"][name])
                result = package.scan(str(root), m)
                _require(result["frames"] == current["frames"] and not result["problems"])
                record["guard"] = result["guard"]
            except (Exception, KeyboardInterrupt) as failure:
                raise QueryError("RESTORE_FAILED", "副本回退未完成，请核对保留文件", directory=str(root)) from failure
            raise QueryError("RESTORE_INTERRUPTED", "副本已补偿至修复状态，凭据保留") from exc
    return dict(restored=True, reverted=len(touched), directory=str(root), complete=False)


def restore_cache_copy(*, token):
    """关闭使用该副本的宿主后，按同模块 recovery 把副本退回修复前状态。原包和供体始终不写。"""
    if type(token) is not str or not token:
        _invalid("token", "需要 recovery")

    def run():
        with _exclusive():
            if token not in _records:
                raise QueryError("UNKNOWN_RECOVERY", "凭据不存在或已用过")
            result = _restore(_records[token])
            del _records[token]
            return result
    return run
