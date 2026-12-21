"""在独立 Mesh 上编辑，逐域核准后切换对象引用。恢复时只移除本次已脱离的副本。"""

from copy import deepcopy
from dataclasses import replace
from secrets import token_hex

from ._core import QueryError, check_time, checked, recovery_scope
from ._mesh_data import snapshot
from ._plans import digest, measure, resolve
from ._repair import context_id, identity, owners
from ._weld import analyze


def _require(ok, message="网格或使用者发生变化，停止恢复"):
    if not ok:
        raise QueryError("RESTORE_CONFLICT", message)


def _find(bpy, expected):
    data = next((m for m in checked(bpy.data.meshes) if m.session_uid == expected[0][0]), None)
    _require(data is not None and identity(data) == expected and not data.is_editmode)
    return data


def _check_copy(bpy, mesh, owner):
    """ID 用户计数和实际引用分开核对。不要假定复制的 Key.users 等于 1。"""
    keys = mesh.shape_keys
    refs = bpy.data.user_map(subset=[mesh, keys] if keys else [mesh])
    wanted = {owner} if owner is not None else set()
    _require(mesh.users == len(wanted) and refs[mesh] == wanted and not mesh.use_fake_user
             and not mesh.use_extra_user and mesh.library is None)
    if keys:
        _require(keys.user == mesh and refs[keys] == {mesh} and not keys.use_fake_user)


def _check(record, linked):
    """重新定位对象及两个网格，不通过旧句柄恢复。"""
    bpy, scene, layer, obj, _ = resolve(record["spec"])
    _require(context_id(bpy, scene, layer, obj) == record["context"])
    source = _find(bpy, record["source"])
    wanted = [uid for uid in record["owners"] if not (linked and uid == obj.session_uid)]
    _require(owners(bpy, source) == wanted and source.users == record["users"] - int(linked))
    _require(snapshot(source).signature() == record["source_id"])
    copy = None
    if "copy" in record:
        copy = _find(bpy, record["copy"])
        _require(copy != source)
        _check_copy(bpy, copy, obj if linked else None)
        _require(snapshot(copy).signature() == record["copy_id"])
    _require(obj.data == (copy if linked else source))
    return bpy, layer, obj, source, copy


def _weld(mesh, mapping, meta):
    """只写新副本。记录保留点的原始序号，不依赖焊接后的 BMesh.index。"""
    import bmesh

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh, use_shape_key=False)
        verts = list(checked(bm.verts))
        old = {v: i for i, v in enumerate(checked(verts)) if i not in mapping}
        pairs = {verts[i]: verts[j] for i, j in checked(mapping.items())}
        bmesh.ops.weld_verts(bm, targetmap=pairs, use_centroid=False)
        order = [old[v] for v in checked(bm.verts)]
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    # BMesh 可重排属性，按名称恢复活动项，不能沿用旧的数组下标。
    if meta["active"] is not None:
        index = mesh.attributes.find(meta["active"])
        if index >= 0:
            mesh.attributes.active_index = index
    return order


def _dispose(bpy, expected):
    copy = _find(bpy, expected)
    _check_copy(bpy, copy, None)
    key_uid = copy.shape_keys.session_uid if copy.shape_keys else None
    bpy.data.meshes.remove(copy, do_unlink=False, do_id_user=True, do_ui_user=True)
    if (any(m.session_uid == expected[0][0] for m in bpy.data.meshes)
            or (key_uid is not None and any(k.session_uid == key_uid for k in bpy.data.shape_keys))):
        raise QueryError("RESTORE_FAILED", "副本或其形态键未释放")


def _attach(obj, mesh):
    obj.data = mesh


def _restore(record):
    linked = not record.get("source_reattached", False)
    bpy, layer, obj, _, _ = _check(record, linked)
    if linked and "after" in record:
        _require(measure(bpy, layer, obj) == record["after"])
    # 依赖图求值可能运行回调，逆操作前重新验证完整现场。
    bpy, layer, obj, source, _ = _check(record, linked)
    check_time()
    with recovery_scope():
        if linked:
            obj.data = source
            _require(obj.data == source)
            record["source_reattached"] = True
        layer.update()
        bpy, layer, obj, _, _ = _check(record, False)
        restored = measure(bpy, layer, obj)
        _require(restored == record["before"], "原始网格的求值读数与基线不符")
        _check(record, False)
        _dispose(bpy, record["copy"])
        record["copy_removed"] = True
        return restored


def restore(record):
    try:
        return _restore(record)
    except QueryError as exc:
        raise QueryError(exc.code, str(exc), restored=False, copy_uid=record["copy"][0][0],
                         source_reattached=record.get("source_reattached", False),
                         copy_removed=record.get("copy_removed", False)) from exc
    except Exception as exc:
        raise QueryError("RESTORE_FAILED", "无法确认网格恢复，须检查目标引用及副本", restored=False,
                         copy_uid=record["copy"][0][0], cause=type(exc).__name__,
                         source_reattached=record.get("source_reattached", False),
                         copy_removed=record.get("copy_removed", False)) from exc


