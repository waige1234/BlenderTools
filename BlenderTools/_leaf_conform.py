"""按世界米制长度修正接收端的静止叶骨。只编辑本次创建的骨架数据副本。"""

from math import hypot, isclose, isfinite

from ._core import QueryError, checked, check_time, recovery_scope
from ._plans import _identity, digest
from ._queries import _uid
from ._rig import matrix


def _require(ok):
    if not ok:
        raise QueryError("RESTORE_CONFLICT", "叶骨校正现场、骨架数据或使用者已变化")


def _positive(value):
    if type(value) not in (int, float) or not 0 < value <= 1e38 or not isfinite(value):
        raise QueryError("INVALID_ARGUMENT", "需要有限正数的单位比例及骨长")
    return value


def _close(a, b):
    return isclose(a, b, rel_tol=3e-6, abs_tol=1e-8)


def leaf_plan(rig, scale, lengths):
    """按同名叶骨的原方向换算目标局部长度，避免对象位移或非均匀缩放干扰。"""
    _positive(scale)
    if type(lengths) is not dict or not lengths:
        raise QueryError("INVALID_ARGUMENT", "须提供叶骨名到米制静止长度的字典")
    if rig.data.is_editmode:
        raise QueryError("WRONG_MODE", "请先退出骨架编辑模式")
    bones = {b.name: b for b in checked(rig.data.bones)}
    parents = {b.parent.name for b in checked(bones.values()) if b.parent}
    if bones.keys()-parents != lengths.keys():
        raise QueryError("LEAF_MISMATCH", "源与接收端的叶骨名称集合不同")
    changes = []
    axes = matrix(rig.matrix_world)[:3]
    for name in checked(sorted(lengths)):
        target = _positive(lengths[name])
        bone = bones[name]
        delta = [t-h for t, h in zip(bone.tail_local, bone.head_local, strict=True)]
        world = [sum(row[i]*delta[i] for i in range(3)) for row in axes]
        before = _positive(hypot(*world)*scale)
        if not _close(before, target):
            local = _positive(hypot(*delta)*target/before)
            changes.append(dict(name=name, before_m=before, target_m=target, local_length=local))
    return dict(leaf_count=len(lengths), changes=changes)


def _rest(data):
    return {bone.name: (bone.parent.name if bone.parent else None, bone.use_connect, bone.use_deform,
                        matrix(bone.matrix_local), bone.length) for bone in checked(data.bones)}


def _unchanged(before, after, targets, *, partial=False):
    """模式往返有浮点舍入。仅接受原静止矩阵和明确授权的长度。"""
    _require(before.keys() == after.keys())
    for name, old in checked(before.items()):
        new = after[name]
        _require(old[:3] == new[:3])
        for a, b in zip(old[3], new[3], strict=True):
            _require(all(isclose(x, y, abs_tol=2e-6, rel_tol=2e-6) for x, y in zip(a, b, strict=True)))
        _require(_close(targets.get(name, old[4]), new[4]) or partial and _close(old[4], new[4]))


def _find(collection, identity):
    item = collection.get(identity[2])
    _require(item is not None and _identity(item) == identity)
    return item


def _owner(bpy, data, rig):
    wanted = {rig} if rig is not None else set()
    _require(not data.library and not data.override_library and data.is_editable and not data.is_editmode
             and not data.use_fake_user and not data.use_extra_user and data.users == len(wanted)
             and bpy.data.user_map(subset=[data])[data] == wanted)


def _selection(layer):
    return {_uid(obj) for obj in checked(layer.objects) if obj.select_get(view_layer=layer)}


