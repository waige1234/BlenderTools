"""传统曲线的绝对坐标编辑与闭合预检。完整快照只在当前请求内使用。"""

from dataclasses import dataclass
from math import fsum
from struct import pack, unpack

from ._core import QueryError, checked
from ._curve_data import measure, signature, snapshot
from ._curves import resolve_curve
from ._data_edit import DataEdit, context_id, identity, owners
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid


_MAX_FLOAT = float.fromhex("0x1.fffffep127")
_HANDLES = ("handle_left", "handle_right")


def _xyz(key, value):
    if value is None:
        return None
    if (type(value) not in (list, tuple) or len(value) != 3
            or any(type(x) not in (int, float) or not -_MAX_FLOAT <= x <= _MAX_FLOAT for x in value)):
        _invalid(key, "需要三个在单精度范围内的有限数，依次为局部 X、Y、Z")
    return list(unpack("!fff", pack("!fff", *value)))


def _resolve(spec):
    bpy, scene, layer = _host()
    obj = resolve_curve(scene, layer, None, spec["uid"])
    if not any(o == obj for o in checked(layer.objects)):
        raise QueryError("NOT_IN_VIEW_LAYER", "曲线编辑需要当前视图层中的对象")
    if obj.library or obj.override_library or not obj.is_editable:
        raise QueryError("READ_ONLY", "曲线编辑需要可编辑的本地对象")
    return bpy, scene, layer, obj, None


_TRANSACTION = DataEdit("curves", _resolve, measure, signature)
restore = _TRANSACTION.restore


def propose(row, spec):
    """保留其他点和第四坐标。邻点自动手柄可能连带重算，暂不编辑这类样条。"""
    points = row["points"]
    i = spec["point"]
    if i is not None and i >= len(points):
        raise QueryError("INDEX_OUT_OF_RANGE", "控制点序号超出范围", total=len(points))
    if row["type"] not in ("BEZIER", "POLY"):
        return row, ["SPLINE_TYPE"]
    bezier = row["type"] == "BEZIER"
    if bezier and any(p[h + "_type"] != "FREE" for p in checked(points) for h in _HANDLES):
        return row, ["CONSTRAINED_HANDLES"]
    if not bezier and any(spec[h] is not None for h in _HANDLES):
        return row, ["POLY_HANDLE"]
    cyclic = spec["cyclic"] if spec["cyclic"] is not None else row["cyclic"]
    if len(points) < 2 or (cyclic and not bezier and len(points) < 3):
        return row, ["TOO_FEW_POINTS"]
    result = dict(row, cyclic=cyclic)
    if i is not None:
        original = points[i]
        old = original["co"]
        new = spec["co"] if spec["co"] is not None else old[:3]
        edited = dict(original, co=new + old[3:])
        if bezier:
            for key in _HANDLES:
                value = spec[key]
                if value is None:
                    shifted = [fsum((v, -a, b)) for v, a, b in zip(original[key], old, new)]
                    if any(abs(x) > _MAX_FLOAT for x in shifted):
                        return row, ["HANDLE_OVERFLOW"]
                    value = _xyz(key, shifted)
                    if original[key] != old and value == new:
                        return row, ["HANDLE_COLLAPSE"]
                edited[key] = value
        result["points"] = list(points)
        result["points"][i] = edited
    return result, []


def _summary(row, index):
    return {"type": row["type"], "cyclic": row["cyclic"], "points": len(row["points"]),
            "point": row["points"][index] if index is not None else None}


def _blockers(obj, expected):
    data = obj.data
    reasons = []
    if data.library or data.override_library or not data.is_editable:
        reasons.append("LINKED_DATA")
    if data.shape_keys:
        reasons.append("SHAPE_KEYS")
    if data.animation_data:
        reasons.append("ANIMATED_DATA")
    if data.bevel_profile is not None or data.bevel_object or data.taper_object or data.asset_data:
        reasons.append("PROFILE_OR_ASSET")
    if obj.vertex_groups or any(m.type in {"HOOK", "NODES"} for m in obj.modifiers):
        reasons.append("POINT_DEPENDENCY")
    if data.dimensions == "2D" and expected["point"] is not None:
        point = expected["point"]
        if any(point[k][2] != 0 for k in ("co", *_HANDLES) if k in point):
            reasons.append("NONPLANAR_2D")
    return reasons


