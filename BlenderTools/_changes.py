"""执行已预检的建模、形变和姿势操作。恢复记录不跨请求缓存 RNA。"""

from array import array
from contextlib import contextmanager
from copy import deepcopy
from secrets import token_hex

from ._core import QueryError, check_time, recovery_scope
from ._plans import PLANNERS, _base, _modifier_id, _restore_active, active, digest, measure, resolve, stack
from ._queries import _invalid
from . import _constraint_edit, _curve_edit, _mesh_edit, _pose_edit, _sculpt_edit, _shape_edit, _weight_edit
from ._repair import MeshPlan
from . import _bevel_edges, _uv_pack
from . import _compositor_edit, _geometry_input_edit, _material_edit
from . import _keyframe_edit, _nla_edit, _support_edit, _transfer


_pending = {}
_busy = False


@contextmanager
def _exclusive():
    global _busy
    if _busy:
        raise QueryError("BUSY", "正在执行建模或恢复，禁止递归写入")
    _busy = True
    try:
        yield
    finally:
        _busy = False


def _conflict():
    raise QueryError("RESTORE_CONFLICT", "现场已改变，未继续覆盖，请重新检查修改器栈")


def _match(condition):
    if not condition:
        raise QueryError("CHANGE_MISMATCH", "实际写入与预期不符")


def _configure(mod, spec, operand):
    if spec["action"] == "BOOLEAN":
        mod.operand_type = "OBJECT"
        mod.solver = "EXACT"
        mod.material_mode = "INDEX"
        mod.operation = spec["operation"]
        mod.object = operand
        _match(mod.object == operand and mod.operation == spec["operation"] and
               mod.solver == "EXACT" and mod.operand_type == "OBJECT" and mod.material_mode == "INDEX")
    else:
        mod.affect = "EDGES"
        mod.limit_method = "NONE"
        mod.offset_type = "OFFSET"
        mod.use_clamp_overlap = True
        mod.width = spec["width"]
        mod.segments = spec["segments"]
        _match(mod.affect == "EDGES" and mod.limit_method == "NONE" and mod.offset_type == "OFFSET"
               and mod.use_clamp_overlap and mod.width == array("f", [spec["width"]])[0]
               and mod.segments == spec["segments"])
    _match(mod.show_viewport and mod.show_render)


def _write(obj, operand, record):
    """记录实际新增项，移动只接受精确的目标排列，不依赖 API 的返回状态。"""
    mods = obj.modifiers
    spec = record["spec"]
    old = record["original"]
    if spec["action"] == "MOVE":
        order = old.copy()
        order.insert(spec["to_index"], order.pop(record["from_index"]))
        record["expected"] = order
        mods.move(record["from_index"], spec["to_index"])
    else:
        mod = mods.new(spec["name"], spec["action"])
        record["created"] = _modifier_id(mod)
        try:
            _match(mod.name == spec["name"] and mod.type == spec["action"])
            _configure(mod, spec, operand)
        finally:
            rows = stack(obj)
            if rows[:-1] == old and rows[-1][:4] == record["created"]:
                record["expected"] = rows
    _match(stack(obj) == record["expected"])
    if record["active"] is not None:
        _restore_active(obj, record["active"])
    record["post_active"] = active(obj)


def _check_state(record, obj):
    if stack(obj) != record["expected"] or active(obj) != record["post_active"]:
        _conflict()


def _verified_base(record):
    bpy, scene, layer, obj, operand = resolve(record["spec"])
    if _base(bpy, scene, layer, obj, operand)[0] != record["base"]:
        _conflict()
    return bpy, layer, obj


def _verify_change(record):
    bpy, layer, obj = _verified_base(record)
    _check_state(record, obj)
    after = measure(bpy, layer, obj)
    # 求值可触发宿主回调，核验后重新定位，避免沿用回调之前的对象引用。
    _, _, obj = _verified_base(record)
    _check_state(record, obj)
    return after


