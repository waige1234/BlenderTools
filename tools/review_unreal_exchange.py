"""仅复核本台架的 UE 回执。坐标从非对称标尺测出，所有位置误差以毫米报告。"""

import argparse
from itertools import permutations, product
import json
from math import dist, hypot, isfinite
from pathlib import Path
import sys

if __package__:
    from .run_exchange_test import require
    from .run_dependency_test import identity
    from .review_cascadeur_exchange import file_samples, sub, add, unit, mul, conj, rotate
else:
    from run_exchange_test import require
    from run_dependency_test import identity
    from review_cascadeur_exchange import file_samples, sub, add, unit, mul, conj, rotate


def remap(p, axes, factor):
    return [p["XYZ".index(a[-1])]*factor*(-1 if a.startswith("-") else 1) for a in axes]


def gauge(src, data):
    # 以所有顶点检验符号、排列和单位，不依赖导入器的顶点排序或拆点方式。
    candidates = []
    raw = data["points"]
    for perm in permutations("XYZ"):
        for signs in product(("", "-"), repeat=3):
            axes = [s+a for s, a in zip(signs, perm)]
            points = [remap(p, axes, src["units"]["scale_length"]*100) for p in src["vertices"]]
            err = max(min(dist(p, q) for q in points) for p in raw)
            if err < .001:
                candidates.append((axes, points))
    require(len(candidates) == 1, "no unique signed axis mapping at cm scale")
    axes, points = candidates[0]
    ids = data["indices"]
    require(len(ids) == 12, "static face count")
    faces = [ids[i:i+3] for i in range(0, 12, 3)]
    result, _ = geometry(points, src["faces"], dict(enumerate(raw)), faces)
    return dict(result, axes=axes)


def geometry(reference, faces, vertices, triangles):
    mapping = {}
    for key, p in vertices.items():
        matches = [i for i, v in enumerate(reference) if dist(p, v) < .001]
        require(len(matches) == 1, "ambiguous or changed vertex")
        mapping[key] = matches[0]
    require(set(mapping.values()) == set(range(len(reference))), "missing point")
    require(set(mapping) == {i for tri in triangles for i in tri}, "unreferenced or missing vertices")
    actual = [[mapping[i] for i in tri] for tri in triangles]

    def canonical(rows):
        return sorted(min(t[i:]+t[:i] for i in range(3)) for t in rows)

    same = canonical(actual) == canonical(faces)
    require(same or canonical(actual) == canonical([f[::-1] for f in faces]), "face or winding mismatch")
    err = max(dist(p, reference[mapping[i]]) for i, p in vertices.items())
    return dict(render_vertices=len(vertices), positions=len(reference), faces=len(actual),
                order="same" if same else "reversed", error_mm=err*10), mapping


def vertices(packet):
    rows = packet["vertices"]
    result = {i: p for i, *p in rows}
    require(len(rows) == len(result) and all(len(v) == 3 and all(map(isfinite, v)) for v in result.values()),
            "invalid skin packet")
    return result


def delta(current, rest):
    def q(t):
        x, y, z, w = t["rotation"]
        return unit([w, x, y, z])
    return mul(q(current), conj(q(rest)))


def move_point(packet, rest, name, idx):
    offset = sub(rest["reference"][idx], rest[name]["translation"])
    return add(packet[name]["translation"], rotate(delta(packet[name], rest[name]), offset))


def fit_weights(rows, rest, weights, mapping):
    """以两骨刚性预测间距最大的时刻估计 Tip 贡献。相同运动不能辨别权重。"""
    result = {}
    for packet in rows:
        for i, p in vertices(packet).items():
            idx = mapping[i]
            if len(weights[idx]) != 2:
                continue
            base = move_point(packet, rest, "root", idx)
            line = sub(move_point(packet, rest, "tip", idx), base)
            span = hypot(*line)
            if span <= result.get(str(idx), {}).get("span_cm", .001):
                continue
            w = sum(x*y for x, y in zip(sub(p, base), line))/span**2
            result[str(idx)] = dict(span_cm=span, seconds=packet["seconds"],
                                    expected=weights[idx]["Tip"], inferred=w)
    return result


