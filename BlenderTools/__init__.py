"""BlenderTools 的只读入口。导入、查询签名和参数预检均不加载 bpy。"""

from copy import deepcopy
import inspect
import json
import threading

from ._core import QueryError, check_time, time_budget
from ._geometry import SOURCES
from ._queries import DEFAULT_FIELDS, FIELDS, OBJECT_TYPES, QUERIES

__all__ = ["catalog", "help", "call", "batch", *QUERIES]
_DEFAULT_TIMEOUT = 5.0
_MAX_STEPS = 32
_EXAMPLES = {
    "scene": {"fields": ["scene", "layer", "active", "selected"]},
    "objects": {"type": "MESH", "limit": 5, "fields": ["name", "uid", "data_uid"]},
    "mesh": {"fields": ["vertices", "polygons", "uv_layers", "shared", "objects"]},
    "topology": {"limit": 5, "fields": ["source", "boundary_edges", "non_manifold_edges"]},
    "uv": {"fields": ["source", "layer", "islands", "marked_seams", "split_edges"]},
}


def _error(code, message, **details):
    info = {"code": code, "message": message}
    if details:
        info["details"] = details
    return {"ok": False, "error": info}


def _failure(exc):
    if isinstance(exc, QueryError):
        return _error(exc.code, str(exc), **exc.details)
    if isinstance(exc, ImportError) and exc.name == "bpy":
        return _error("NO_HOST", "需要在 Blender 内执行查询。离线可用 catalog 和 help。")
    # 原始异常可能包含用户文件名或场景内容。
    return _error("HOST_ERROR", "查询失败，未取得可靠读数。", exception=type(exc).__name__)


def _signature(fn):
    sig = inspect.signature(fn)
    timeout = inspect.Parameter("timeout", inspect.Parameter.KEYWORD_ONLY, default=_DEFAULT_TIMEOUT)
    return sig.replace(parameters=[*sig.parameters.values(), timeout])


def catalog(query=None):
    """按名称或说明检索公开的只读查询，返回短签名列表。"""
    if query is not None and not isinstance(query, str):
        return _error("INVALID_ARGUMENT", "query 必须为字符串或 None。")
    text = (query or "").casefold()
    return [{"name": name, "signature": name + str(_signature(fn)), "read_only": True}
            for name, fn in QUERIES.items() if text in (name + " " + (fn.__doc__ or "")).casefold()]


def help(tool):
    """离线获取单项签名、使用条件、可选字段、示例和时限。"""
    if not isinstance(tool, str) or tool not in QUERIES:
        return _error("UNKNOWN_TOOL", "请使用 catalog 中的查询名。")
    fn = QUERIES[tool]
    return {
        "name": tool, "signature": tool + str(_signature(fn)), "read_only": True,
        "requires": "Blender 主线程，当前场景与视图层",
        "description": inspect.getdoc(fn),
        "fields": list(FIELDS[tool]),
        "default_fields": list(DEFAULT_FIELDS.get(tool, FIELDS[tool])),
        **({"sources": list(SOURCES)} if tool in ("mesh", "topology", "uv") else {}),
        **({"types": list(OBJECT_TYPES)} if tool == "objects" else {}),
        "limit": [1, 100], "timeout": "默认 5 秒，范围 (0, 3600]。整批共用，无法抢占宿主调用。",
        "example": {"tool": tool, "args": deepcopy(_EXAMPLES[tool])},
    }


def _prepare(name, args):
    if not isinstance(name, str) or name not in QUERIES:
        raise QueryError("UNKNOWN_TOOL", "请使用 catalog 中的查询名。")
    if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
        raise QueryError("INVALID_ARGUMENT", "args 必须为字符串键字典。")
    fn = QUERIES[name]
    try:
        inspect.signature(fn).bind(**args)
    except TypeError as exc:
        raise QueryError("INVALID_ARGUMENT", "参数名或数量不符合签名，请检查 help。") from exc
    return fn(**args)


def _read(operation):
    if threading.current_thread() is not threading.main_thread():
        raise QueryError("WRONG_THREAD", "宿主查询只能在主线程执行。")
    check_time()
    data = operation()
    try:
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise QueryError("INVALID_RESULT", "读数非有限或未转换为 JSON 数据。") from exc
    check_time()
    return {"ok": True, "data": data}


def call(tool, /, *, timeout=_DEFAULT_TIMEOUT, **args):
    """预检后读取一项。成功看 data，失败看 error.code。"""
    try:
        with time_budget(timeout):
            return _read(_prepare(tool, args))
    except Exception as exc:
        return _failure(exc)


def batch(steps, *, timeout=_DEFAULT_TIMEOUT):
    """预检整批参数，再逐项读取。遇错停止，未执行项标记 skipped。"""
    count = len(steps) if isinstance(steps, (list, tuple)) else 0
    report = {"ok": False, "atomic": False, "requested": count, "completed": 0, "results": []}
    if not 1 <= count <= _MAX_STEPS:
        return {**report, **_error("INVALID_BATCH", "steps 必须为 1 至 32 项的列表或元组。")}
    results = report["results"]
    for i, step in enumerate(steps):
        name = step.get("tool") if isinstance(step, dict) else None
        results.append({"index": i, "tool": name if isinstance(name, str) and name in QUERIES else None,
                        "ok": False, "status": "skipped"})
    phase = "preflight"
    index = None
    try:
        with time_budget(timeout):
            prepared = []
            for index, step in enumerate(steps):
                check_time()
                if (not isinstance(step, dict) or "tool" not in step
                        or set(step) - {"tool", "args"}):
                    raise QueryError("INVALID_STEP", "步骤需要 tool，另可提供 args。")
                prepared.append(_prepare(step["tool"], step.get("args", {})))
            phase = "read"
            for index, operation in enumerate(prepared):
                value = _read(operation)
                results[index].update(value, status="ok")
                report["completed"] += 1
    except Exception as exc:
        failure = _failure(exc)
        if index is not None:
            results[index].update(failure, status="error")
        report.update(failure, phase=phase, failed_index=index)
        return report
    report["ok"] = True
    return report


def _shortcut(name):
    def query(**args):
        return call(name, **args)

    query.__name__ = query.__qualname__ = name
    query.__doc__ = QUERIES[name].__doc__
    query.__signature__ = _signature(QUERIES[name])
    return query


scene, objects, mesh, topology, uv = (_shortcut(name) for name in ("scene", "objects", "mesh", "topology", "uv"))
