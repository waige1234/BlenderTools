"""独立数据块的挂接与补偿。恢复记录只保存可序列化值，查询时重新定位宿主对象。"""

from copy import deepcopy
from dataclasses import dataclass
import os
from secrets import token_hex
from typing import Callable

from ._core import QueryError, check_time, checked, recovery_scope
from ._plans import _bindings, _identity, active, digest, stack
from ._queries import _uid


def context_id(bpy, scene, layer, obj):
    """更换数据块前后必须保持的上下文，不含数据块身份。"""
    return digest((os.getpid(), bpy.data.filepath, _identity(scene), layer.as_pointer(), layer.name,
                   scene.frame_current, scene.frame_subframe, _identity(obj), stack(obj), active(obj),
                   _bindings(obj), [list(r) for r in obj.matrix_world],
                   [(slot.link, _uid(slot.material)) for slot in obj.material_slots],
                   obj.active_material_index, obj.active_shape_key_index, obj.show_only_shape_key,
                   obj.vertex_groups.active_index, [(g.name, g.lock_weight) for g in obj.vertex_groups],
                   sorted((child.session_uid, child.parent_type, tuple(child.parent_vertices))
                          for child in checked(bpy.data.objects)
                          if child.parent == obj and child.parent_type in {"VERTEX", "VERTEX_3"})))


def owners(bpy, data):
    return sorted(o.session_uid for o in checked(bpy.data.objects) if o.data == data)


def identity(data):
    keys = data.shape_keys
    return (_identity(data), data.use_fake_user, data.use_extra_user,
            (_identity(keys), keys.users, keys.use_fake_user, keys.use_extra_user,
             _uid(keys.user)) if keys else None)


def _require(ok, message="数据块或使用者发生变化，停止恢复"):
    if not ok:
        raise QueryError("RESTORE_CONFLICT", message)


def _check_copy(bpy, data, owner):
    """ID 用户计数和实际引用分开核对。不要假定复制的 Key.users 等于 1。"""
    keys = data.shape_keys
    refs = bpy.data.user_map(subset=[data, keys] if keys else [data])
    wanted = {owner} if owner is not None else set()
    _require(data.users == len(wanted) and refs[data] == wanted and not data.use_fake_user
             and not data.use_extra_user and data.library is None)
    if keys:
        _require(keys.user == data and refs[keys] == {data} and not keys.use_fake_user)


