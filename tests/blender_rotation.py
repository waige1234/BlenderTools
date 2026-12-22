"""对同一独立导入逐档试写和恢复，保存实际通道读数供离线复算。"""

import BlenderTools as bt
from BlenderTools._fcurves import _curves
from BlenderTools._keyframe_data import points
from BlenderTools._plans import digest
from blender_clip_exchange import _error
from blender_phase_one import check, success
from exchange_rotation_metrics import TOLERANCES


def _keys(rig, mesh):
    rows = []
    for name, owner in (("rig", rig), ("shape", mesh.data.shape_keys)):
        ad = owner.animation_data
        for _, curve in _curves(ad.action, ad.action_slot_handle, None, None):
            rows.append(dict(owner=name, path=curve.data_path, index=curve.array_index,
                             keys=[[p.co.x, p.co.y, p.interpolation] for p in curve.keyframe_points]))
    return rows


def _conflict(rig, token, frame):
    # 只改本次动作副本上的一个新键，再撤回这一处改动。失败的恢复须保留原令牌。
    ad = rig.animation_data
    path = rig.pose.bones["Tip"].path_from_id("rotation_quaternion")
    curve, = [c for _, c in _curves(ad.action, ad.action_slot_handle, None, None)
              if c.data_path == path and c.array_index == 0]
    point, = [p for p in curve.keyframe_points if p.co.x == frame]
    original = digest(points(curve))
    value = point.co.y
    try:
        point.co.y = .25
        check(digest(points(curve)) != original, "copy edit did not take")
        _error(bt.restore_clip(token=token, timeout=60), "RESTORE_CONFLICT")
        check(point.co.y == .25, "conflicting edit was lost")
    finally:
        point.co.y = value
    check(digest(points(curve)) == original, "failed to undo probe")


def compare(data, request, rig, mesh, measure, conform, *, tolerances=TOLERANCES):
    original = _keys(rig, mesh)
    tight = dict(request, rotation_tolerance=min(v for v in tolerances.values() if v))
    for options, error in ((dict(rotation_max_keys=0), "ROTATION_BUDGET"),
                           (dict(rotation_max_depth=0), "ROTATION_DEPTH")):
        _error(bt.plan_clip_conform(**tight, **options, timeout=60), error)
    altered = success(bt.plan_clip_conform(**tight, timeout=60))
    altered["timing"]["rotation"]["inserted"] += 1
    _error(bt.conform_clip(plan=altered, timeout=60), "STALE_PLAN")
    check(original == _keys(rig, mesh), "negative preflight affected keys")
    data.update(original_keys=original, variants={}, blocked=["ROTATION_BUDGET", "ROTATION_DEPTH", "STALE_PLAN"])

    def inspect(plan, token):
        keys = _keys(rig, mesh)
        stats = plan["timing"].get("rotation")
        if stats and stats["inserted"]:
            current = data["variants"]["base"]["keys"]
            path = rig.pose.bones["Tip"].path_from_id("rotation_quaternion")

            def frames(rows):
                row, = [r for r in rows if r["path"] == path and r["index"] == 0]
                return {p[0] for p in row["keys"]}

            _conflict(rig, token, min(frames(keys)-frames(current)))
            run["guards_copy"] = True
        return keys

    for label, tolerance in tolerances.items():
        opts = dict(request, rotation_tolerance=tolerance, rotation_max_depth=3)
        run = dict(initial=data["initial"])
        conform(run, opts, rig, measure, inspect=inspect)
        del run["initial"]
        check(original == _keys(rig, mesh) and not bt._clip_conform._pending, "key or receipt recovery")
        data["variants"][label] = run