def positions(packet, rest, ref, axes, weights, mapping, co):
    root, tip = packet["root"]["translation"], packet["tip"]["translation"]
    r = sub(root, remap(ref["root"], axes, 100))
    rotation = delta(packet["tip"], rest["tip"])
    expected = ref["pose"]["Tip"]["rotation"]
    target = co.convert(dict(translation=[0]*3, rotation=expected[1:]+expected[:1], scale=[1]*3), axes=axes)
    angle = co.angle(rotation[1:]+rotation[:1], target["rotation"])
    tail = add(tip, rotate(rotation, remap([0, 1, 0], axes, 100)))
    errors, relative, binding, mixed = [], [], [], []
    points = vertices(packet)
    require(points.keys() == mapping.keys(), "vertex IDs changed")
    for i, p in points.items():
        idx = mapping[i]
        e = sub(p, remap(ref["vertices"][idx], axes, 100))
        errors.append(hypot(*e))
        relative.append(dist(e, r))
        if len(weights[idx]) > 1:
            mixed.append(relative[-1])
        # 由源权重和接收组件的实际运动重算线性蒙皮。使用源参考顶点，避免把接收误差当作参考。
        predicted = [0., 0., 0.]
        for bone, weight in weights[idx].items():
            v = move_point(packet, rest, bone.lower(), idx)
            predicted = add(predicted, [x*weight for x in v])
        binding.append(dist(p, predicted))
    return dict(root_mm=10*hypot(*r), head_mm=10*dist(tip, remap(ref["head"], axes, 100)),
                inferred_tail_mm=10*dist(tail, remap(ref["tail"], axes, 100)), angle_deg=angle,
                bone_length_mm=10*abs(dist(root, tip)-100), skin_mm=10*max(errors),
                relative_mm=10*max(relative), mixed_mm=10*max(mixed), binding_mm=10*max(binding))


def peaks(rows):
    require(rows and all(isfinite(v) for row in rows for v in row.values()), "invalid measurements")
    return {k: max(r[k] for r in rows) for k in rows[0]}


def measure(src, data, axes, co):
    model, grid = src["source"], src["sampling"]
    require(model["bound"] and model["scale"] == 1 and len(model["vertices"]) == 6, "fixture")
    clip, rig = data["source"], data["rig"]
    rate = clip["frame_rate"]["numerator"]/clip["frame_rate"]["denominator"]
    require(rate == data["hz"] and len(clip["poses"]) == len(data["posed"]) ==
            1+round(grid["duration_seconds"]*rate), "import clock")
    require(clip["space"] == "component" and clip["rig"]["skeleton"] == rig["skeleton"], "skeleton")
    names = {k.lower(): k for k in rig["bones"]}
    root, tip = names["root"], names["tip"]
    require(rig["parents"][tip] == root and {root, tip} <= set(clip["tracks"]), "chain or tracks")
    require(len(data["playback"]) == len(model["samples"]) == 81, "playback coverage")
    reference = [remap(v, axes, 100) for v in model["vertices"]]
    first = data["posed"][0]
    geo, mapping = geometry(reference, model["faces"], vertices(first), first["faces"])
    require(first["faces"] == data["playback"][0]["faces"], "topology changed")
    rest = dict(first, reference=reference)
    result = dict(geometry=geo, parents=rig["parents"], tracks=clip["tracks"], hz=rate,
                  keys=len(clip["poses"]), seconds=(len(clip["poses"])-1)/rate)
    posed, playing, anchors, source_errors, component_diffs = [], [], [], [], []
    for i, row in enumerate(data["playback"]):
        t = i/10/grid["fps"]
        require(abs(t-row["seconds"]) < 1e-7, "time alignment")
        ref = model["samples"][i]
        require(abs(ref["frame"]-(grid["start"]+i/10)) < 1e-6, "source sample")
        playing.append(positions(row, rest, ref, axes, model["weights"], mapping, co))
        if abs(t*rate-round(t*rate)) < 1e-6:
            index = round(t*rate)
            anchors.append(playing[-1])
            frame = data["posed"][index]
            pose = clip["poses"][index]
            direct, sampled = vertices(frame), vertices(row)
            require(direct.keys() == sampled.keys(), "preview vertex IDs changed")
            component_diffs.append(dict(
                root_mm=10*dist(frame["root"]["translation"], row["root"]["translation"]),
                angle_deg=co.angle(frame["tip"]["rotation"], row["tip"]["rotation"]),
                skin_mm=10*max(dist(direct[j], sampled[j]) for j in direct)))
            source_errors.extend(dist(pose[b]["translation"], frame[k]["translation"])*10
                                 for k, b in (("root", root), ("tip", tip)))
            posed.append(positions(frame, rest, ref, axes, model["weights"], mapping, co))
    require(len(anchors) == len(data["posed"]), "unverified source key")
    wrapper = rig["root"]
    require(rig["parents"][wrapper] is None and rig["parents"][root] == wrapper and
            set(rig["bones"]) == {wrapper, root, tip} == set(clip["tracks"]), "unexpected root chain")
    result.update(top=wrapper, top_scale=rig["reference"][wrapper]["scale"],
                  top_mm=10*max(hypot(*p[wrapper]["translation"]) for p in clip["poses"]),
                  root_peak_cm=max((row["root"]["translation"] for row in data["playback"]), key=lambda p: p[0]),
                  weights=fit_weights(data["playback"], rest, model["weights"], mapping))
    result.update(source_pose_mm=max(source_errors), playback_vs_posed=peaks(component_diffs), source=peaks(posed), playback=peaks(playing),
                  on_keys=peaks(anchors), end_mm=playing[-1]["root_mm"], peak_sample=playing[35],
                  samples=len(playing), skin_over_mm=sum(row["skin_mm"] > 1 for row in playing),
                  root_over_mm=sum(row["root_mm"] > 1 for row in playing),
                  worst_skin_frame=grid["start"]+max(range(81), key=lambda i: playing[i]["skin_mm"])/10)
    return result


