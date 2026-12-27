"""逐帧复查、调用单帧事务和恢复时间。仅保留普通数据与同会话冲突凭据。"""

from copy import deepcopy
from secrets import token_hex

from . import _still
from ._changes import _exclusive
from ._core import QueryError, check_time, checked, recovery_scope
from ._materials import resolve
from ._plans import digest
from ._queries import _host, _invalid, _uid
from ._sequence_plan import markers, plan_render_sequence, status
from ._shaders import _text


_pending = {}


def _position(record):
    bpy, scene, _ = _host()
    if (_uid(scene) != record["scene_uid"] or scene.frame_current != record["frame"] or scene.frame_subframe
            or _uid(scene.camera) != record["camera"] or markers(scene) != record["markers"]):
        raise QueryError("POSITION_CHANGED", "当前场景、帧、相机或标记与预期不同")
    return bpy, scene


def _return(record):
    try:
        bpy, scene = _position(record)
        if record.get("inner"):
            result = _still._restore_pending(record["inner"])
            record.pop("inner")
            record["staging"] = result["staging"]
    except (Exception, KeyboardInterrupt) as error:
        if isinstance(error, QueryError) and error.details.get("recovery_started"):
            raise
        raise QueryError("RESTORE_CONFLICT", "请先核对帧、标记、相机和合成现场",
                         recovery_started=False, restored=False) from error
    base = record["original"]
    try:
        original = resolve(scene.objects, base["camera"]["uid"], "CAMERA")
        scene.frame_set(base["frame"])
        if scene.camera != original:
            scene.camera = original
        if (_still.trees._guard(base["originals"]) != base["guard"]
                or _still._scope(bpy, scene) != base["scope"]):
            raise QueryError("CHANGE_MISMATCH", "基线未完全恢复")
    except (Exception, KeyboardInterrupt) as error:
        raise QueryError("RESTORE_FAILED", "已开始恢复，请核对场景时间、相机和原始设置",
                         recovery_started=True, restored=False) from error


def restore_sequence(*, token):
    """仅用于序列恢复冲突。在原进程核对外部变化后恢复合成现场、原帧和相机，不重渲。"""
    _text("token", token)

    def run():
        with _exclusive():
            if token not in _pending:
                raise QueryError("UNKNOWN_RECOVERY", "恢复凭据不存在或已用过")
            record = _pending[token]
            check_time()
            with recovery_scope():
                _return(record)
                del _pending[token]
                return dict(restored=True, frame=record["original"]["frame"], staging=record.get("staging"))
    return run


def _visit(row, record):
    _, scene = _position(record)
    record.update(frame=row["frame"], camera=row["camera"]["uid"])
    scene.frame_set(row["frame"])
    _position(record)
    args = dict(scene_uid=record["scene_uid"], output_dir=row["directory"])
    shot, _, _, _ = _still._inspect(args, allow_existing=row["status"] == "COMPLETE")
    if (not shot["ready"] or shot["camera"] != row["camera"] or shot["size"] != row["size"]
            or shot["formats"] != row["formats"] or shot["output"]["parent"] != row["parent"]):
        raise QueryError("FRAME_MISMATCH", "帧求值后的相机、输出或执行条件与静态预检不同")
    guard = _still.trees._guard(shot["originals"], session=False)
    return shot, digest((shot["scope"], guard, shot["formats"]))


def _render(plan, record, completed, rendered):
    states = {}
    # 所有帧先经过一次实际求值，再开始第一张图。逐帧执行前仍需复核变化。
    for row in checked(plan["items"]):
        key = str(row["frame"])
        record.update(at=row["frame"], phase="PREFLIGHT")
        _, states[key] = _visit(row, record)
        if key in completed and states[key] != completed[key]["state"]:
            raise QueryError("FRAME_CHANGED", "已完成帧的求值设置不同，未复用旧图")
    # 切帧可能触发回调。最后一帧的回调也可能影响第一帧的目录。
    for row in checked(plan["items"]):
        record.update(at=row["frame"])
        if status(row, completed.get(str(row["frame"]))) != row["status"]:
            raise QueryError("OUTPUT_CHANGED", "逐帧预检期间目录状态改变")
    for row in checked(plan["items"]):
        key = str(row["frame"])
        record.update(at=row["frame"], phase="RENDER")
        if key in completed:
            continue
        shot, actual = _visit(row, record)
        if actual != states[key]:
            raise QueryError("FRAME_CHANGED", "逐帧预检后设置发生变化")
        result = _still._execute(shot)
        completed[key] = dict(state=actual, files=digest(result["files"]))
        rendered.append(row["frame"])
    for row in checked(plan["items"]):
        record.update(at=row["frame"], phase="VERIFY")
        if status(row, completed[str(row["frame"])]) != "COMPLETE":
            raise QueryError("OUTPUT_CHANGED", "完成帧文件在渲染期间发生变化")
    check_time()


