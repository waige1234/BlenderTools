"""同一 Blender 主线程分步执行小型只读查询。只持有参数、读数和本模块的回调。"""

from copy import deepcopy
import json
import re

from . import _core
from ._changes import _exclusive
from ._core import QueryError, check_time, checked, time_budget
from ._physics import _arguments
from ._plans import digest
from ._queries import _host, _invalid, _page, _uid


ALLOWED = ("scene", "objects", "mesh", "topology", "uv", "modifiers", "physics", "cloth", "hair",
           "simulation_caches", "simulation_result", "asset_check", "rig_check", "animation_check", "quality_regression")
MAX_BYTES = 1024 * 1024
MAX_RECORDS = 32
_records = {}
_released = set()
_active = None


def _id(value):
    if type(value) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        _invalid("run_id", "使用 1 至 64 位字母、数字、下划线或短横线")


def _steps(steps):
    from . import _prepare
    if type(steps) is not list or not 1 <= len(steps) <= 32:
        _invalid("steps", "需要 1 至 32 个只读步骤")
    try:
        raw = json.dumps(steps, allow_nan=False, ensure_ascii=False).encode()
        if len(raw) > 65536 or json.loads(raw) != steps:
            _invalid("steps", "步骤须为不超过 64 KiB 的 JSON 数据")
    except (TypeError, ValueError, OverflowError, RecursionError):
        _invalid("steps", "步骤须为有限 JSON 数据")
    result = []
    for step in checked(steps):
        if type(step) is not dict or set(step)-{"tool", "args"} or step.get("tool") not in ALLOWED:
            _invalid("steps", "仅支持帮助中列出的只读工具")
        name, args = step["tool"], deepcopy(step.get("args", {}))
        _prepare(name, args)  # 仅校验，不保留闭包或 RNA 引用。
        result.append(dict(tool=name, args=args))
    return result


def _context():
    bpy, scene, layer = _host()
    window = bpy.context.window
    return digest([bpy.data.filepath, window.as_pointer() if window else None, scene.session_uid, layer.name,
                   bpy.context.mode,
                   scene.frame_current, scene.frame_subframe, _uid(layer.objects.active),
                   sorted(obj.session_uid for obj in checked(layer.objects) if obj.select_get(view_layer=layer))])


def _lookup(run_id):
    import bpy
    if run_id not in _records:
        raise QueryError("TASK_RELEASED" if run_id in _released else "UNKNOWN_TASK",
                         "当前进程和模块没有可用的任务记录")
    return _records[run_id]


def _status(r):
    done, total = len(r["items"]), len(r["steps"])
    now = _core.monotonic() if r["ended"] is None else r["ended"]
    return dict(run_id=r["id"], state=r["state"], dispatch=r["dispatch"], completed=done,
                total=total, progress=done/total, elapsed=now-r["start"], deadline_seconds=r["budget"],
                deadline_reached=now >= r["end"], terminal=r["ended"] is not None,
                failed_index=r["failed_index"], error=deepcopy(r["error"]), result_digest=r["digest"])


def _detach(in_timer=False):
    import bpy
    handlers = bpy.app.handlers.load_pre
    if _before_load in handlers:
        handlers.remove(_before_load)
    if not in_timer and bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)


def _finish(r, state, *, error=None, failed_index=None, in_timer=False):
    global _active
    r.update(state=state, error=error, failed_index=failed_index, ended=_core.monotonic())
    _active = None
    _detach(in_timer)


def _before_load(*_):
    if _active is not None:
        _finish(_active, "INVALIDATED", error=dict(code="FILE_RELOAD", message="文件即将重载，未继续读取"))


def _query(step):
    from . import _prepare, _read
    return _read(_prepare(step["tool"], step["args"]))["data"]


def _step(r, in_timer=False):
    from . import _failure
    index = len(r["items"])
    r["state"] = "RUNNING"
    try:
        remaining = r["end"]-_core.monotonic()
        if remaining <= 0:
            raise QueryError("TIMEOUT", "任务截止时间已到")
        with time_budget(remaining):
            if _context() != r["context"]:
                raise QueryError("CONTEXT_CHANGED", "场景、视图层、帧、模式、活动对象或选择发生变化")
            step = r["steps"][index]
            item = dict(index=index, tool=step["tool"], data=_query(step))
            if _context() != r["context"]:
                raise QueryError("CONTEXT_CHANGED", "读取期间现场改变，未保留本步结果")
            size = len(json.dumps(item, ensure_ascii=False, allow_nan=False).encode())
            if size + r["bytes"] > MAX_BYTES:
                raise QueryError("TASK_RESULT_LIMIT", "已达 1 MiB 结果上限，请减少字段或分页")
            checksum = digest([r["digest"], item])
            check_time()
        if _core.monotonic() >= r["end"]:
            raise QueryError("TIMEOUT", "结果晚于截止时间，未计入进度")
    except Exception as exc:
        error = _failure(exc)["error"]
        state = {"TIMEOUT": "TIMED_OUT", "CONTEXT_CHANGED": "INVALIDATED"}.get(error["code"], "FAILED")
        _finish(r, state, error=error, failed_index=index, in_timer=in_timer)
        return
    r["items"].append(item)
    r["bytes"] += size
    r["digest"] = checksum
    if len(r["items"]) == len(r["steps"]):
        _finish(r, "SUCCEEDED", in_timer=in_timer)