def _reverse(record, layer, obj):
    spec = record["spec"]
    old = record["original"]
    rows = stack(obj)
    if rows != old:
        if rows != record["expected"]:
            _conflict()
        if "post_active" in record and active(obj) != record["post_active"]:
            _conflict()
        if spec["action"] == "MOVE":
            obj.modifiers.move(spec["to_index"], record["from_index"])
        else:
            added = obj.modifiers[-1]
            if _modifier_id(added) != record["created"] or rows[:-1] != old:
                _conflict()
            obj.modifiers.remove(added)
    if stack(obj) != old:
        _conflict()
    _restore_active(obj, record["active"])
    layer.update()
    bpy, layer, obj = _verified_base(record)
    now = measure(bpy, layer, obj)
    _, _, obj = _verified_base(record)
    if now != record["before"] or stack(obj) != old or active(obj) != record["active"]:
        raise QueryError("RESTORE_FAILED", "逆操作后读数未回到基线，请核对现场")
    return now


def _undo(record):
    """显式恢复时先在时限内检查，自动补偿由调用方豁免时限。"""
    started = False
    try:
        if "after" in record and _verify_change(record) != record["after"]:
            _conflict()
        _, layer, obj = _verified_base(record)
        if "after" in record:
            _check_state(record, obj)
        check_time()
        with recovery_scope():
            started = True
            return _reverse(record, layer, obj)
    except Exception as exc:
        code = exc.code if isinstance(exc, QueryError) else "RESTORE_FAILED"
        if started:
            code = "RESTORE_FAILED"
        raise QueryError(code, "未能确认恢复，须核实现场后再处理", restored=False,
                         recovery_started=started, cause=type(exc).__name__) from exc


def _rebuild(plan):
    if type(plan) is not dict or type(plan.get("args")) is not dict:
        _invalid("plan", "须传入 plan_* 成功回执的完整 data")
    args = plan["args"].copy()
    action = args.pop("action", None)
    if type(action) is not str or "plan_" + action.lower() not in PLANNERS or action != action.upper():
        _invalid("plan", "未知建模动作")
    try:
        run = PLANNERS["plan_" + action.lower()](**args)
        digest(plan)  # 只允许有限且可序列化的输入
        supplied = deepcopy(plan)
    except (ValueError, TypeError, OverflowError, RecursionError):
        _invalid("plan", "计划格式错误或包含非有限数据")
    return run, supplied