def _transform_uv(mesh, data, updates, layer):
    """副本只写变动面角。核准面角域顺序及整份原始快照中其余数据。"""
    column = data.layers.get(layer)
    if not column or column[:2] != ("CORNER", "FLOAT2"):
        raise QueryError("ATTRIBUTE_MISMATCH", "指定 UV 层的类型或域不符")
    before = snapshot(mesh)
    if before.signature() != data.signature():
        raise QueryError("ATTRIBUTE_MISMATCH", "写入前副本与原始网格不一致")
    coords = list(column[2])
    target = mesh.uv_layers[layer].uv
    for i, point in checked(updates.items()):
        target[i].vector = point
        coords[i] = point
    mesh.update()
    layers = {**data.layers, layer: ("CORNER", "FLOAT2", tuple(coords))}
    actual = snapshot(mesh)
    if actual.signature() != replace(data, layers=layers).signature():
        raise QueryError("ATTRIBUTE_MISMATCH", "UV 写回值或其他受保护属性与预期不符")
    return actual


def _prepare_copy(copy, data, mapping, spec):
    if spec["action"] == "UV_TRANSFORM":
        return _transform_uv(copy, data, mapping, spec["layer"])
    if mapping:
        order = _weld(copy, mapping, data.meta)
        actual = snapshot(copy)
        data.verify(actual, mapping, order)
        remaining, issues = analyze(actual.points, actual.edges, actual.faces, spec["epsilon"])
        if remaining or issues:
            raise QueryError("CHANGE_MISMATCH", "修复后仍有候选或冲突，未切换目标")
    else:
        actual = snapshot(copy)
        if actual.signature() != data.signature():
            raise QueryError("ATTRIBUTE_MISMATCH", "独立副本与原始网格不一致")
    return actual


def execute(request, supplied, keep, pending):
    plan, record, data, mapping = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "网格预检已变化，须重新获取计划")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "REPAIR_BLOCKED",
                         "没有可执行的网格变更，请核对预检结果", status=plan["status"])
    spec = record["spec"]
    bpy, _, _, source, _ = _check(record, False)
    check_time()
    try:
        copy = source.copy()
        if copy == source:
            raise QueryError("CHANGE_MISMATCH", "未获得独立网格")
        record["copy"] = identity(copy)
        if source.shape_keys and copy.shape_keys == source.shape_keys:
            raise QueryError("CHANGE_MISMATCH", "形态键未独立，保留现场")
        _check_copy(bpy, copy, None)
        actual = _prepare_copy(copy, data, mapping, spec)
        record["copy_id"] = actual.signature()
        bpy, layer, obj, _, copy = _check(record, False)
        check_time()
        _attach(obj, copy)
        layer.update()
        bpy, layer, obj, _, _ = _check(record, True)
        after = measure(bpy, layer, obj)
        _check(record, True)
        record["after"] = after
        if spec["action"] != "WELD" and after != record["before"]:
            raise QueryError("CHANGE_MISMATCH", "复制或变换 UV 后求值几何发生变化")
        result = {"action": spec["action"], "uid": spec["uid"], "restored": False,
                  "recovery": None, "before": record["before"], "after": after,
                  "geometry_changed": after != record["before"],
                  "removed_vertices": len(mapping) if spec["action"] == "WELD" else 0,
                  "original": plan["original"], "edited": actual.counts(), "attributes_verified": True,
                  "original_data_uid": plan["data_uid"], "copy_data_uid": record["copy"][0][0]}
        if spec["action"] == "UV_TRANSFORM":
            # 上面已逐角核准单精度实值。所有其他域、非目标层和原始网格须保持一致。
            result.update(layer=spec["layer"], changed_loops=len(mapping),
                          uv_before=plan["uv_before"], uv_after=plan["uv_after"])
        digest(result)
        check_time()
        if keep:
            token = token_hex(16)
            # 返回字典供调用者自行处理，恢复证据不能与它共享可变对象。
            pending[token] = deepcopy(record)
            result["recovery"] = token
            return result
    except Exception as error:
        code = error.code if isinstance(error, QueryError) else "CHANGE_FAILED"
        try:
            with recovery_scope():
                if "copy" in record:
                    bpy, _, _, obj, _ = resolve(spec)
                    if obj.data.session_uid == record["copy"][0][0]:
                        restore(record)
                    else:
                        # 回调可能已把目标改回原件，须防止删除外部接手或修改过的副本。
                        _require(identity(obj.data) == record["source"])
                        if "copy_id" in record:
                            _check(record, False)
                        _dispose(bpy, record["copy"])
                        _check({k: v for k, v in record.items() if k != "copy"}, False)
        except Exception as failure:
            failure_code = failure.code if isinstance(failure, QueryError) else "RESTORE_FAILED"
            raise QueryError(failure_code, "网格写入未完成且无法确认恢复，请核对现场",
                             restored=False, cause=code, copy_uid=record["copy"][0][0]) from failure
        raise QueryError(code, "网格变更未完成，原始引用已保留或恢复",
                         restored=True, cause=type(error).__name__) from error

    with recovery_scope():
        restore(record)
    result["restored"] = True
    return result