@dataclass(frozen=True)
class DataEdit:
    collection: str
    resolve: Callable
    measure: Callable
    signature: Callable

    def _find(self, bpy, expected):
        blocks = getattr(bpy.data, self.collection)
        data = next((m for m in checked(blocks) if m.session_uid == expected[0][0]), None)
        _require(data is not None and identity(data) == expected and not data.is_editmode)
        return data

    def _check(self, record, linked):
        """重新定位对象及两个数据块，不通过旧句柄恢复。"""
        bpy, scene, layer, obj, _ = self.resolve(record["spec"])
        expected = record.get("post_context", record["context"]) if linked else record["context"]
        _require(context_id(bpy, scene, layer, obj) == expected)
        source = self._find(bpy, record["source"])
        wanted = [uid for uid in record["owners"] if not (linked and uid == obj.session_uid)]
        _require(owners(bpy, source) == wanted and source.users == record["users"] - int(linked))
        _require(self.signature(source) == record["source_id"])
        copy = None
        if "copy" in record:
            copy = self._find(bpy, record["copy"])
            _require(copy != source)
            _check_copy(bpy, copy, obj if linked else None)
            _require(self.signature(copy) == record["copy_id"])
        _require(obj.data == (copy if linked else source))
        return bpy, layer, obj, source, copy

    def _dispose(self, bpy, expected):
        copy = self._find(bpy, expected)
        _check_copy(bpy, copy, None)
        key_uid = copy.shape_keys.session_uid if copy.shape_keys else None
        getattr(bpy.data, self.collection).remove(copy, do_unlink=False, do_id_user=True, do_ui_user=True)
        if (any(m.session_uid == expected[0][0] for m in getattr(bpy.data, self.collection))
                or (key_uid is not None and any(k.session_uid == key_uid for k in bpy.data.shape_keys))):
            raise QueryError("RESTORE_FAILED", "副本或其形态键未释放")

    def _detach(self, record, obj, source):
        obj.data = source

    def _restore(self, record):
        linked = not record.get("source_reattached", False)
        bpy, layer, obj, _, _ = self._check(record, linked)
        if linked and "after" in record:
            _require(self.measure(bpy, layer, obj) == record["after"])
        # 依赖图求值可能运行回调，逆操作前重新验证完整现场。
        bpy, layer, obj, source, _ = self._check(record, linked)
        check_time()
        with recovery_scope():
            if linked:
                self._detach(record, obj, source)
                _require(obj.data == source)
                record["source_reattached"] = True
            layer.update()
            bpy, layer, obj, _, _ = self._check(record, False)
            restored = self.measure(bpy, layer, obj)
            _require(restored == record["before"], "原始数据块的求值读数与基线不符")
            self._check(record, False)
            self._dispose(bpy, record["copy"])
            record["copy_removed"] = True
            return restored

    def restore(self, record):
        try:
            return self._restore(record)
        except QueryError as exc:
            raise QueryError(exc.code, str(exc), restored=False, copy_uid=record["copy"][0][0],
                             source_reattached=record.get("source_reattached", False),
                             copy_removed=record.get("copy_removed", False)) from exc
        except Exception as exc:
            raise QueryError("RESTORE_FAILED", "无法确认数据块恢复，须检查目标引用及副本", restored=False,
                             copy_uid=record["copy"][0][0], cause=type(exc).__name__,
                             source_reattached=record.get("source_reattached", False),
                             copy_removed=record.get("copy_removed", False)) from exc

    def execute(self, plan, record, keep, pending, prepare, attach, *, preserve_geometry=False):
        """prepare 在独立副本上写入并核实，返回副本指纹与专用结果。"""
        spec = record["spec"]
        bpy, _, _, source, _ = self._check(record, False)
        check_time()
        try:
            copy = source.copy()
            if copy == source:
                raise QueryError("CHANGE_MISMATCH", "未获得独立数据块")
            record["copy"] = identity(copy)
            # 准备期间若发生错误，只允许清理内容仍与原件相同的副本。
            # 写入并验证完成后，prepare 才会给出新的可信指纹。
            record["copy_id"] = record["source_id"]
            if source.shape_keys and copy.shape_keys == source.shape_keys:
                raise QueryError("CHANGE_MISMATCH", "形态键未独立，保留现场")
            _check_copy(bpy, copy, None)
            record["copy_id"], details = prepare(copy)
            bpy, layer, obj, _, copy = self._check(record, False)
            check_time()
            attach(obj, copy)
            layer.update()
            bpy, layer, obj, _, _ = self._check(record, True)
            after = self.measure(bpy, layer, obj)
            self._check(record, True)
            if after.get("available") is False:
                raise QueryError("EVALUATION_UNAVAILABLE", "未取得变更后的求值网格")
            record["after"] = after
            if preserve_geometry and after != record["before"]:
                raise QueryError("CHANGE_MISMATCH", "切换副本后求值几何意外改变")
            result = {"action": spec["action"], "uid": spec["uid"], "restored": False,
                      "recovery": None, "before": record["before"], "after": after,
                      "geometry_changed": after != record["before"], "attributes_verified": True,
                      "original_data_uid": plan["data_uid"], "copy_data_uid": record["copy"][0][0],
                      **details}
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
                        bpy, _, _, obj, _ = self.resolve(spec)
                        if obj.data.session_uid == record["copy"][0][0]:
                            self.restore(record)
                        else:
                            # 回调可能已把目标改回原件，须防止删除外部接手或修改过的副本。
                            _require(identity(obj.data) == record["source"])
                            self._check(record, False)
                            self._dispose(bpy, record["copy"])
                            self._check({k: v for k, v in record.items() if k != "copy"}, False)
            except Exception as failure:
                failure_code = failure.code if isinstance(failure, QueryError) else "RESTORE_FAILED"
                raise QueryError(failure_code, "数据块写入未完成且无法确认恢复，请核对现场",
                                 restored=False, cause=code, copy_uid=record["copy"][0][0]) from failure
            raise QueryError(code, "数据块变更未完成，原始引用已保留或恢复",
                             restored=True, cause=type(error).__name__) from error

        with recovery_scope():
            self.restore(record)
        result["restored"] = True
        return result
