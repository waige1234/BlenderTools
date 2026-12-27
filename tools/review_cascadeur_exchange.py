"""离线复核合成 FBX。所有位置误差以米计，按相对片段秒数对齐两端。"""

import argparse
import json
from math import acos, degrees, dist, hypot, isfinite
from pathlib import Path

if __package__:
    from .run_exchange_test import _helper, require
    from .run_dependency_test import identity
else:
    from run_exchange_test import _helper, require
    from run_dependency_test import identity


def axes(p):
    x, y, z = p
    return [x, z, -y]


def metres(p):
    return [x/100 for x in p]


def add(p, q):
    return [a+b for a, b in zip(p, q, strict=True)]


def sub(p, q):
    return [a-b for a, b in zip(p, q, strict=True)]


def unit(q):
    length = hypot(*q)
    require(isfinite(length) and length > 1e-8, "invalid quaternion")
    return [v/length for v in q]


def conj(q):
    w, x, y, z = q
    return [w, -x, -y, -z]


def mul(a, b):
    w, x, y, z = a
    s, i, j, k = b
    return [w*s-x*i-y*j-z*k, w*i+x*s+y*k-z*j, w*j-x*k+y*s+z*i, w*k+x*j-y*i+z*s]


def rotate(q, p):
    return mul(mul(q, [0, *p]), conj(q))[1:]


def gauge_report(src, dst):
    require(not dst["temp"]["joints"]["total"] and dst["links"]["parent"] is None, "static hierarchy")
    require(src["faces"] == dst["faces"] and len(dst["raw"]) == len(src["vertices"]) == 4, "static topology")
    tr = dst["transform"]
    q = unit(tr["rotation"])
    world = [metres(add(tr["position"], rotate(q, [a*b for a, b in zip(p, tr["scale"], strict=True)])))
             for p in dst["raw"]]
    ref = [[v*src["units"]["scale_length"] for v in axes(p)] for p in src["vertices"]]
    err = max(dist(a, b) for a, b in zip(world, ref, strict=True))
    require(err < 1e-5, "axis/unit control failed")
    return dict(error_m=err, origin=world[0], axes_m=[sub(p, world[0]) for p in world[1:]])


def binding(source, observed):
    require(source["bound"] and source["faces"] == observed["faces"], "actor topology")
    require(len(source["vertices"]) == len(observed["raw"]) == 6 and
            max(dist(a, b) for a, b in zip(source["vertices"], observed["raw"])) < 1e-6, "mesh reference")
    require(source["groups"] == ["Root", "Tip"], "source groups")
    weights = [[[i, row[name]] for i, name in enumerate(source["groups"]) if name in row]
               for row in source["weights"]]
    require(len(weights) == 6 and weights == observed["weights"], "influence indices or weights changed")
    require([(b["name"], b["parent"]) for b in source["bones"]] == [("Root", None), ("Tip", "Root")],
            "source hierarchy")
    objects = {o["id"]: o["name"] for o in observed["temp"]["objects"]["items"]}
    tracks = observed["tracks"]
    require(tracks["space"] == "global" and len(tracks["tracks"]) == 2, "expected two global tracks")
    parents = {o["name"]: objects.get(o["parent"]) for o in tracks["tracks"].values()}
    require(parents == {"Root": "BT_Rig", "Tip": "Root"}, "receiver hierarchy")
    return {o["name"]: o["values"] for o in tracks["tracks"].values()}


def pose_skin(source, tracks, frame):
    """用接收骨骼的相对运动和源权重重算线性蒙皮，与宿主求值点分开统计。"""
    transforms = {}
    for name, track in tracks.items():
        q = mul(unit(track["rotation"][frame]), conj(unit(track["rotation"][0])))
        origin, target = [metres(track["position"][i]) for i in (0, frame)]
        transforms[name] = (origin, target, q)
    result = []
    for point, weights in zip(source["vertices"], source["weights"], strict=True):
        blended = [0., 0., 0.]
        for name, w in weights.items():
            origin, target, q = transforms[name]
            moved = add(target, rotate(q, sub(axes(point), origin)))
            blended = add(blended, [v*w for v in moved])
        result.append(blended)
    return result


