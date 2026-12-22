"""接收端按源片段绝对秒数校时。只替换活动绑定，静音轨道和其他槽保留原内容。"""

from math import isfinite

from ._core import QueryError, checked, recovery_scope
from ._fcurves import _curves
from ._keyframe_data import patch_curve, points, snapshot
from ._keyframe_edit import _attach, _dispose
from ._keyframe_state import action_id, isolated
from ._keyframe_values import _single
from ._plans import _identity, digest


def _require(test, message="动作、通道或槽绑定与记录不符"):
    if not test:
        raise QueryError("RESTORE_CONFLICT", message)


def _grid(rig, meta, rate):
    start, end, n = meta["start"], meta["end"], meta["subdivisions"]
    source = meta["fps"]/meta["fps_base"]
    # 仅接受已校准文件秒数的片段。导入前指定的帧率可能被导入器重设。
    if len(rig.users_scene) != 1:
        raise QueryError("SHARED_SCENE", "接收端骨架须仅属于一个场景")
    render = rig.users_scene[0].render
    fmt = meta["format"]
    if fmt == "FBX":
        received = render.fps
    elif fmt in ("GLTF", "GLB"):
        received = render.fps*render.fps_base
    elif fmt == "USD":
        received = source*n
    else:
        raise QueryError("INVALID_ARGUMENT", "未知片段格式")
    if (not all(isfinite(v) and v > 0 for v in (source, received, rate))
            or start < 0 or end <= start or n not in (1, 2, 4, 8)):
        raise QueryError("INVALID_ARGUMENT", "片段帧率、范围或采样倍率不符")
    seconds = [t/source for t in (start, end)]
    count = (end-start)*n+1
    for clock in (received, rate):
        last = seconds[1]*clock
        if last > 1048574 or clock/(source*n) <= max(1e-4, last*2e-6):
            raise QueryError("FRAME_PRECISION", "帧号或采样间隔无法安全区分")
    return dict(source_range=[start, end], seconds=seconds, count=count, received_rate=received,
                target_rate=rate, received_step=received/(source*n), target_step=rate/(source*n),
                received_range=[t*received for t in seconds], target_range=[t*rate for t in seconds])


def _retime(rows, grid):
    # 以绝对秒映射，逐键核准索引而不根据首尾拟合。常量通道允许只写一部分键。
    if not rows or len(rows) != grid["count"] and (
            any(r["value"] != rows[0]["value"] for r in rows) or
            any(r["interpolation"] not in ("CONSTANT", "LINEAR") for r in rows[:-1])):
        raise QueryError("CLIP_GRID", "动态通道缺少采样键或通道为空")
    origin, step = grid["received_range"][0], grid["received_step"]
    ratio = grid["target_step"]/step
    previous = -1
    for row in checked(rows):
        old = row["frame"]
        index = round((old-origin)/step)
        if (index <= previous or index >= grid["count"] or
                abs(old-(origin+index*step)) > max(2e-5, abs(old)*5e-7)):
            raise QueryError("CLIP_GRID", "导入键不在指定片段的时间网格内", frame=old, sample=index)
        previous = index
        new = grid["target_range"][0]+index*grid["target_step"]
        row["frame"] = _single(new)
        for handle in ("handle_left", "handle_right"):
            row[handle][0] = _single(new+(row[handle][0]-old)*ratio)
    return rows


def _binding(owner):
    ad = owner.animation_data
    if (not ad or not ad.action or not ad.action_slot or ad.drivers or ad.use_tweak_mode
            or ad.action_tweak_storage or ad.action_influence != 1 or ad.action_blend_type != "REPLACE"
            or any(not t.mute or t.is_solo for t in checked(ad.nla_tracks))):
        raise QueryError("CLIP_BINDING", "需要完整的活动绑定，拒绝驱动、混合或未静音的 NLA")
    if (ad.action_slot.target_id_type != owner.id_type or ad.action_slot.handle != ad.action_slot_handle
            or any(x.library or x.override_library or not x.is_editable or x.is_evaluated
                   for x in (owner, ad.action))):
        raise QueryError("CLIP_BINDING", "需要本地可编辑的动作及匹配的槽")
    return ad