@dataclass
class CurvePlan:
    spec: dict

    def __call__(self):
        return self.assess()[0]

    def assess(self):
        spec = self.spec
        bpy, scene, layer, obj, _ = _resolve(spec)
        data = obj.data
        index, point = spec["spline"], spec["point"]
        if index >= len(data.splines):
            raise QueryError("INDEX_OUT_OF_RANGE", "样条序号超出范围", total=len(data.splines))
        values = snapshot(data)
        row = values["splines"][index]
        proposed, blockers = propose(row, spec)
        original, expected = _summary(row, point), _summary(proposed, point)
        blockers += _blockers(obj, expected)
        owner_ids = owners(bpy, data)
        record = {"kind": "curve", "spec": spec, "context": context_id(bpy, scene, layer, obj),
                  "source": identity(data), "source_id": digest(values), "owners": owner_ids,
                  "users": data.users}
        plan = {"action": spec["action"], "args": spec, "uid": obj.session_uid, "target": obj.name,
                "source": "ORIGINAL", "data_uid": data.session_uid, "frame": scene.frame_current,
                "subframe": scene.frame_subframe, "units": scene.unit_settings.system,
                "scale": scene.unit_settings.scale_length, "users": data.users, "shared": len(owner_ids) > 1,
                "owner_total": len(owner_ids), "owner_uids": owner_ids[:10],
                "owners_truncated": len(owner_ids) > 10, "original": original, "expected": expected}
        before = measure(bpy, layer, obj)
        # 求值可能推进回调。签发计划前再次核实源数据和上下文。
        _TRANSACTION._check(record, False)
        if not before["available"]:
            blockers.append("NO_EVALUATED_MESH")
        record["before"] = before
        status = "BLOCKED" if blockers else "NO_CHANGE" if original == expected else "READY"
        plan.update(before=before, guard=digest(record), status=status,
                    ready=status == "READY", blockers=blockers)
        values["splines"][index] = proposed
        return plan, record, values


def plan_curve_edit(*, uid, spline=0, point=None, co=None, handle_left=None, handle_right=None,
                    cyclic=None):
    """只读预检传统 CURVE 原始样条的单点编辑及闭合变更。样条和点均从零编号。

    co、handle_left、handle_right 是绝对局部 XYZ（BU）。贝塞尔整条须为 FREE 手柄，
    移动锚点时未指定的手柄随动。POLY 保留第四坐标。只改闭合时省略 point，显式给
    cyclic=True 或 False。仅 ready=True 可交给 model，执行时编辑独立副本。
    """
    _validate_uid("uid", uid)
    for key, index in (("spline", spline), ("point", point)):
        if key == "point" and index is None:
            continue
        if type(index) is not int or not 0 <= index <= 2**31 - 1:
            _invalid(key, "序号须为非负整数")
    if cyclic is not None and type(cyclic) is not bool:
        _invalid("cyclic", "闭合状态须为布尔值")
    moving = any(x is not None for x in (co, handle_left, handle_right))
    if moving != (point is not None) or not moving and cyclic is None:
        _invalid("point", "点号与点或手柄坐标须同时提供，单独变更闭合只需指定 cyclic")
    return CurvePlan(dict(action="CURVE_EDIT", uid=uid, spline=spline, point=point, cyclic=cyclic,
                          co=_xyz("co", co), handle_left=_xyz("handle_left", handle_left),
                          handle_right=_xyz("handle_right", handle_right)))


def _attach(obj, data):
    obj.data = data


def execute(request, supplied, keep, pending):
    plan, record, expected = request.assess()
    if plan != supplied:
        raise QueryError("STALE_PLAN", "曲线预检已变化，须重新获取计划")
    if not plan["ready"]:
        raise QueryError("NO_CHANGE" if plan["status"] == "NO_CHANGE" else "CURVE_BLOCKED",
                         "没有可执行的曲线变更，请核对预检结果", status=plan["status"])
    spec = record["spec"]
    index, i = spec["spline"], spec["point"]

    def prepare(copy):
        if signature(copy) != record["source_id"]:
            raise QueryError("ATTRIBUTE_MISMATCH", "写入前曲线副本与原件不符")
        spline = copy.splines[index]
        row = expected["splines"][index]
        if i is not None:
            point = row["points"][i]
            if spline.type == "BEZIER":
                p = spline.bezier_points[i]
                p.co = point["co"]
                p.handle_left = point["handle_left"]
                p.handle_right = point["handle_right"]
            else:
                spline.points[i].co = point["co"]
        if spline.use_cyclic_u != row["cyclic"]:
            spline.use_cyclic_u = row["cyclic"]
        actual = snapshot(copy)
        if actual != expected:
            raise QueryError("ATTRIBUTE_MISMATCH", "副本曲线、控制点、手柄或属性未按计划写入")
        return digest(actual), {"spline": index, "point": i, "original": plan["original"],
                                "edited": _summary(actual["splines"][index], i)}

    return _TRANSACTION.execute(plan, record, keep, pending, prepare, _attach)