def _execute(run, supplied, keep):
    if isinstance(run, _compositor_edit.CompositorPlan):
        return _compositor_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _geometry_input_edit.GeometryInputPlan):
        return _geometry_input_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _material_edit.MaterialPlan):
        return _material_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _support_edit.SupportPlan):
        return _support_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _transfer.TransferPlan):
        return _transfer.execute(run, supplied, keep, _pending)
    if isinstance(run, _nla_edit.NlaPlan):
        return _nla_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _keyframe_edit.KeyframePlan):
        return _keyframe_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _constraint_edit.ConstraintPlan):
        return _constraint_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _pose_edit.PosePlan):
        return _pose_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _shape_edit.ShapePlan):
        return _shape_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _weight_edit.WeightPlan):
        return _weight_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _sculpt_edit.SculptPlan):
        return _sculpt_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _curve_edit.CurvePlan):
        return _curve_edit.execute(run, supplied, keep, _pending)
    if isinstance(run, _uv_pack.UVPackPlan):
        return _uv_pack.execute(run, supplied, keep, _pending)
    if isinstance(run, _bevel_edges.EdgeBevelPlan):
        return _bevel_edges.execute(run, supplied, keep, _pending, _configure)
    if isinstance(run, MeshPlan):
        return _mesh_edit.execute(run, supplied, keep, _pending)
    plan = run()
    # JSON 中 1.0 可能经客户端变成 1。执行参数一律取重新生成且通过校验的计划。
    if plan != supplied:
        raise QueryError("STALE_PLAN", "计划与最新预检不符，请重新预检")
    spec = plan["args"]
    bpy, scene, layer, obj, operand = resolve(spec)
    record = {"spec": spec, "before": plan["before"], "original": stack(obj),
              "active": active(obj), "base": _base(bpy, scene, layer, obj, operand)[0],
              "from_index": plan["change"].get("from_index"), "expected": None}
    if digest((spec, record["base"], record["original"], record["active"],
               plan.get("operand_before"))) != plan["guard"]:
        raise QueryError("STALE_PLAN", "目标在执行前发生变化")
    check_time()
    try:
        # 在一次同步调用内完成写入和身份登记，求值和验证仍受原时限约束。
        with recovery_scope():
            _write(obj, operand, record)
        layer.update()
        after = _verify_change(record)
        record["after"] = after
        result = {"uid": obj.session_uid, "action": spec["action"], "before": plan["before"],
                  "after": after, "geometry_changed": after != plan["before"],
                  "restored": False, "recovery": None}
        digest(result)
        check_time()
        if keep:
            token = token_hex(16)
            _pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except Exception as error:
        reason = error.code if isinstance(error, QueryError) else type(error).__name__
        try:
            with recovery_scope():
                _undo(record)
        except Exception as failure:
            code = failure.code if isinstance(failure, QueryError) else "RESTORE_FAILED"
            raise QueryError(code, "写入未完成且无法确认恢复，请检查现场", restored=False,
                             cause=reason) from failure
        code = error.code if isinstance(error, QueryError) else "CHANGE_FAILED"
        raise QueryError(code, "写入未完成，已核实恢复到基线", restored=True, cause=reason) from error

    with recovery_scope():
        _undo(record)
    result["restored"] = True
    return result


def model(*, plan, keep=False):
    """执行 plan_* 返回的完整 data。默认临时写入并恢复，可能标脏文件，不能用于只读现场。

    keep=True 保留修改器、新顺序、网格或曲线副本、姿势或约束，返回当前模块会话的 recovery。
    局部倒角在网格副本上写独立权重，返回 edge_weight 与 edge_count。栈首模式同时核对原有栈与活动项。
    before 和 after 为实际求值，geometry_changed 指几何读数变化。UV 操作另看
    changed_loops、uv_before、uv_after。雕刻属性另看 changed_count、create_layer 和
    attributes_verified。权重操作另看变化顶点数 changed_count、记录数 change_total
    和求值前后的 world_samples。归一化可能改变形变。
    形态键另看 changes、zero_mask_count 和 copy_key_uid。遮罩为零时存储值仍可改变。
    姿势直接写目标对象的局部通道。pose_changed 比较求值骨骼，geometry_changed 比较蒙皮。
    约束直接调整本骨的既有项。另看 selected、stack 和最终姿势与完整复制目标的差距 target_gap。
    关键帧在独立动作副本上平移，只切换目标对象的绑定。另看 copy_action_uid、channels、
    protected_verified 和 pose_changed。恢复前请保留原动作，即使其使用者为零。
    NLA 只调整指定条带。selected 是条带设置，channels 是混合读数，pose_changed 比较当前帧世界变换。
    跨角色传递在目标动作副本上替换映射曲线。保留两个原动作，恢复前保持源角色、目标及其他绑定不变。
    UV_PACK 在独立网格副本上排布，整组共用一个恢复凭据。检查 evaluated_after 的实际跨对象重叠。
    材质编辑仅在目标对象槽绑定路径副本。贴图编辑另建独立打包图像，使用 restore_model 撤销。
    合成连接调整会新建隔离目录，切换当前场景的树与主图路径。不渲染，恢复时保留已有文件。
    几何节点调整只改目标修改器输入，另看 applied、attributes_changed 与 protected_verified。
    UDIM 编辑会在新建临时目录组装图块，打包后核验并清理临时文件。
    支撑修正在目标副本的根位置曲线上补键，保护旧键。predicted 为采样预测，after 为当前帧实测。
    """
    if type(keep) is not bool:
        _invalid("keep", "keep 须为布尔值")
    run, supplied = _rebuild(plan)

    def execute():
        with _exclusive():
            return _execute(run, supplied, keep)
    return execute


