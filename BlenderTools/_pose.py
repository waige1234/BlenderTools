"""姿势通道与依赖图的最终变换。只在单次查询内持有 RNA 及 mathutils 值。"""

from math import dist

from ._core import QueryError, checked
from ._queries import _invalid, _page
from ._rig import evaluated_armature, matrix, pose_bone, resolve_armature, rig_info, rig_options, vector


POSE_SPACES = ("POSE", "WORLD", "LOCAL", "LOCAL_WITH_PARENT", "PARENT")
POSE_DEFAULT_FIELDS = ("index", "name", "parent", "rotation_mode", "constraint_total", "head", "tail")
POSE_FIELDS = POSE_DEFAULT_FIELDS + (
    "length", "matrix", "matrix_basis", "evaluated_basis", "matrix_channel", "rest_matrix",
    "location", "rotation", "scale", "locks", "selected", "hidden",
    "driver_total", "drivers", "drivers_truncated",
)
_ROTATION = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}


def _transform(owner, channel, space):
    if space == "POSE":
        return channel.matrix
    if space == "WORLD":
        return owner.matrix_world @ channel.matrix
    if space == "PARENT":
        if channel.parent is None:
            return channel.matrix
        try:
            inverse = channel.parent.matrix.inverted()
        except ValueError as exc:
            raise QueryError("SINGULAR_TRANSFORM", "父骨矩阵不可逆", bone=channel.name) from exc
        return inverse @ channel.matrix
    return owner.convert_space(pose_bone=channel, matrix=channel.matrix,
                               from_space="POSE", to_space=space)


def _drivers(obj, channels, limit):
    # 使用宿主生成的 RNA 路径，处理骨名中的引号和反斜杠。只列直接作用于此骨的驱动。
    paths = {p.path_from_id(): p.name for p in channels}
    totals = {name: 0 for name in paths.values()}
    rows = {name: [] for name in paths.values()}
    if paths and obj.animation_data:
        for curve in checked(obj.animation_data.drivers):
            prefix, _, prop = curve.data_path.rpartition(".")
            if prefix not in paths:
                continue
            name = paths[prefix]
            totals[name] += 1
            if len(rows[name]) < limit:
                rows[name].append(dict(property=prop, index=curve.array_index,
                                       mute=curve.mute, is_valid=curve.is_valid))
    return totals, rows


def _row(i, p, final, owner, keys, space, drivers, limit):
    row = {}
    for key in keys:
        if key == "index":
            row[key] = i
        elif key in ("name", "rotation_mode"):
            row[key] = getattr(p, key)
        elif key == "parent":
            row[key] = p.parent.name if p.parent else None
        elif key == "constraint_total":
            row[key] = len(p.constraints)
        elif key == "selected":
            row[key] = p.select
        elif key == "hidden":
            row[key] = p.hide
        elif key in ("location", "scale"):
            row[key] = vector(getattr(p, key))
        elif key == "rotation":
            row[key] = vector(getattr(p, _ROTATION.get(p.rotation_mode, "rotation_euler")))
        elif key == "locks":
            row[key] = dict(location=vector(p.lock_location), rotation=vector(p.lock_rotation),
                            scale=vector(p.lock_scale), rotation_w=p.lock_rotation_w,
                            rotations_4d=p.lock_rotations_4d, ik=[p.lock_ik_x, p.lock_ik_y, p.lock_ik_z])
        elif key == "matrix_basis":
            row[key] = matrix(p.matrix_basis)
        elif key == "rest_matrix":
            row[key] = matrix(p.bone.matrix_local)
        elif key == "evaluated_basis":
            row[key] = matrix(final.matrix_basis)
        elif key == "matrix_channel":
            row[key] = matrix(final.matrix_channel)
        elif key == "driver_total":
            row[key] = drivers[0][p.name]
        elif key == "drivers":
            row[key] = drivers[1][p.name]
        elif key == "drivers_truncated":
            row[key] = drivers[0][p.name] > limit
    if any(k in keys for k in ("matrix", "head", "tail", "length")):
        transform = _transform(owner, final, space)
        if "matrix" in keys:
            row["matrix"] = matrix(transform)
        # 同一空间的原点和局部 +Y 方向骨端。保留缩放和剪切，不分解矩阵。
        head = vector(transform.translation)
        tail = vector(transform.translation + transform.col[1].xyz * final.bone.length)
        for key, value in (("head", head), ("tail", tail), ("length", dist(head, tail))):
            if key in keys:
                row[key] = value
    return row


def pose_bones(*, name=None, uid=None, bone=None, space="POSE", offset=0, limit=10, fields=None):
    """分页检查姿势骨骼。bone 为精确骨名。fields 筛选行，矩阵按行返回，长度按 BU。

    matrix、head、tail、length 来自依赖图求值。POSE 为骨架空间，WORLD 为世界空间，
    LOCAL 和 LOCAL_WITH_PARENT 采用 Blender 的空间转换。PARENT 相对求值父骨，根骨用 POSE。
    原对象的 location、rotation、scale 与 matrix_basis 不随 space 转换。四元数为 WXYZ，
    轴角为角度弧度及轴 XYZ，欧拉为 XYZ 弧度，顺序看 rotation_mode。rest_matrix 为骨架
    空间静止矩阵。evaluated_basis 与 matrix_channel 分别读取求值通道基础矩阵和通道矩阵。
    selected、hidden 为姿势通道标记。drivers 仅列直接作用于骨骼属性的对象驱动，
    排除约束属性和自定义属性。
    """
    keys = rig_options("pose_bones", name, uid, offset, limit, fields, bone)
    if type(space) is not str or space not in POSE_SPACES:
        _invalid("space", "空间须为 " + "、".join(POSE_SPACES))
    if "drivers" in keys:
        keys += tuple(k for k in ("driver_total", "drivers_truncated") if k not in keys)

    def read():
        bpy, scene, layer, obj = resolve_armature(name, uid)
        current = evaluated_armature(bpy, layer, obj)
        channels = obj.pose.bones if obj.pose is not None else ()
        if bone is not None:
            pose_bone(obj, bone)
        rows = [(i, p) for i, p in enumerate(checked(channels)) if bone is None or p.name == bone]
        drivers = None
        if any(k in keys for k in ("driver_total", "drivers", "drivers_truncated")):
            drivers = _drivers(obj, (p for _, p in rows[offset:offset + limit]), limit)

        def describe(pair):
            i, p = pair
            final = current.pose.bones.get(p.name) if current.pose is not None else None
            if final is None:
                raise QueryError("EVALUATION_MISMATCH", "求值骨架缺少对应姿势骨骼", bone=p.name)
            return _row(i, p, final, current, keys, space, drivers, limit)

        return dict(rig_info(bpy, scene, obj, limit), source="EVALUATED", space=space,
                    bone_total=len(channels), object_matrix_world=matrix(current.matrix_world),
                    **_page(rows, offset, limit, describe))

    return read