def _edit(bpy, rig, targets):
    layer = bpy.context.view_layer
    active, selected = _uid(layer.objects.active), _selection(layer)
    uid, data_uid = _uid(rig), _uid(rig.data)
    switch = bpy.ops.object.mode_set
    try:
        for obj in checked(layer.objects):
            if _uid(obj) in selected and obj != rig:
                obj.select_set(False, view_layer=layer)
        rig.select_set(True, view_layer=layer)
        layer.objects.active = rig
        _require(_selection(layer) == {uid} and layer.objects.active == rig)
        if not switch.poll() or switch(mode="EDIT") != {"FINISHED"}:
            raise QueryError("CHANGE_FAILED", "无法进入副本的骨架编辑模式")
        obj = layer.objects.active
        _require(_uid(obj) == uid and _uid(obj.data) == data_uid and obj.data.is_editmode)
        for name, length in checked(targets.items()):
            obj.data.edit_bones[name].length = length
    finally:
        with recovery_scope():
            _require(bpy.context.view_layer == layer)
            if bpy.context.mode == "EDIT_ARMATURE":
                obj = layer.objects.active
                _require(_uid(obj) == uid and _uid(obj.data) == data_uid)
                if not switch.poll() or switch(mode="OBJECT") != {"FINISHED"}:
                    raise QueryError("RESTORE_FAILED", "无法退出副本编辑模式")
            objects = {_uid(obj): obj for obj in layer.objects}
            now = _selection(layer)
            _require(bpy.context.mode == "OBJECT" and _uid(layer.objects.active) in (active, uid)
                     and now <= selected | {uid} and selected <= objects.keys()
                     and (active is None or active in objects))
            for key in selected ^ now:
                objects[key].select_set(key in selected, view_layer=layer)
            layer.objects.active = objects.get(active)
            layer.update()
            _require(_uid(layer.objects.active) == active and _selection(layer) == selected)


class LeafCopy:
    """外层事务负责帧率与动作。跨模式切换只保留身份和值，恢复前重新查找两个数据块。"""

    def __init__(self, bpy, rig, scale, lengths):
        self.bpy = bpy
        self.rig, self.original = _identity(rig), _identity(rig.data)
        self.scale, self.lengths = scale, dict(lengths)
        plan = leaf_plan(rig, scale, lengths)
        self.targets = {p["name"]: p["local_length"] for p in plan["changes"]}
        self.before = _rest(rig.data)
        self.copy = self.after = None

    def _check(self, *, partial=False):
        bpy = self.bpy
        _require(bpy.app.background and not bpy.data.filepath and not bpy.data.is_saved
                 and bpy.context.mode == "OBJECT")
        rig = _find(bpy.context.view_layer.objects, self.rig)
        original = _find(bpy.data.armatures, self.original)
        _require(rig.is_editable and not rig.library and not rig.override_library
                 and _rest(original) == self.before)
        copy = _find(bpy.data.armatures, self.copy) if self.copy else None
        linked = copy is not None and rig.data == copy
        _require(linked or rig.data == original and (not self.copy or partial))
        _owner(bpy, original, None if linked else rig)
        if copy is not None:
            _owner(bpy, copy, rig if linked else None)
            current = _rest(copy)
            if self.after is None:
                _unchanged(self.before, current, self.targets, partial=partial)
            else:
                _require(digest(current) == self.after)
        return rig, original, copy

    def verify(self):
        self._check()

    def apply(self):
        _require(self.copy is None)
        rig, original, _ = self._check()
        if not self.targets:
            return
        check_time()
        copy = original.copy()
        self.copy = _identity(copy)
        try:
            _owner(self.bpy, copy, None)
            rig.data = copy
            self.bpy.context.view_layer.update()
            rig, _, _ = self._check(partial=True)
            _require(_uid(rig.data) == self.copy[0])
            _edit(self.bpy, rig, self.targets)
            rig, _, copy = self._check()
            if leaf_plan(rig, self.scale, self.lengths)["changes"]:
                raise QueryError("CHANGE_MISMATCH", "校正后的米制叶骨长度不符")
            self.after = digest(_rest(copy))
        except BaseException:
            with recovery_scope():
                self._undo(partial=True)
            raise

    def _undo(self, *, partial=False):
        rig, original, copy = self._check(partial=partial)
        if rig.data == copy:
            rig.data = original
            self.bpy.context.view_layer.update()
        rig, _, copy = self._check(partial=True)
        _require(rig.data == original)
        self.bpy.data.armatures.remove(copy, do_unlink=False)
        _require(not any(_uid(data) == self.copy[0] for data in self.bpy.data.armatures))
        self.copy = self.after = None
        self._check()

    def restore(self):
        if self.copy:
            with recovery_scope():
                self._undo()
