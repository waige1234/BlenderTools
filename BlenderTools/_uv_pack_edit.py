"""多对象 UV 事务。先准备并验证全部独立副本，再统一切换。恢复先核对整批。"""

from copy import deepcopy
from dataclasses import replace
from secrets import token_hex

from ._core import QueryError, check_time, checked, recovery_scope
from ._data_edit import _check_copy, _require, context_id, identity, owners
from ._geometry import MeshView
from ._mesh_data import snapshot
from ._mesh_edit import _TRANSACTION, _transform_uv
from ._plans import _object, digest, measure
from ._queries import _host
from ._repair import _blockers
from ._uv_overlap import uv_overlaps
from ._uv_pack_layout import layout, overlaps, read_checks
from ._uv_self_overlap import capture_triangles


def _locate(ids):
    bpy, scene, layer = _host()
    if bpy.context.mode != "OBJECT":
        raise QueryError("WRONG_MODE", "排布 UV 需要对象模式")
    objects = {uid: _object(scene, layer, uid, writable=True) for uid in checked(ids)}
    return bpy, scene, layer, objects


def _read(objects, name):
    geos = {}
    for uid, obj in checked(objects.items()):
        view = MeshView(obj, obj.data, "ORIGINAL")
        layer = view.layers.get(name)
        geos[uid] = view.snapshot(topology=False, layer=layer, pins=True) if layer is not None else None
        if layer is not None:
            geos[uid].uv_triangles = capture_triangles(view)
    return geos


def _evaluate(spec):
    # 原始岛号不能套到求值层。这里按实际对象和当前帧列出全部跨对象命中。
    bpy, _, layer, objects = _locate(spec["object_uids"])
    measurements = {uid: measure(bpy, layer, obj) for uid, obj in checked(objects.items())}
    report = uv_overlaps(object_uids=spec["object_uids"], source="EVALUATED", layer=spec["layer"],
                         epsilon=spec["epsilon"], limit=spec["limit"])()
    return measurements, report


def assess(spec):
    ids = spec["object_uids"]
    geometry, evaluated = _evaluate(spec)
    bpy, scene, layer, objects = _locate(ids)
    meshes, data, rows = {}, {}, []
    for uid, obj in checked(objects.items()):
        mesh = obj.data
        key = mesh.session_uid
        if key not in meshes:
            data[key] = snapshot(mesh)
            meshes[key] = dict(identity=identity(mesh), signature=data[key].signature(),
                               owners=owners(bpy, mesh), users=mesh.users)
        rows.append(dict(uid=uid, name=obj.name, data_uid=key, shared=len(meshes[key]["owners"]) > 1,
                         blockers=_blockers(bpy, obj, data[key], False)))
    context = {uid: context_id(bpy, scene, layer, obj) for uid, obj in checked(objects.items())}
    info, updates = layout(_read(objects, spec["layer"]), spec)
    for row in rows:
        row["changed_loops"] = len(updates.get(row["uid"], ()))
        info["blockers"].extend(r for r in row["blockers"] if r not in info["blockers"])
    status = "BLOCKED" if info["blockers"] else "READY" if updates else "NO_CHANGE"
    record = dict(kind="uv_pack", spec=spec, meshes=meshes, copies={}, context=context, geometry=geometry,
                  targets={r["uid"]: r["data_uid"] for r in rows}, before=info["overlap_before"],
                  evaluated_before=evaluated)
    for phase in ("before", "after"):
        metrics = dict(self_overlap=info["self_"+phase])
        if "image_size" in spec:
            metrics["pixel"] = info["pixel_"+phase]
        record["checks_"+phase] = metrics
    plan = dict(action="UV_PACK", args=spec, status=status, ready=status == "READY", guard=digest(record),
                object_uids=ids, objects=rows, layer=spec["layer"], source="ORIGINAL",
                margin=None if "image_size" in spec else spec["margin"],
                frame=scene.frame_current, subframe=scene.frame_subframe, evaluated_before=evaluated, **info)
    if "levels" in spec:
        # 重放时仍由层级和误差计算边距，避免把派生参数当作第二份用户输入。
        plan["args"] = {k: v for k, v in spec.items() if k != "margin_px"}
    return plan, record, data, updates