def read(path):
    return json.loads(path.read_bytes())


def review(root, co):
    root = Path(root).resolve(strict=True)
    first, cold = root/"import", root/"cold"
    src = read(root/"source/export.json")
    require(src["ok"] and src["source_preserved"] and src["format"] == "FBX", "source check failed")
    a, b = [read(p/"done.json") for p in (first, cold)]
    require(a["project"] == b["project"] and a["engine"] == b["engine"] and a["pid"] != b["pid"],
            "expected independent UE processes")
    cases = ["gauge", "fps24", "half24", "fps30", "zero24", "dense24", "dense30", "at30", "halfAt30"]
    for folder, receipt in ((first, a), (cold, b)):
        require(receipt["cases"] == cases and folder.name == receipt["phase"] and
                receipt["pid"] == read(folder/"pid.json") and read(folder/"exit.json") == 0, "stage receipt")
    files = read(first/"files.json")
    require(files == read(cold/"files.json") and sum(k.endswith(".uasset") for k in files) == 25, "package inventory")
    results = {}
    for case in cases:
        key = {"at30": "fps24", "halfAt30": "half24"}.get(case, case)
        source = src["cases"][key]
        path = root/"source/assets"/(key+".fbx")
        old, current = [read(p/(case+".json")) for p in (first, cold)]
        require(identity(path) == source["file"] and old["sha256"] == current["sha256"] == source["file"]["sha256"],
                "FBX changed")
        require(current["names"] == old["names"] and all(
            name.startswith("/Game/BTExchange/"+case+"/") and
            name.split(".", 1)[0][6:]+".uasset" in files for name in old["names"].values()), "wrong asset")
        if case == "gauge":
            require(old == current, "static mesh changed")
            results[case] = gauge(source, current)
            continue
        expected_hz = 30 if key != case else source["sampling"]["sample_hz"]
        require(current["hz"] == old["hz"] == expected_hz and
                current["rig"]["asset"] == current["names"]["SkeletalMesh"] and
                current["rig"]["skeleton"] == current["names"]["Skeleton"], "import settings or asset")
        require(current["rig"] == old["rig"] and current["source"] == old["source"] and current["ready"],
                "SOURCE data changed after cold open")
        report = measure(source, current, results["gauge"]["axes"], co)
        report["file"] = file_samples(path, source["sampling"])
        results[case] = report
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder")
    parser.add_argument("unrealtools")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(args.unrealtools).resolve(strict=True)))
    from UnrealTools import coordinates
    print(json.dumps(review(args.folder, coordinates), indent=2, allow_nan=False))