def _owners(rig, mesh, meta):
    yield rig
    keys = mesh.data.shape_keys
    if meta["shape_animated"]:
        if keys is None:
            raise QueryError("CLIP_BINDING", "缺少片段的形态键")
        yield keys
    elif keys and keys.animation_data and (keys.animation_data.action or keys.animation_data.nla_tracks
                                          or keys.animation_data.drivers):
        raise QueryError("CLIP_BINDING", "未预期的形态动画")


def _analyze(rig, mesh, meta, rate):
    grid = _grid(rig, meta, rate)
    groups, bindings, owners = {}, [], []
    for owner in _owners(rig, mesh, meta):
        ad = _binding(owner)
        src, handle = ad.action, ad.action_slot_handle
        uid = src.session_uid
        if uid not in groups:
            signature, blockers = snapshot(src)
            if blockers or src.use_extra_user or src.use_frame_range or src.use_cyclic:
                raise QueryError("CLIP_ACTION", "动作包含不支持的设置", blockers=blockers)
            groups[uid] = dict(original=action_id(src), signature=signature, changes={})
        curves = keys = full = 0
        spans = []
        for _, curve in _curves(src, handle, None, None):
            if (not curve.is_valid or curve.lock or curve.mute or
                    curve.group and (curve.group.lock or curve.group.mute)):
                raise QueryError("CLIP_CURVE", "活动通道锁定、静音或不可用")
            rows = points(curve)
            if rows:
                spans.extend((rows[0]["frame"], rows[-1]["frame"]))
            groups[uid]["changes"][handle, curve.data_path, curve.array_index] = _retime(rows, grid)
            curves += 1
            keys += len(rows)
            full += len(rows) == grid["count"]
        if not full:
            raise QueryError("CLIP_GRID", "活动槽未覆盖片段完整采样范围")
        bindings.append((_identity(owner), uid, handle, ad.last_slot_identifier))
        owners.append(dict(owner_uid=owner.session_uid, action_uid=uid, slot_handle=handle,
                           curves=curves, keys=keys, full_curves=full, received_range=[min(spans), max(spans)]))
    return dict(grid, owners=owners, curves=sum(o["curves"] for o in owners), actions=len(groups),
                keys=sum(o["keys"] for o in owners)), bindings, groups


def action_plan(rig, mesh, meta, rate):
    """读取活动绑定并核验文件时间网格，不创建副本或改变时钟。"""
    return _analyze(rig, mesh, meta, rate)[0]


def _users(bpy, action):
    return action.users, sorted(_identity(o) for o in bpy.data.user_map(subset=[action])[action])


def _find(collection, identity):
    item = collection.get(identity[2])
    _require(item is not None and _identity(item) == identity)
    return item


def _prepare(bpy, src, group):
    changes = group["changes"]
    copy = src.copy()
    _require(copy.session_uid != src.session_uid)
    group["copy_id"] = action_id(copy)
    if (copy.use_fake_user and src.use_fake_user and copy.users == 1 and not copy.use_extra_user
            and not bpy.data.user_map(subset=[copy])[copy]):
        copy.use_fake_user = False
        group["copy_id"] = action_id(copy)
    isolated(bpy, copy)
    _require(snapshot(copy) == (group["signature"], []))
    written = {}
    for identity, curve in _curves(copy, None, None, None):
        key = identity["slot_handle"], curve.data_path, curve.array_index
        if key in changes:
            written[key] = digest(patch_curve(curve, changes[key]))
    _require(written.keys() == changes.keys())
    _require(snapshot(src, exclude=changes) == snapshot(copy, exclude=changes), "非目标槽发生变化")
    for identity, curve in _curves(copy, None, None, None):
        key = identity["slot_handle"], curve.data_path, curve.array_index
        if key in written:
            _require(digest(points(curve)) == written[key])
    group["copy_signature"], blockers = snapshot(copy)
    _require(not blockers)
    return copy