def _check(record):
    """检查所有对象、未选共享者、源与副本，不依赖上次调用留下的宿主引用。"""
    bpy, scene, layer, objects = _locate(record["targets"])
    copies, sources = {}, {}
    detached = {key: set() for key in record["meshes"]}
    for uid, state in checked(record["copies"].items()):
        mesh = _TRANSACTION._find(bpy, state["identity"])
        _check_copy(bpy, mesh, objects[uid] if state["linked"] else None)
        _require(snapshot(mesh).signature() == state["signature"], "排布副本或其他层已改变")
        if state["linked"]:
            detached[record["targets"][uid]].add(uid)
        copies[uid] = mesh
    for key, state in checked(record["meshes"].items()):
        source = _TRANSACTION._find(bpy, state["identity"])
        expected = sorted(set(state["owners"]) - detached[key])
        _require(owners(bpy, source) == expected and source.users == state["users"]-len(detached[key]))
        _require(snapshot(source).signature() == state["signature"], "原始数据已改变")
        sources[key] = source
    for uid, obj in checked(objects.items()):
        key = record["targets"][uid]
        _require(obj.data == (copies[uid] if uid in detached[key] else sources[key]))
        _require(context_id(bpy, scene, layer, obj) == record["context"][uid], "排布上下文发生变化")
    return bpy, layer, objects, sources, copies


def _observe(record):
    spec = record["spec"]
    geometry, evaluated = _evaluate(spec)
    _, _, objects, _, _ = _check(record)
    geos = _read(objects, spec["layer"])
    phase = "after" if any(row["linked"] for row in record["copies"].values()) else "before"
    _require(read_checks(geos, spec) == record["checks_"+phase], "岛内重叠或像素间距读数与预期不符")
    original = overlaps(geos, spec)
    return geometry, original, evaluated


def _interrupted_signature(source, actual, layer, mapping):
    """只接纳原值和本次计划的精确写入值。其他面角、层和属性必须与原件相同。"""
    domain, kind, original = source.layers[layer]
    column = actual.layers.get(layer)
    _require(column is not None and column[:2] == (domain, kind) == ("CORNER", "FLOAT2")
             and len(column[2]) == len(original))
    coords = list(original)
    for i, target in mapping.items():
        if column[2][i] == target:
            coords[i] = target
    expected = replace(source, layers={**source.layers, layer: (domain, kind, tuple(coords))})
    signature = expected.signature()
    _require(actual.signature() == signature, "未挂接副本包含排布之外的修改")
    return signature


def _prepare(record, data, updates):
    bpy, _, _, sources, _ = _check(record)
    for uid, mapping in checked(updates.items()):
        key = record["targets"][uid]
        source = sources[key]
        mesh = source.copy()
        _require(mesh != source and (not source.shape_keys or mesh.shape_keys != source.shape_keys))
        state = record["copies"][uid] = dict(identity=identity(mesh), linked=False,
                                             signature=record["meshes"][key]["signature"])
        _check_copy(bpy, mesh, None)
        # 在每件副本之间响应超时，避免中途留下只写了一半的面角。
        with recovery_scope():
            layer = record["spec"]["layer"]
            try:
                actual = _transform_uv(mesh, data[key], mapping, layer)
                state["signature"] = actual.signature()
            except Exception:
                state["signature"] = _interrupted_signature(data[key], snapshot(mesh), layer, mapping)
                raise


def _release_unlinked(record):
    """准备失败时独立核对每件，避免一个外改副本妨碍其他副本的安全回收。"""
    bpy, _, _ = _host()
    for uid, state in list(record["copies"].items()):
        try:
            mesh = _TRANSACTION._find(bpy, state["identity"])
            _check_copy(bpy, mesh, None)
            _require(snapshot(mesh).signature() == state["signature"])
        except QueryError:
            continue
        _TRANSACTION._dispose(bpy, state["identity"])
        del record["copies"][uid]


def _assign(obj, data):
    obj.data = data


def _switch(record, linked):
    _, layer, objects, sources, copies = _check(record)
    check_time()
    # 只在整批挂接完成后更新依赖图。若中途异常，按逐件实际引用补偿。
    for uid, state in record["copies"].items():
        if state["linked"] != linked:
            obj = objects[uid]
            source = sources[record["targets"][uid]]
            try:
                _assign(obj, copies[uid] if linked else source)
            finally:
                state["linked"] = obj.data == copies[uid]
            _require(state["linked"] == linked and (linked or obj.data == source))
    layer.update()
    _check(record)


