"""静止骨骼、编辑骨骼与骨骼集合。骨名及集合名只在当前骨架内定位。"""

from itertools import islice

from ._core import QueryError, check_time, checked
from ._queries import _invalid, _page
from ._rig import matrix, resolve_armature, rig_info, rig_options, vector


_HIERARCHY = ("index", "name", "parent", "depth")
ARMATURE_DEFAULT_FIELDS = {
    "armature": _HIERARCHY + ("connected", "deform", "head", "tail", "length",
                              "collections", "collection_total", "collections_truncated"),
    "bone_collections": _HIERARCHY + ("visible", "visible_effectively", "solo",
                                      "bones", "bone_total", "bones_truncated"),
}
ARMATURE_FIELDS = {
    "armature": ARMATURE_DEFAULT_FIELDS["armature"] + (
        "matrix", "roll", "inherit_scale", "inherit_rotation", "local_location"),
    "bone_collections": ARMATURE_DEFAULT_FIELDS["bone_collections"] + (
        "visible_ancestors", "editable", "local_override"),
}
_BONE_ATTRS = {"connected": "use_connect", "deform": "use_deform", "length": "length",
               "inherit_scale": "inherit_scale", "inherit_rotation": "use_inherit_rotation",
               "local_location": "use_local_location"}


def _depth(node, depths):
    # 深链不用递归，也不假定集合遍历顺序与父子关系一致。
    path = {}
    while node is not None and node.name not in depths:
        check_time()
        if node.name in path:
            raise QueryError("INVALID_HIERARCHY", "骨骼或集合的父级路径重复", name=node.name)
        path[node.name] = None
        node = node.parent
    level = depths[node.name] + 1 if node is not None else 0
    for name in reversed(path):
        depths[name] = level
        level += 1
    return level - 1


def _hierarchy(index, node, keys, depths):
    row = {}
    if "index" in keys:
        row["index"] = index
    if "name" in keys:
        row["name"] = node.name
    if "parent" in keys:
        parent = node.parent
        row["parent"] = parent.name if parent else None
    if "depth" in keys:
        row["depth"] = _depth(node, depths)
    return row


def _members(row, node, keys, key, limit):
    names, total, truncated = key + "s", key + "_total", key + "s_truncated"
    if not any(k in keys for k in (names, total, truncated)):
        return
    members = getattr(node, names)
    count = len(members)
    if names in keys:
        row[names] = [member.name for member in checked(islice(members, limit))]
    if total in keys or names in keys:
        row[total] = count
    if truncated in keys or names in keys:
        row[truncated] = count > limit


def armature(*, name=None, uid=None, bone=None, source="REST", offset=0, limit=10, fields=None):
    """按骨架原顺序分页读层级。REST 读静止骨，EDIT 仅读当前编辑中的骨，不切换模式。

    bone 精确匹配时保留原始 index，total 计匹配数，bone_total 和 root_total 计整个骨架。
    根骨 depth 为 0。head、tail 均在骨架空间，长度单位为 BU。可选 matrix 为骨架空间
    4×4 矩阵，按行返回。roll 为编辑骨滚转角，单位为弧度，REST 返回空值。
    fields 筛选行。collections 为直接所属集合名，按 limit 截断并附数量与截断标记。
    """
    keys = rig_options("armature", name, uid, offset, limit, fields, bone=bone)
    if type(source) is not str or source not in ("REST", "EDIT"):
        _invalid("source", "骨架来源须为 REST 或 EDIT")
    edit = source == "EDIT"

    def read():
        bpy, scene, _, obj = resolve_armature(name, uid, edit=edit)
        data = obj.data
        bones = data.edit_bones if edit else data.bones
        rows = []
        roots = 0
        for i, item in enumerate(checked(bones)):
            if item.parent is None:
                roots += 1
            if bone is None or item.name == bone:
                rows.append((i, item))
        if bone is not None and not rows:
            raise QueryError("BONE_NOT_FOUND", "目标骨架中没有指定骨骼", bone=bone)
        depths = {}

        def describe(pair):
            index, item = pair
            row = _hierarchy(index, item, keys, depths)
            for key, attr in _BONE_ATTRS.items():
                if key in keys:
                    row[key] = getattr(item, attr)
            if "head" in keys:
                row["head"] = vector(item.head if edit else item.head_local)
            if "tail" in keys:
                row["tail"] = vector(item.tail if edit else item.tail_local)
            if "matrix" in keys:
                row["matrix"] = matrix(item.matrix if edit else item.matrix_local)
            if "roll" in keys:
                row["roll"] = item.roll if edit else None
            _members(row, item, keys, "collection", limit)
            return row

        return dict(rig_info(bpy, scene, obj, limit), source=source, space="ARMATURE",
                    bone_total=len(bones), root_total=roots, collection_total=len(data.collections_all),
                    **_page(rows, offset, limit, describe))

    return read


def bone_collections(*, name=None, uid=None, offset=0, limit=10, fields=None):
    """按 collections_all 原顺序列出骨骼集合，包括空集合与子集合。编辑态成员未同步，拒绝读取。

    根集合 depth 为 0。visible 是自身开关，visible_effectively 是宿主返回的有效可见状态，
    solo 表示独显。fields 筛选行。bones 只列直接成员，按 limit 截断并附数量与截断标记。
    顶层 bone_total 与 root_total 为静止骨总数与根骨数。
    """
    keys = rig_options("bone_collections", name, uid, offset, limit, fields)

    def read():
        bpy, scene, _, obj = resolve_armature(name, uid)
        bones = obj.data.bones
        groups = list(enumerate(checked(obj.data.collections_all)))
        depths = {}

        def describe(pair):
            index, group = pair
            row = _hierarchy(index, group, keys, depths)
            for key in ("visible", "visible_effectively", "solo", "visible_ancestors", "editable",
                        "local_override"):
                if key in keys:
                    row[key] = getattr(group, "is_" + key)
            _members(row, group, keys, "bone", limit)
            return row

        return dict(rig_info(bpy, scene, obj, limit), source="REST", bone_total=len(bones),
                    root_total=sum(b.parent is None for b in checked(bones)), collection_total=len(groups),
                    **_page(groups, offset, limit, describe))

    return read