class ActionCopies:
    """覆盖骨架与形态键两个活动槽，按动作 UID 只复制一次。"""

    def __init__(self, bpy, rig, mesh, meta, rate):
        self.bpy = bpy
        self.mesh = _identity(mesh)
        self.plan, self.bindings, self.groups = _analyze(rig, mesh, meta, rate)
        self.applied = False
        for group in self.groups.values():
            group["users"] = _users(bpy, _find(bpy.data.actions, group["original"][0]))

    def _current(self):
        # 跨骨架编辑模式或 keep 回执仅保存身份和值。原动作可能已无用户，须从主数据库重查。
        objects, actions = self.bpy.context.view_layer.objects, self.bpy.data.actions
        rig = _find(objects, self.bindings[0][0])
        mesh = _find(objects, self.mesh)
        bindings, pairs = [], {}
        for index, (identity, uid, handle, history) in enumerate(self.bindings):
            owner = mesh.data.shape_keys if index else rig
            _require(owner is not None and _identity(owner) == identity)
            bindings.append((owner, uid, handle, history))
        for uid, group in self.groups.items():
            src = _find(actions, group["original"][0])
            copy = _find(actions, group["copy_id"][0]) if "copy_id" in group else None
            pairs[uid] = src, copy
        return bindings, pairs

    def _check(self, active, *, partial=False):
        try:
            bindings, pairs = self._current()
        except ReferenceError:
            raise QueryError("RESTORE_CONFLICT", "动作或绑定对象已失效") from None
        for owner, uid, handle, history in bindings:
            src, copy = pairs[uid]
            ad = owner.animation_data
            # 赋动作后到指定槽之间也可能中断。仅允许本次副本处于半绑定状态。
            if partial and ad and copy is not None and ad.action == copy:
                continue
            _require(ad and ad.action == (copy if active and not partial else src))
            _require(_binding(owner).action_slot_handle == handle and ad.last_slot_identifier == history)
        for uid, (src, copy) in pairs.items():
            group = self.groups[uid]
            _require(action_id(src) == group["original"] and snapshot(src) == (group["signature"], []))
            if copy is not None:
                _require(action_id(copy) == group["copy_id"])
                if "copy_signature" in group:
                    _require(snapshot(copy) == (group["copy_signature"], []))
                owners = sorted(_identity(o) for o, key, _, _ in bindings
                                if key == uid and o.animation_data.action == copy)
                _require(_users(self.bpy, copy) == (len(owners), owners))
            if not partial:
                _require(_users(self.bpy, src) == group["remaining" if active else "users"])
        return bindings, pairs

    def apply(self):
        _require(not self.applied)
        bindings, pairs = self._check(False)
        try:
            copies = {uid: _prepare(self.bpy, pairs[uid][0], group) for uid, group in self.groups.items()}
            for owner, uid, handle, _ in bindings:
                _attach(owner, copies[uid], handle)
                owner.update_tag()
            for uid, copy in copies.items():
                self.groups[uid]["remaining"] = _users(self.bpy, pairs[uid][0])
                copy.update_tag()
            self._check(True)
            self.applied = True
        except BaseException:
            with recovery_scope():
                self._reverse(partial=True)
            raise

    def verify(self):
        _require(self.applied)
        self._check(True)

    def _reverse(self, *, partial=False):
        bindings, pairs = self._check(True, partial=partial)
        for owner, uid, handle, history in reversed(bindings):
            src, copy = pairs[uid]
            ad = owner.animation_data
            if copy is not None and ad.action == copy:
                _attach(owner, src, handle)
                if ad.last_slot_identifier != history:
                    ad.last_slot_identifier = history
                owner.update_tag()
        _, pairs = self._check(False)
        for uid, (_, copy) in pairs.items():
            if copy is not None:
                group = self.groups[uid]
                _dispose(self.bpy, copy, group["copy_id"])
                del group["copy_id"]
                group.pop("copy_signature", None)
        self.applied = False

    def restore(self):
        if self.applied:
            with recovery_scope():
                self._reverse()