def _undo(record):
    if any(row["linked"] for row in record["copies"].values()):
        _switch(record, False)
    geometry, original, evaluated = _observe(record)
    _require(geometry == record["geometry"] and original == record["before"]
             and evaluated == record["evaluated_before"], "排布恢复后的读数未回到基线")
    bpy, _, _, _, _ = _check(record)
    for uid in list(record["copies"]):
        _TRANSACTION._dispose(bpy, record["copies"][uid]["identity"])
        del record["copies"][uid]
    _check(record)
    return original


def _check_retained(record):
    _require(len(record["copies"]) == record["copy_count"]
             and all(row["linked"] for row in record["copies"].values()))
    _check(record)
    geometry, original, evaluated = _observe(record)
    _require(geometry == record["geometry"] and original == record["after"]
             and evaluated == record["evaluated_after"], "排布结果已改变")


def restore(record):
    started = False
    try:
        _check_retained(record)
        check_time()
        with recovery_scope():
            started = True
            try:
                return _undo(record)
            except Exception:
                if len(record["copies"]) == record["copy_count"]:
                    _switch(record, True)
                raise
    except Exception as exc:
        code = exc.code if isinstance(exc, QueryError) else "RESTORE_FAILED"
        if started:
            code = "RESTORE_FAILED"
        raise QueryError(code, "图集恢复未完成，请核对整批对象与原始数据",
                         restored=False, recovery_started=started) from exc


def _remember(record, pending):
    token = token_hex(16)
    pending[token] = deepcopy(record)
    return token


def _finish_preview(record, pending):
    with recovery_scope():
        try:
            restore(record)
        except QueryError as failure:
            details = dict(failure.details, retryable=False,
                           copy_uids=[s["identity"][0][0] for s in record["copies"].values()])
            try:
                _check_retained(record)
            except Exception:
                raise QueryError(failure.code, "无法确认预览副本状态，请核对现场", **details) from failure
            details.update(retryable=True, recovery=_remember(record, pending))
            raise QueryError(failure.code, "预览恢复中断，已核实整批副本仍挂接，请保留恢复凭据",
                             **details) from failure


def execute(request, supplied, keep, pending):
    plan, record, data, updates = assess(request.spec)
    if plan != supplied:
        raise QueryError("STALE_PLAN", "图集预检结果已改变，须重新生成计划")
    if not plan["ready"]:
        code = "NO_CHANGE" if plan["status"] == "NO_CHANGE" else "REPAIR_BLOCKED"
        raise QueryError(code, "图集没有可执行的排布", blockers=plan["blockers"])
    try:
        _prepare(record, data, updates)
        _switch(record, True)
        geometry, original, evaluated = _observe(record)
        if geometry != record["geometry"] or original != plan["overlap_after"]:
            raise QueryError("CHANGE_MISMATCH", "求值几何或原始图集与预期不符")
        record.update(after=original, evaluated_after=evaluated, copy_count=len(updates))
        result = dict(action="UV_PACK", object_uids=plan["object_uids"], restored=False, recovery=None,
                      before=record["before"], after=original, changed_loops=plan["changed_loops"],
                      changed_objects=len(updates), attributes_verified=True, geometry_changed=False,
                      evaluated_before=record["evaluated_before"], evaluated_after=evaluated,
                      copies=[dict(uid=uid, original_data_uid=record["targets"][uid],
                                   copy_data_uid=row["identity"][0][0])
                              for uid, row in record["copies"].items()])
        for key in ("image_size", "margin_px", "border_uv", "gap_uv", "pixel_before", "pixel_after",
                    "self_before", "self_after"):
            if key in plan:
                result[key] = plan[key]
        digest(result)
        check_time()
        if keep:
            result["recovery"] = _remember(record, pending)
            return result
    except Exception as error:
        code = error.code if isinstance(error, QueryError) else "CHANGE_FAILED"
        try:
            with recovery_scope():
                if not any(row["linked"] for row in record["copies"].values()):
                    _release_unlinked(record)
                _undo(record)
        except Exception as failure:
            raise QueryError("RESTORE_FAILED", "无法确认图集恢复，请核对对象和副本", restored=False,
                             cause=code, copy_uids=[s["identity"][0][0] for s in record["copies"].values()]
                             ) from failure
        raise QueryError(code, "未完成排布，已核对原始图集和共享关系", restored=True) from error
    _finish_preview(record, pending)
    result["restored"] = True
    return result
