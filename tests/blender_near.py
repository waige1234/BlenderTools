"""源文件和导入器固定。按秒校时只在同一份导入的可恢复副本上执行。"""

from copy import deepcopy


def clocks(base):
    # base 取自 RNA 回读值，使前三种时钟与源时钟之比恰为二的整数幂。
    return {"half": (15, base), "match": (30, base), "double": (60, base), "60": (60, 1.)}


def prepare_clocks(params, root, scene):
    import BlenderTools as bt
    from blender_clip_exchange import _error
    from blender_phase_one import check, success

    original = success(bt.plan_clip_exchange(**params, subdivisions=8))
    plans = {}
    for label, (fps, base) in clocks(scene.render.fps_base).items():
        params.update(receiver_fps=fps, receiver_fps_base=base)
        plan = plans[label] = success(bt.plan_clip_exchange(**params, subdivisions=8))
        check(not plan["blockers"] and plan["guard"] == original["guard"]
              and "KEY_NEIGHBORHOOD" in plan["warnings"], "missing clock review")
    changed = deepcopy(plans["60"])
    changed["clips"][0]["timing_risk"]["pose"]["source_radius"] = 0
    output = root/"stale-clock"
    _error(bt.export_clips(plan=changed, output=str(output), keep=True), "STALE_PLAN")
    check(not output.exists() and (scene.frame_current, scene.frame_subframe) == (4, .25)
          and success(bt.plan_clip_exchange(**params, subdivisions=8)) == plans["60"], "clock review changed source")
    return plans


def direct(rig, mesh, rows):
    """保持副本时按场景实际帧直接读曲线。最终姿势与形态随几何另行实测。"""
    from BlenderTools._fcurves import _curves
    from blender_phase_one import check

    def channels(owner, path, size):
        ad = owner.animation_data
        group = sorted((c for _, c in _curves(ad.action, ad.action_slot_handle, None, None) if c.data_path == path),
                       key=lambda c: c.array_index)
        check([c.array_index for c in group] == list(range(size)), "missing clock channels")
        return group

    keys = mesh.data.shape_keys
    curves = channels(rig, rig.pose.bones["Tip"].path_from_id("rotation_quaternion"), 4)
    curves += channels(keys, keys.key_blocks["Rise"].path_from_id("value"), 1)
    return [[c.evaluate(row["evaluated_frame"]) for c in curves] for row in rows]


def compare_clocks(data, request, expected, rig, mesh, measure, conform):
    from blender_adaptive import compare
    from blender_phase_one import check

    data["clocks"] = {}
    for label, (fps, base) in clocks(request["handoff"]["meta"]["fps_base"]).items():
        group = dict(initial=data["initial"])
        compare(group, dict(request, fps=fps, fps_base=base), expected, rig, mesh, measure, conform,
                hints=True, near=True)
        del group["initial"]
        check(data.setdefault("original_keys", group["original_keys"]) == group.pop("original_keys"),
              "clock changed original keys")
        data["clocks"][label] = group
