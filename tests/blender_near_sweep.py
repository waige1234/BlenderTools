"""同场景三角峰的活动动作、反向 NLA 和单精度场景时钟对照。仅使用工厂后台。"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys


_STARTS = (14, 1024, 2048)
_SCALES = (None, .5, 1., 2.)
_WIDTH = 7/4096
_STEP = 1/32768


def _ulp(left):
    return 2.**(left.bit_length()-24)


def _times(left):
    # 既保留同一组请求，又逐个检查邻近的单精度可表示时刻。
    step = _ulp(left)
    count = min(211, int(_WIDTH/step))
    offsets = {i*_STEP for i in range(-56, 57)} | {j*step for j in range(-count, count+1)}
    return [left+_WIDTH+t for t in sorted(offsets)]


def _bind(scene, left, scale, obj, action):
    from blender_phase_one import check

    scene.collection.objects.link(obj)
    slot = action.slots.new(id_type="OBJECT", name=obj.name)
    bag = action.layers.new(name="Probe").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
    keys = [(left-3, 0), (left, 0), (left+_WIDTH, 1), (left+2*_WIDTH, 0), (left+5, 0)]
    if scale:
        keys = sorted((1+(left+5-t)/scale, v) for t, v in keys)
    # 与窄峰样本相同，只排序。普通曲线更新可能合并近键。
    curve = bag.fcurves.new("location", index=0)
    curve.keyframe_points.add(len(keys))
    for point, pair in zip(curve.keyframe_points, keys, strict=True):
        point.co = pair
        point.interpolation = "LINEAR"
    curve.keyframe_points.sort()
    action.update_tag()
    stored = [(k.co.x, k.co.y) for k in curve.keyframe_points]
    check(stored == keys, ("peak storage", scale, keys, stored))
    ad = obj.animation_data_create()
    strip = None
    if scale:
        strip = ad.nla_tracks.new().strips.new("Reverse", left-3, action)
        strip.action_slot = slot
        strip.use_reverse = True
        strip.scale = scale
        check((strip.frame_start, strip.frame_end, strip.action_frame_start, strip.action_frame_end) ==
              (left-3, left+5, 1, 1+8/scale) and strip.use_reverse and strip.scale == scale, "strip timing")
    else:
        ad.action = action
        ad.action_slot = slot
    check((strip or ad).action_slot == slot and action.users == 1, "binding")
    return obj, strip, curve


def _sweep(left):
    import bpy
    from BlenderTools._nla_time import map_time
    from blender_phase_one import check, snapshot

    scene = bpy.context.scene
    baseline = snapshot()
    frame, sub = scene.frame_current, scene.frame_subframe
    objects, actions = bpy.data.objects, bpy.data.actions
    owned, bindings, rows = [], [], []
    try:
        for scale in _SCALES:
            obj, action = objects.new("BT_Near", None), actions.new("BT_Near")
            owned.append((obj, obj.session_uid, action, action.session_uid))
            bindings.append(_bind(scene, left, scale, obj, action))
        for t in _times(left):
            scene.frame_set(int(t), subframe=t-int(t))
            graph = bpy.context.evaluated_depsgraph_get()
            actual = scene.frame_current_final
            check(graph.scene_eval.frame_current_final == actual, "evaluated clock")
            values = []
            for obj, strip, curve in bindings:
                mapped = map_time(strip, actual)["action_frame"] if strip else actual
                evaluated = obj.evaluated_get(graph)
                check(evaluated.original == obj and evaluated.is_evaluated, "evaluated identity")
                values.append([mapped, curve.evaluate(mapped), obj.location.x, evaluated.matrix_world.translation.x])
            rows.append([t, actual, values])
    finally:
        scene.frame_set(frame, subframe=sub)
        for obj, oid, action, aid in reversed(owned):
            check(objects.get(obj.name) == obj and obj.session_uid == oid and obj.users == 1
                  and obj.users_collection[:] == (scene.collection,) and obj.data is None, "probe ownership")
            scene.collection.objects.unlink(obj)
            objects.remove(obj, do_unlink=False)
            check(actions.get(action.name) == action and action.session_uid == aid and not action.users,
                  "probe action ownership")
            actions.remove(action, do_unlink=False)
        bpy.context.view_layer.update()
        check(not actions and snapshot() == baseline, "sweep restoration")
    return dict(left=left, rows=rows, restored=True)


def stage(root):
    import bpy
    from blender_hint_fixture import WIDTH
    from blender_phase_one import check

    check(WIDTH == _WIDTH and bpy.app.background and not bpy.data.filepath and not bpy.data.actions
          and not any((root/"assets").iterdir()), "isolated sweep")
    return dict(sweeps=[_sweep(left) for left in _STARTS])


def verify(data):
    """只读回执。用相同请求比较各组，另从可表示时刻反推取键边界。"""
    from BlenderTools._keyframe_values import _single
    from tools.run_exchange_test import require

    require(data["ok"] and data["mode"] == "export" and data["format"] == "GLB", "sweep receipt")
    result = []
    for left, sweep in zip(_STARTS, data["sweeps"], strict=True):
        center = left+_WIDTH
        require(sweep["restored"] and sweep["left"] == left, "sweep state")
        offsets = [[] for _ in _SCALES]
        for t, (request, host, values) in zip(_times(left), sweep["rows"], strict=True):
            require(t == request and host == _single(t), "scene clock")
            ideal = 1-abs(request-center)/_WIDTH
            timed = 1-abs(host-center)/_WIDTH
            for group, scale, reading in zip(offsets, _SCALES, values, strict=True):
                mapped, direct, channel, world = reading
                require(mapped == (1+(left+5-host)/scale if scale else host) == _single(mapped),
                        "action clock")
                # 本样本中，峰顶和两个端点都可能返回键值。
                dx = abs(host-center)
                radius = (scale or 1)*.0001
                expected = 1. if dx <= radius else 0. if _WIDTH-dx <= radius else timed
                require(abs(direct-expected) < 1e-6 and direct == channel == world,
                        ("direct/channel/world", left, scale, request, expected, reading))
                group.append((request-center, host-center, timed-ideal, direct-timed, world-ideal, direct == 1.))
        for scale, group in zip(_SCALES, offsets, strict=True):
            sides = []
            for sign in (-1, 1):
                side = [(sign*t, equal) for t, h, _, _, _, equal in group if t == h and sign*t >= 0]
                same = max(t for t, equal in side if equal)
                changed = min(t for t, equal in side if not equal)
                require(same <= .0001*(scale or 1) < changed and changed-same == _ulp(left), "peak boundary")
                sides.append([same, changed])
            require(sides[0] == sides[1], "asymmetric peak")
            common = [r for r in group if r[0] % _STEP == 0]
            result.append(dict(left=left, scale=scale, samples=len(group), ulp=_ulp(left),
                               last_same=sides[0][0], first_change=sides[0][1],
                               unique_times=len({r[1] for r in common}),
                               same_steps=sum(r[0] > 0 and r[5] for r in common),
                               **{key: max(abs(r[i]) for r in common)
                                  for i, key in enumerate(("clock", "curve", "total"), 2)}))
    return result


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.run_exchange_test import _stage

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    exe = args.blender.resolve(strict=True)
    args.output.mkdir(parents=True, exist_ok=False)
    folder = args.output.resolve(strict=True)
    (folder/"assets").mkdir()
    start = datetime.now(timezone.utc).isoformat()
    # 仅复用交换测试的工厂进程和回执协议，没有实际文件导出。
    data, ms = _stage(exe, folder, "export", "GLB", 1, 1200, variant="NEAR_SWEEP")
    if any((folder/"assets").iterdir()):
        raise RuntimeError("源曲线探测意外生成了文件")
    result = dict(started_utc=start, pid=data["pid"], version=data["version"], build=data["build"],
                  elapsed_ms=ms, exit_code=0, restored=True, samples=verify(data))
    with (folder/"receipt.json").open("x", encoding="utf8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
    print(json.dumps(result))
