"""原始网格上的雕刻属性和对象状态。缺层只报告，不创建默认值。"""

from math import fsum, isfinite

from ._core import QueryError, checked
from ._queries import _CONTEXT, _IDENTITY, _context, _host, _identity, _mesh_options, _page, _target
from ._sculpt_state import inspect_state


_ELEMENTS = ("vertices", "edges", "polygons", "mask", "face_sets", "hidden")
SCULPT_FIELDS = _IDENTITY + _CONTEXT + (
    "mode", "source", "available", "users", "shared", "owner_total", "owner_uids",
    "owners_truncated", "dyntopo", "dyntopo_owner_count", "dyntopo_owner_uids",
    "multires", "multires_total", "multires_truncated", "multires_owner_count",
    "multires_owner_uids", "blockers",
) + _ELEMENTS
_TOTALS = {
    "owner_uids": ("owner_total", "owners_truncated"),
    "dyntopo_owner_uids": ("dyntopo_owner_count",),
    "multires_owner_uids": ("multires_owner_count",),
    "multires": ("multires_total", "multires_truncated"),
}

_ATTRIBUTES = {
    ".sculpt_mask": ("POINT", "FLOAT", "vertices"),
    ".sculpt_face_set": ("FACE", "INT", "polygons"),
    ".hide_vert": ("POINT", "BOOLEAN", "vertices"),
    ".hide_edge": ("EDGE", "BOOLEAN", "edges"),
    ".hide_poly": ("FACE", "BOOLEAN", "polygons"),
}


def _layer(mesh, name):
    attribute = mesh.attributes.get(name)
    if attribute is None:
        return None
    domain, kind, elements = _ATTRIBUTES[name]
    if attribute.domain != domain or attribute.data_type != kind:
        raise QueryError("INVALID_ATTRIBUTE", "雕刻属性的域或类型不符", attribute=name,
                         domain=attribute.domain, data_type=attribute.data_type,
                         expected_domain=domain, expected_type=kind)
    data = attribute.data
    expected = len(getattr(mesh, elements))
    if len(data) != expected:
        raise QueryError("INVALID_ATTRIBUTE", "雕刻属性长度与网格不符", attribute=name,
                         length=len(data), expected_length=expected)
    return data


def _values(data):
    if data is not None:
        for item in checked(data):
            yield item.value


def read_attributes(mesh):
    """在调用者已排除动态拓扑的基础网格上取五层原值快照，缺失项为 None。"""
    result = {}
    for name in _ATTRIBUTES:
        data = _layer(mesh, name)
        result[name] = None if data is None else tuple(_values(data))
    return result


def _sample():
    return {"count": 0, "indices": [], "truncated": False}


def _note(row, index, limit):
    row["count"] += 1
    if len(row["indices"]) < limit:
        row["indices"].append(index)
    else:
        row["truncated"] = True


def _mask(data, limit):
    result = {key: _sample() for key in ("nonzero", "full", "nonfinite", "out_of_range")}
    result.update(present=data is not None, min=None, max=None, mean=None)
    if data is None:
        return result

    def finite_values():
        for i, value in enumerate(_values(data)):
            if not isfinite(value):
                _note(result["nonfinite"], i, limit)
                continue
            if value != 0:
                _note(result["nonzero"], i, limit)
            if value == 1:
                _note(result["full"], i, limit)
            if not 0 <= value <= 1:
                _note(result["out_of_range"], i, limit)
            if result["min"] is None or value < result["min"]:
                result["min"] = value
            if result["max"] is None or value > result["max"]:
                result["max"] = value
            yield value

    total = fsum(finite_values())
    count = len(data) - result["nonfinite"]["count"]
    if count:
        result["mean"] = total / count
    return result


def _hidden(data, limit):
    result = {"present": data is not None, **_sample()}
    for i, value in enumerate(_values(data)):
        if value:
            _note(result, i, limit)
    return result


def _face_sets(data, hidden, offset, limit):
    # 每个面可能自成一组。只为本页分配样本，保留原始有符号 ID。
    ids = sorted(set(_values(data)))
    page = _page(ids, offset, limit, lambda key: {"id": key, "hidden": 0, **_sample()})
    rows = {item["id"]: item for item in page["items"]}
    if rows:
        for i, key in enumerate(_values(data)):
            row = rows.get(key)
            if row is not None:
                _note(row, i, limit)
                if hidden is not None and hidden[i].value:
                    row["hidden"] += 1
    return {"present": data is not None, **page}


def sculpt(*, name=None, uid=None, offset=0, limit=10, fields=None):
    """对象或雕刻模式检查原始基础网格，不切模式，不推断多级细分高层属性。

    未指定目标时读取活动网格。任一共享对象启用动态拓扑时 available 为假，元素字段
    返回空值。blockers 列出写入限制。缺层时 present 为假。遮罩统计只计有限值，
    full 为恰好 1，越界值保留原值。隐藏点、边、面独立统计，面组隐藏数只看面属性。
    offset 仅用于按原始 ID 升序的面组分页。limit 限制页长、索引样本及使用者与修改器列表长度。
    fields 指定对象 UID 列表或多级细分列表时一并返回对应总数。
    """
    keys = _mesh_options("sculpt", name, uid, "ORIGINAL", limit, fields, offset)
    for key, totals in _TOTALS.items():
        if key in keys:
            keys += tuple(k for k in totals if k not in keys)

    def read():
        bpy, scene, layer = _host()
        obj = _target(scene, layer, name, uid)
        mesh = obj.data
        if obj.is_evaluated or mesh.is_evaluated:
            raise QueryError("EVALUATED", "须从原始对象定位雕刻网格")
        modes = ("OBJECT", "SCULPT")
        if bpy.context.mode not in modes or obj.mode not in modes or mesh.is_editmode:
            raise QueryError("WRONG_MODE", "雕刻检查需要对象或雕刻模式",
                             context_mode=bpy.context.mode, object_mode=obj.mode)
        state = inspect_state(bpy, obj, limit)
        available = not state["dyntopo"] and "DYNTOPO" not in state["blockers"]
        result = {**_identity(obj), **_context(scene, obj, "ORIGINAL"), **state,
                  "available": available}
        if not available:
            result.update(dict.fromkeys(_ELEMENTS))
        else:
            for key in ("vertices", "edges", "polygons"):
                if key in keys:
                    result[key] = len(getattr(mesh, key))
            if "mask" in keys:
                result["mask"] = _mask(_layer(mesh, ".sculpt_mask"), limit)
            if "face_sets" in keys or "hidden" in keys:
                faces = _layer(mesh, ".hide_poly")
                if "face_sets" in keys:
                    groups = _layer(mesh, ".sculpt_face_set")
                    result["face_sets"] = _face_sets(groups, faces, offset, limit)
                if "hidden" in keys:
                    result["hidden"] = {
                        "vertices": _hidden(_layer(mesh, ".hide_vert"), limit),
                        "edges": _hidden(_layer(mesh, ".hide_edge"), limit),
                        "faces": _hidden(faces, limit),
                    }
        return {key: result[key] for key in keys}

    return read