def _tick():
    # 由窗口事件循环调用。返回 None 让 Blender 自行移除当前定时器。
    if _active is None:
        return None
    try:
        with _exclusive():
            _step(_active, True)
    except QueryError as exc:
        if exc.code != "BUSY":
            raise
        # 其他宿主操作嵌套推进了主循环，等下一轮再检查截止时间。
    return .05 if _active is not None else None


def start_task(*, run_id, steps, deadline_seconds=60):
    """提交只读分步任务。窗口定时器自动推进，后台用 advance_task。相同 run_id 和请求只返回原状态。
    deadline_seconds 从提交计时，含排队，范围 (0, 3600]。单次调用的 timeout 另计。
    """
    _id(run_id)
    if type(deadline_seconds) not in (int, float) or not 0 < deadline_seconds <= 3600:
        _invalid("deadline_seconds", "需要大于 0 且不超过 3600 的秒数")
    prepared = _steps(steps)
    request = digest([run_id, prepared, float(deadline_seconds)])

    def run():
        global _active
        import bpy
        with _exclusive():
            if run_id in _records:
                if _records[run_id]["request"] != request:
                    raise QueryError("TASK_ID_CONFLICT", "运行标识已绑定其他请求")
                return _status(_records[run_id])
            if run_id in _released:
                raise QueryError("TASK_RELEASED", "运行标识已用过，请为新任务指定新标识")
            if _active is not None:
                raise QueryError("BUSY", "同一模块只推进一个任务", run_id=_active["id"])
            if len(_records) >= MAX_RECORDS:
                raise QueryError("TASK_LIMIT", "请先核查并释放已结束任务")
            start = _core.monotonic()
            r = dict(id=run_id, steps=prepared, request=request, digest=request, context=_context(),
                     start=start, budget=deadline_seconds, end=start+deadline_seconds, ended=None,
                     dispatch="MANUAL" if bpy.app.background else "TIMER", state="QUEUED",
                     bytes=0, items=[], error=None, failed_index=None)
            check_time()
            try:
                bpy.app.handlers.load_pre.append(_before_load)
                if not bpy.app.background:
                    bpy.app.timers.register(_tick, first_interval=.05)
            except Exception:
                _detach()
                raise
            _records[run_id] = _active = r
            return _status(r)
    return run


def task_status(*, run_id):
    """按运行标识读取进度、累计时间、错误和截止标记。不会推进任务。后台到期后须推进一次结算。"""
    _id(run_id)
    return lambda: _status(_lookup(run_id))


def advance_task(*, run_id):
    """在后台主线程最多执行一个步骤。任务终态不重复执行，窗口交给定时器。"""
    _id(run_id)

    def run():
        with _exclusive():
            r = _lookup(run_id)
            if r["ended"] is None:
                if r["dispatch"] != "MANUAL":
                    raise QueryError("AUTO_TASK", "窗口主循环自动推进")
                _step(r)
            return _status(r)
    return run


def cancel_task(*, run_id):
    """在步骤之间停止后续工作，保留已完成结果。已到期先结算超时，已结束原样返回。"""
    _id(run_id)

    def run():
        with _exclusive():
            r = _lookup(run_id)
            if r["ended"] is None:
                if _core.monotonic() >= r["end"]:
                    _finish(r, "TIMED_OUT", error=dict(code="TIMEOUT", message="任务截止时间已到"))
                else:
                    _finish(r, "CANCELLED")
            return _status(r)
    return run


def task_result(*, run_id, offset=0, limit=5, recheck=False):
    """核对已保存的结果摘要，分页返回已完成步骤。recheck 在相同现场重读本页并逐项比较。
    complete 仅表示所有步均成功。结果可能是部分数据，当前一致性单独查看 matches。
    """
    _id(run_id)
    _arguments(None, offset, limit)
    if type(recheck) is not bool:
        _invalid("recheck", "需要布尔值")

    def read():
        r = _lookup(run_id)
        checksum = digest([run_id, r["steps"], float(r["budget"])])
        for item in checked(r["items"]):
            checksum = digest([checksum, item])
        if checksum != r["digest"]:
            raise QueryError("TASK_RESULT_MISMATCH", "保存的请求与结果摘要不符")
        if recheck and _context() != r["context"]:
            raise QueryError("CONTEXT_CHANGED", "任务现场已变，未重读")

        def describe(item):
            row = deepcopy(item)
            if recheck:
                from . import _failure
                try:
                    current = _query(r["steps"][item["index"]])
                    row["matches"] = digest(current) == digest(item["data"])
                except Exception as exc:
                    error = _failure(exc)["error"]
                    if error["code"] == "TIMEOUT":
                        raise
                    row.update(matches=False, error=error)
            return row

        page = _page(r["items"], offset, limit, describe)
        return dict(task=_status(r), complete=r["state"] == "SUCCEEDED", integrity_verified=True,
                    matches=all(x["matches"] for x in page["items"]) if recheck and page["items"] else None,
                    **page)
    return read


def release_task(*, run_id):
    """仅释放已结束任务的保留结果。模块内保留用过的标识，禁止重放。"""
    _id(run_id)

    def run():
        with _exclusive():
            r = _lookup(run_id)
            if r["ended"] is None:
                raise QueryError("BUSY", "任务尚未结束")
            _released.add(run_id)
            del _records[run_id]
            return dict(run_id=run_id, released=True)
    return run