def _execute(inspect, supplied):
    plan = inspect()
    if digest(plan) != digest(supplied):
        raise QueryError("STALE_PLAN", "序列计划、输出占用或当前场景已改变")
    if not plan["ready"]:
        raise QueryError("RENDER_BLOCKED", "序列存在阻断项", blockers=plan["blockers"])
    args, base = plan["args"], plan["original"]
    record = dict(original=base, frame=base["frame"], camera=base["camera"]["uid"],
                  markers=plan["markers"], scene_uid=args["scene_uid"], at=None, phase="PREFLIGHT")
    old = args["resume"]
    completed = {str(n): old["completed"][str(n)] for n in plan["complete"]}
    rendered = []
    progress = dict(rendered=rendered, skipped=plan["complete"],
                    resume=dict(source=plan["source"], completed=completed))
    failure = None
    try:
        _render(plan, record, completed, rendered)
    except (Exception, KeyboardInterrupt) as error:
        failure = error
        if isinstance(error, QueryError) and error.code == "RESTORE_CONFLICT":
            record["inner"] = error.details.pop("recovery", None)
            record["staging"] = error.details.get("staging")
    finally:
        with recovery_scope():
            try:
                if isinstance(failure, QueryError) and failure.code == "RESTORE_FAILED":
                    raise QueryError("RESTORE_FAILED", "单帧恢复异常，保留当前帧，请人工核对现场",
                                     recovery_started=True, restored=False, cause=failure.details)
                if record.get("inner"):
                    raise QueryError("RESTORE_CONFLICT", "单帧恢复遇到外部变化，保留时间和合成现场",
                                     recovery_started=False, restored=False)
                _return(record)
            except QueryError as conflict:
                if conflict.code == "RESTORE_CONFLICT":
                    token = token_hex(16)
                    _pending[token] = record
                    conflict.details["recovery"] = token
                conflict.details.update(progress, frame=record["at"], phase=record["phase"],
                                        staging=record.get("staging"))
                raise
    if failure is not None:
        code = failure.code if isinstance(failure, QueryError) else (
            "CANCELLED" if isinstance(failure, KeyboardInterrupt) else "SEQUENCE_FAILED")
        raise QueryError(code, "序列停止，已恢复原时间和设置。核对回执后再预检缺帧",
                         **progress, frame=record["at"], phase=record["phase"], restored=True,
                         cause=failure.details if isinstance(failure, QueryError) else {}) from failure
    return dict(progress, restored=True, frame=base["frame"], camera=base["camera"])


def render_sequence(*, plan):
    """执行 plan_render_sequence 完整 data。切帧逐项核对后调用单帧隔离渲染，自动恢复原帧和相机。

    核对 rendered、skipped 和 resume。中断不自动重试，保留已交付帧，见 error.details.resume。
    携完整 resume 重新预检后仅渲缺帧。恢复冲突先用 restore_sequence。时限为整批共享。
    """
    if type(plan) is not dict or type(plan.get("args")) is not dict:
        _invalid("plan", "需要完整序列计划")
    try:
        digest(plan)
        supplied = deepcopy(plan)
        inspect = plan_render_sequence(**supplied["args"])
    except (TypeError, ValueError, RecursionError, OverflowError):
        _invalid("plan", "序列计划须为有限 JSON 数据")

    def run():
        with _exclusive():
            return _execute(inspect, supplied)
    return run