def actor_report(src, dst):
    source, grid = src["source"], src["sampling"]
    values = binding(source, dst)
    fps = dst["context"]["play"]["fps"]
    n = len(dst["points"])
    require(n == dst["temp"]["timeline"]["frame_count"] and dst["tracks"]["frames"] == list(range(n))
            and abs((n-1)/fps-grid["duration_seconds"]) < 1e-7, "frame range or duration")
    require(source["scale"] == 1 and source["fps_base"] == 1 and source["fps"] == grid["fps"],
            "unexpected source units or clock")
    # 单独检验起始时间投影到最近接收帧的假设。主误差不使用该补偿。
    start, rate = grid["start"], grid["fps"]
    offset = round(start*fps/rate)*rate/fps-start
    ref = source["samples"]

    def sample(t):
        index = max(0, min(len(ref)-1, round(10*t)))
        row = ref[index]
        require(abs(row["frame"]-start-max(0, min(8, t))) < 1e-6, "unmeasured sample")
        return row

    rows = []
    root, tip = values["Root"], values["Tip"]
    for i, points in enumerate(dst["points"]):
        t = i*rate/fps
        row = sample(t)
        x, y = metres(root["position"][i]), metres(tip["position"][i])
        delta = sub(x, axes(row["root"]))
        # 用实际世界相对旋转与源静止骨长推算叶端，接收端没有第三个端点关节。
        q = mul(unit(tip["rotation"][i]), conj(unit(tip["rotation"][0])))
        rest = source["bones"][1]
        tail = add(y, rotate(q, axes(sub(rest["tail"], rest["head"]))))
        src_q = unit(row["pose"]["Tip"]["rotation"])
        dq = mul(q, conj([src_q[0], *axes(src_q[1:])]))
        residual = [sub(metres(p), axes(v)) for p, v in zip(points, row["vertices"], strict=True)]
        require(len(residual) == 6, "unexpected vertex count")
        predicted = pose_skin(source, values, i)
        rows.append(dict(frame=i, source_frame=row["frame"], root_m=hypot(*delta),
                         binding_m=max(dist(metres(p), v) for p, v in zip(points, predicted, strict=True)),
                         head_m=dist(y, axes(row["head"])), inferred_tail_m=dist(tail, axes(row["tail"])),
                         length_error_m=abs(dist(x, y)-1), rotation_deg=degrees(2*acos(min(1., abs(dq[0])))),
                         skin_m=max(hypot(*e) for e in residual), relative_skin_m=max(dist(e, delta) for e in residual),
                         mixed_m=max(dist(residual[j], delta) for j in (2, 3)),
                         shifted_root_m=dist(x, axes(sample(t+offset)["root"]))))
    peaks = {k: max(r[k] for r in rows) for k in rows[0] if k.endswith(("_m", "_deg"))}
    require(all(isfinite(v) for r in rows for v in r.values()), "nonfinite result")
    keys = [layer["keys"] for layer in dst["temp"]["layers"] if layer["kind"] == "layer"]
    require(len(keys) == 1 and keys[0] and keys[0] == sorted(set(keys[0])) and keys[0][0] == 0
            and keys[0][-1] == n-1, "unexpected layer keys")
    require(peaks["binding_m"] < 1e-5 and peaks["length_error_m"] < 1e-5, "skin or bone length control")
    return dict(frames=n, keys=keys[0], peaks=peaks, offset_source_frames=offset, end_m=rows[-1]["root_m"],
                receiver_peak_x_m=max(v[0] for v in root["position"])/100,
                source_peak_x_m=max(r["root"][0] for r in ref), samples=rows)


def file_samples(path, grid):
    curves = _helper("exchange_clip_timing").fbx_channels(path.read_bytes())
    expected = [(grid["start"]+i*grid["step"])/grid["fps"] for i in range(grid["count"])]
    require(len(curves) == 27 and all(len(times) == len(expected) for _, _, times in curves),
            "expected nine channels on each of three transforms")
    err = max(abs(a-b) for _, _, times in curves for a, b in zip(expected, times))
    require(err < 1e-7, "FBX sample grid")
    return dict(curves=len(curves), count=len(expected), first_s=expected[0], last_s=expected[-1], error_s=err)


def review(root):
    root = Path(root).resolve(strict=True)

    def read(name):
        return json.loads((root/(name+".json")).read_bytes())

    source, base = read("export"), read("baseline")
    require(source["source_preserved"] and source["format"] == "FBX", "source")
    require(set(source["cases"]) == {"gauge", "fps24", "half24", "fps30", "zero24", "dense24", "dense30"},
            "missing case")
    results = {}
    for case, src in source["cases"].items():
        dst = read(case+"-read")
        require(read(case+"-after") == base and read(case+"-closed")["status"] == "closed"
                and dst["context"]["pid"] == base["context"]["pid"], "session or cleanup")
        require(identity(root/"assets"/(case+".fbx")) == src["file"], "transport changed")
        if case == "gauge":
            results[case] = gauge_report(src, dst)
        else:
            report = actor_report(src, dst)
            report["file"] = file_samples(root/"assets"/(case+".fbx"), src["sampling"])
            clock = read(case+"-clock")
            require(clock["target"]["count"] == report["frames"], "sampling plan")
            report["collisions"] = clock["collisions"]
            results[case] = report
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    result = review(parser.parse_args().folder)
    print(json.dumps({k: {a: b for a, b in row.items() if a != "samples"}
                      for k, row in result.items()}, indent=2, allow_nan=False))
