"""后台同步与独立工厂窗口原生任务共用副本、恢复和无覆盖交付。"""

from copy import deepcopy
from secrets import token_hex

from . import _bake_copy as copies, _bake_delivery as delivery, _bake_state as state, _still_files as files
from . import _projection
from ._changes import _exclusive
from ._core import QueryError, check_time, recovery_scope
from ._plans import digest
from ._queries import _host, _invalid
from ._shaders import _text


_running = {}
_conflicts = {}
_pending = {}


def _hooks(bpy, record):
    def watch(kind):
        def event(obj, *unused):
            if obj.session_uid == record["copy"]:
                record["events"].append(kind)
        return event
    for kind in ("pre", "cancel", "complete"):
        fn = watch(kind)
        record["handlers"][kind] = fn
        getattr(bpy.app.handlers, "object_bake_"+kind).append(fn)


def _detach(bpy, record):
    for kind, fn in record.pop("handlers", {}).items():
        hooks = getattr(bpy.app.handlers, "object_bake_"+kind)
        if fn in hooks:
            hooks.remove(fn)


def _invoke(bpy, options, interactive):
    return bpy.ops.object.bake("INVOKE_DEFAULT" if interactive else "EXEC_DEFAULT", **options)


def _details(record):
    return dict(started=record["started"], phase=record["phase"], events=list(record["events"]),
                **delivery.progress(record))


def _backend(record):
    if record.get("atlas"):
        from . import _atlas_bake
        return _atlas_bake
    return _projection if record.get("sources") else copies


def _publish(record, token=None):
    record["phase"] = "DELIVER"
    try:
        guard = (_backend(record) if record.get("atlas") else _projection).recheck(record)
        if guard != record["source"] or state.selection() != record["selection"]:
            raise QueryError("SOURCE_CHANGED", "交付前现场改变")
        result = delivery.deliver(record)
    except (Exception, KeyboardInterrupt) as error:
        key = token or token_hex(16)
        _pending[key] = record
        code = error.code if isinstance(error, QueryError) else (
            "CANCELLED" if isinstance(error, KeyboardInterrupt) else "DELIVERY_FAILED")
        raise QueryError(code, "已恢复场景。请核实交付清单和暂存目录，未自动重试",
                         restored=True, resume=key, **_details(record)) from error
    if token is not None:
        del _pending[token]
    if record.get("atlas"):
        result["atlas"] = record["atlas_result"]
    if "applied" in record:
        result["projection"] = record["applied"]
    return dict(result, status="FINISHED", events=list(record["events"]), resumed=token is not None)


def _finish(record, error=None):
    try:
        if error is None:
            check_time()
            record["phase"] = "SAVE"
            _backend(record).verify(record)
            bpy, scene, _ = _host()
            target = record["members"][0] if record.get("atlas") else record
            if record.get("sources") or record.get("atlas"):
                scene = _projection.scene_for(target, bpy)
            delivery.stage(record, scene, copies.targets(target, bpy))
            if record.get("atlas"):
                _backend(record).inspect_stage(record)
            check_time()
    except (Exception, KeyboardInterrupt) as exc:
        error = exc
    finally:
        record.pop("atlas_owners", None)
        with recovery_scope():
            try:
                _backend(record).restore(record)
            except QueryError as failure:
                if failure.code == "RESTORE_CONFLICT":
                    key = token_hex(16)
                    _conflicts[key] = record
                    failure.details["recovery"] = key
                failure.details.update(_details(record))
                raise
    if error is not None:
        with recovery_scope():
            retained = files.release_empty(record["layout"], record["stamp"])
        code = error.code if isinstance(error, QueryError) else (
            "CANCELLED" if isinstance(error, KeyboardInterrupt) else "BAKE_FAILED")
        details = _details(record)
        if code == "ATLAS_EDGE_CONTAMINATION":
            details["edge_check"] = error.details.get("report")
        if code in ("ATLAS_MARGIN_COLLISION", "ATLAS_MARGIN_BORDER", "ATLAS_PIXEL_CONFLICT"):
            details["conflict"] = error.details
        if not retained:
            details["staging"] = None
        raise QueryError(code, "烘焙未交付，现场已恢复。请核对保留文件",
                         restored=True, **details) from error
    return _publish(record)


