"""将本批实际 WXYZ 键复制到无绑定动作，直接测量新增键附近的 FCurve.evaluate。"""

import json
from math import atan2, dist, hypot, isfinite
from struct import pack, unpack


def _check(test):
    if not test:
        raise ValueError("新增键邻近帧探测的输入或读数异常")


def _shift(frame, n):
    # 本例只涉及正帧。相邻单精度数间距随指数变化。
    return unpack("f", pack("I", unpack("I", pack("f", frame))[0]+n))[0]


def _directions(a, b):
    a, b = ([x/hypot(*q) for x in q] for q in (a, b))
    d, s = dist(a, b), hypot(*(x+y for x, y in zip(a, b)))
    return 4*atan2(min(d, s), max(d, s))


def _input(folder, name, frame):
    src = json.loads((folder/("read-x8-"+name+"-60")/"import.json").read_bytes())
    pair = src["clocks"]["60"]["variants"]

    def extract(label):
        tracks = {r["index"]: r["keys"] for r in pair[label]["keys"]
                  if r["owner"] == "rig" and r["path"] == 'pose.bones["Tip"].rotation_quaternion'}
        _check(tracks.keys() == {0, 1, 2, 3})
        return [tracks[i] for i in range(4)]

    curves = extract("2e-5")
    rows = pair["2e-5"]["corrected"]["snapshot"]["samples"]
    point, = [p for p in rows if p["frame"] == frame]
    host = point["evaluated_frame"]
    index = min(range(len(curves[0])), key=lambda i: abs(curves[0][i][0]-host))
    key = curves[0][index][0]
    _check(key not in {p[0] for p in extract("base")[0]} and abs(key-host) < 1e-5)
    return dict(name=name, curves=curves, index=index, frame=frame, host=host, local=point["pose"]["Tip"]["local"])


def inputs(folder):
    return [_input(folder, "First", 6.015625), _input(folder, "Return", 16.03125)]


def _times(row):
    i, curves = row["index"], row["curves"]
    _check(len(curves) == 4 and 0 < i < len(curves[0])-1 and 65 < len(curves[0]) < 150)
    frames = [t for t, _, _ in curves[0]]
    for curve in curves:
        _check([t for t, _, _ in curve] == frames and all(
            0 < t < 40 and _shift(t, 0) == t and isfinite(y) and abs(y) < 1.001 and mode == "LINEAR"
            for t, y, mode in curve))
    _check(all(b-a > .005 for a, b in zip(frames, frames[1:])))
    return [_shift(frames[i], n) for n in range(-128, 129)]


def stage(root):
    import bpy
    from blender_animation import add_curve

    actions = bpy.data.actions
    rows = json.loads((root/"expected.json").read_bytes())
    _check(len(rows) == 2 and bpy.app.background and not bpy.data.filepath and not actions)
    outputs = []
    for row in rows:
        times = _times(row)
        action = actions.new("BT_SampleTime")
        uid = action.session_uid
        try:
            slot = action.slots.new(id_type="OBJECT", name="Probe")
            bag = action.layers.new(name="Probe").strips.new(type="KEYFRAME").channelbags.new(slot=slot)
            for i, keys in enumerate(row["curves"]):
                add_curve(bag, "rotation_quaternion", i, keys, "CONSTANT")
            _check(all(c.array_index == i and [[k.co.x, k.co.y, k.interpolation] for k in c.keyframe_points] == keys
                       for i, (c, keys) in enumerate(zip(bag.fcurves, row["curves"], strict=True))))
            outputs.append([[c.evaluate(t) for c in bag.fcurves] for t in times])
        finally:
            _check(action.session_uid == uid and not action.users and actions.get(action.name) == action)
            actions.remove(action, do_unlink=False)
    return dict(restored=not actions, readings=outputs)


def verify(folder, probe):
    rows = inputs(folder)
    data = json.loads((probe/"import.json").read_bytes())
    _check(rows == json.loads((probe/"expected.json").read_bytes()) and data["ok"] and data["restored"])
    report = {}
    for row, values in zip(rows, data["readings"], strict=True):
        times = _times(row)
        center = [c[row["index"]][1] for c in row["curves"]]
        _check(len(times) == len(values) and values[128] == center and row["host"] in times)
        first = next(i for i in range(1, 129) if values[128-i] != center)
        last = next(i for i in range(1, 129) if values[128+i] != center)
        index = times.index(row["host"])
        report[row["name"]] = dict(source_frame=row["frame"], key=times[128], host=times[index],
                                   host_steps=index-128, same_as_key=values[index] == center,
                                   first_change_left=first, first_change_right=last,
                                   pose_error_rad=_directions(row["local"], values[index]))
    return report