def restore_model(*, token):
    """按本次 model(keep=True) 的 recovery 恢复。冲突时保留外部变化，禁止盲目重试。

    恢复前检查目标、原始数据、栈与求值结果。成功后凭据失效，不重置文件脏标记。
    """
    if type(token) is not str or not token.strip():
        _invalid("token", "token 须为本会话签发的恢复凭据")

    def execute():
        with _exclusive():
            if token not in _pending:
                raise QueryError("UNKNOWN_RECOVERY", "恢复凭据不存在或已使用")
            check_time()
            record = _pending[token]
            if record.get("kind") == "uv_pack":
                baseline = _uv_pack.restore(record)
            elif record.get("kind") == "edge_bevel":
                baseline = _bevel_edges.restore(record)
            elif record.get("kind") == "compositor":
                baseline = _compositor_edit.restore(record)
            elif record.get("kind") == "geometry_input":
                latest = next(key for key in reversed(_pending)
                              if _pending[key].get("kind") == "geometry_input"
                              and _pending[key]["spec"]["uid"] == record["spec"]["uid"])
                if token != latest:
                    raise QueryError("RESTORE_CONFLICT", "请先恢复该对象较新的几何节点调整",
                                     restored=False, recovery_started=False)
                baseline = _geometry_input_edit.restore(record)
            elif record.get("kind") == "nla":
                latest = next(key for key in reversed(_pending) if _pending[key].get("kind") == "nla"
                              and _pending[key]["spec"]["uid"] == record["spec"]["uid"])
                if token != latest:
                    raise QueryError("RESTORE_CONFLICT", "请先恢复该对象较新的 NLA 调整",
                                     restored=False, recovery_started=False)
                baseline = _nla_edit.restore(record)
            elif record.get("kind") == "keyframe":
                baseline = _keyframe_edit.restore(record)
            elif record.get("kind") == "material":
                baseline = _material_edit.restore(record)
            elif record.get("kind") == "mesh":
                baseline = _mesh_edit.restore(record)
            elif record.get("kind") == "curve":
                baseline = _curve_edit.restore(record)
            elif record.get("kind") == "sculpt":
                baseline = _sculpt_edit.restore(record)
            elif record.get("kind") == "weight":
                baseline = _weight_edit.restore(record)
            elif record.get("kind") == "shape":
                baseline = _shape_edit.restore(record)
            elif record.get("kind") in ("pose", "constraint"):
                # 同一对象可能连续经过 A→B→C→B，单靠读数相等无法确认恢复顺序。
                latest = next(key for key in reversed(_pending) if _pending[key].get("kind") in ("pose", "constraint")
                              and _pending[key]["spec"]["uid"] == record["spec"]["uid"])
                if latest != token:
                    raise QueryError("RESTORE_CONFLICT", "请先恢复此骨架对象较新的姿势或约束变更",
                                     restored=False, recovery_started=False)
                editor = _pose_edit if record["kind"] == "pose" else _constraint_edit
                baseline = editor.restore(record)
            else:
                baseline = _undo(record)
            del _pending[token]
            result = {"restored": True, "baseline": baseline}
            if record.get("kind") == "uv_pack":
                result["object_uids"] = list(record["spec"]["object_uids"])
            else:
                result["uid"] = record["spec"]["uid"]
            if record.get("restore_interrupted"):
                result["restore_interrupted"] = True
            return result
    return execute


WRITES = {"model": model, "restore_model": restore_model}