def _launch(plan):
    bpy, _, _ = _host()
    args = plan["args"]
    evaluated = args.get("geometry_source") == "EVALUATED"
    record = dict(uid=args.get("object_uid"), source=plan["guard"], selection=state.selection(),
                  controls=_projection.controls(args),
                  sources=args.get("source_uids"), atlas="object_uids" in args, margin_px=args.get("margin_px", 0),
                  projection_uv=plan["report"]["bake_options"]["uv_layer"] if evaluated else None,
                  phase="COPY", started=False, events=[], handlers={},
                  owned={kind: [] for kind in ("objects", "meshes", "materials", "images")})
    check_time()
    record.update(delivery.reserve(plan))
    error = None
    try:
        record["copy"] = _backend(record).create(record, plan)
        record["phase"] = "BAKE"
        if args["interactive"]:
            _hooks(bpy, record)
        check_time()
        record["started"] = True
        options = plan["report"]["bake_options"]
        if record["sources"] or record["atlas"]:
            status = _backend(record).invoke(record, bpy, options, _invoke)
        else:
            status = _invoke(bpy, options, args["interactive"])
        if "CANCELLED" in status:
            raise QueryError("CANCELLED", "宿主取消烘焙")
        if status == {"RUNNING_MODAL"} and args["interactive"]:
            key = token_hex(16)
            _running[key] = record
            return dict(status="RUNNING", job=key, restored=False, delivered=[])
        if args["interactive"] and "cancel" in record["events"]:
            raise QueryError("CANCELLED", "宿主取消烘焙")
        if status != {"FINISHED"}:
            raise QueryError("BAKE_FAILED", "未确认宿主烘焙完成")
    except (Exception, KeyboardInterrupt) as exc:
        error = exc
    _detach(bpy, record)
    return _finish(record, error)


def bake(*, plan):
    """仅执行 plan_bake_execution 的完整 data。独立副本烘焙，先恢复再交付。不会重发或覆盖。

    后台支持自身 EMIT 或指定来源的 NORMAL、AO 投射。工厂窗口仅支持 EMIT。
    成功投射时，projection.normal_y 或 projection.ao_samples 记录临时场景采用的方向或采样数。
    EVALUATED 只投射已核准的静态求值网格，原件修改器不应用、不移除。
    多对象图集逐件烘焙，检查实际像素归属后合并，返回 atlas.members 各件覆盖像素及 uncovered。
    正边距图集另返回 atlas.padding 填充统计和 atlas.edge_check 暂存 PNG 边缘复核。
    零边距图集返回 atlas.profile 用于复查原始覆盖区，不生成边距或边缘检查结果。
    共用图集内有多岛对象时另查 atlas.island_check，完整时用 atlas.island_profile 定位岛间串色。
    工厂窗口返回 RUNNING 时保留 job，等待主循环后用 finish_bake 读取并收尾。
    错误详情的 recovery 用于 restore_bake，resume 仅供 resume_bake 继续交付。超时不能抢占同步操作符。
    """
    if type(plan) is not dict or type(plan.get("args")) is not dict:
        _invalid("plan", "需要完整执行预检")
    try:
        digest(plan)
        supplied = deepcopy(plan)
        inspect = state.plan_bake_execution(**supplied["args"])
    except (TypeError, ValueError, RecursionError, OverflowError):
        _invalid("plan", "需要有效的 JSON 执行计划")

    def run():
        with _exclusive():
            if _running or _conflicts:
                raise QueryError("BUSY", "请先完成当前烘焙或处理恢复冲突")
            fresh = inspect()
            if digest(fresh) != digest(supplied):
                raise QueryError("STALE_PLAN", "源图、材质、几何、现场、路径或计划已改变")
            if not fresh["ready"]:
                raise QueryError("BAKE_BLOCKED", "不满足独立烘焙条件", blockers=fresh["blockers"])
            return _launch(fresh)
    return run


def finish_bake(*, job):
    """仅在原工厂窗口和同一模块调用。运行中返回 RUNNING，不阻塞。结束后核对回调并恢复、交付。"""
    _text("job", job)

    def run():
        with _exclusive():
            if job not in _running:
                raise QueryError("UNKNOWN_JOB", "任务不存在或已收尾")
            bpy, _, _ = _host()
            if bpy.app.is_job_running("OBJECT_BAKE"):
                return dict(status="RUNNING", job=job, restored=False, delivered=[])
            record = _running.pop(job)
            _detach(bpy, record)
            events = record["events"]
            error = None
            if "cancel" in events:
                error = QueryError("CANCELLED", "收到原生取消回调")
            elif events != ["pre", "complete"]:
                error = QueryError("BAKE_UNCONFIRMED", "未收到完整的烘焙回调")
            return _finish(record, error)
    return run


def restore_bake(*, token):
    """外部冲突解除后在原进程按 recovery 仅恢复副本现场。保留非空暂存，不交付或重新烘焙。"""
    _text("token", token)

    def run():
        with _exclusive():
            if token not in _conflicts:
                raise QueryError("UNKNOWN_RECOVERY", "恢复凭据不存在或已用过")
            record = _conflicts[token]
            check_time()
            with recovery_scope():
                _backend(record).restore(record)
                del _conflicts[token]
                retained = files.release_empty(record["layout"], record["stamp"])
                return dict(restored=True, staging=record["layout"]["directory"] if retained else None)
    return run


def resume_bake(*, token):
    """只补交已核验的暂存文件。核对原场景、已交付文件身份与内容，拒绝覆盖。使用同一模块的 resume。"""
    _text("token", token)

    def run():
        with _exclusive():
            if token not in _pending:
                raise QueryError("UNKNOWN_RECOVERY", "交付凭据不存在或已用过")
            return _publish(_pending[token], token)
    return run
