"""独立后台验证像素边距、固定岛、许可对、同岛折叠和排布恢复。"""

from copy import deepcopy
from itertools import combinations
import json
import os
from pathlib import Path
import sys


def request(ids, size, p):
    pairs = [[[ids[0], i], [ids[1], i]] for i in (1, 2)]
    return success(bt.plan_uv_pack(object_uids=ids, layer="Offset", image_size=size, margin_px=p,
                                   allow_pairs=pairs, timeout=60))


def measured(ids, size):
    """直接量取本样例中每个四角岛在目标图像内的边距，独立核对报告。"""
    width, height = size
    boxes = {}
    for uid in ids:
        points = fixture.layers(fixture.target(uid).data)["Offset"]
        check(points[4:] == fixture.OFFSET[4:], "protected UV changed")
        for island in range(3):
            u, v = zip(*points[4*island:4*island+4])
            boxes[uid, island] = min(u)*width, min(v)*height, max(u)*width, max(v)*height
    border = min(min(x, y, width-z, height-w) for x, y, z, w in boxes.values())
    gaps = []
    for first, second in combinations(boxes, 2):
        if first[1] == second[1] and first[1] in (1, 2):
            continue
        a, b, c, d = boxes[first]
        x, y, z, w = boxes[second]
        gaps.append(max(0., a-z, b-w, x-c, y-d))
    return border, min(gaps)


def run_case(ids, baseline, size, p):
    raw = request(ids, size, p)
    check(raw["ready"] and not raw["pixel_after"]["conflict_total"] and raw["pixel_before"]["conflict_total"]
          and raw["self_before"]["total"] == raw["self_after"]["total"] == 0, raw)
    check(raw["border_uv"] == [p/n for n in size] and raw["gap_uv"] == [2*p/n for n in size], raw)
    edited = deepcopy(raw)
    edited["pixel_after"]["min_gap_px"] += 1
    failure(bt.model(plan=edited, timeout=60), "STALE_PLAN")
    preview = success(bt.model(plan=raw, timeout=60))
    check(preview["restored"] and fixture.state() == baseline, "preview")
    kept = success(bt.model(plan=json.loads(json.dumps(raw)), keep=True, timeout=60))
    try:
        border, gap = measured(ids, size)
        verified = kept["pixel_after"]
        check(verified["min_border_px"] == border >= p and verified["min_gap_px"] == gap >= 2*p, verified)
        check(kept["after"]["allowed"] == 2 and not kept["after"]["unexpected"], kept["after"])
        check(request(ids, size, p)["status"] == "NO_CHANGE", "repeat")
        result = dict(image_size=size, margin_px=p, min_border_px=border, min_gap_px=gap, scale=raw["scale"])
    finally:
        check(success(bt.restore_model(token=kept["recovery"], timeout=60))["restored"], "restore")
    check(fixture.state() == baseline, "changed protected data")
    return result


def exercise(ids, other):
    baseline, dirty = fixture.state(), bpy.data.is_dirty
    for size, p, kind in (([32, 64], 2, "GAP"), ([128, 16], 3, "BORDER")):
        blocked = request(ids, size, p)
        check(not blocked["ready"] and "PROTECTED_MARGIN" in blocked["blockers"]
              and blocked["pixel_before"]["conflicts"][0]["kind"] == kind
              and blocked["pixel_before"]["conflicts"][0]["protected"], blocked)
        failure(bt.model(plan=blocked, timeout=60), "REPAIR_BLOCKED")
    check(baseline == fixture.state() and dirty == bpy.data.is_dirty, "preflight side effects")
    cases = [run_case(ids, baseline, size, p)
             for size, p in (([64, 32], 2), ([64, 128], 2), ([128, 64], 3), ([128, 32], 4))]
    mesh = fixture.target(other).data
    uv = mesh.uv_layers["Base"].uv
    # 第二面翻回第一面所占区域，共边两侧 UV 端点仍相同。
    for i in (5, 6):
        uv[i].vector.x = 0
    mesh.update()
    bpy.context.view_layer.update()
    kwargs = dict(object_uids=[ids[0], other], layer="Base", image_size=[64, 32], margin_px=0)
    blocked = success(bt.plan_uv_pack(**kwargs, timeout=60))
    check("SELF_OVERLAP" in blocked["blockers"] and blocked["self_before"]["known_total"] >= 1
          and blocked["self_before"]["items"][0]["uid"] == other, blocked)
    failure(bt.model(plan=blocked, timeout=60), "REPAIR_BLOCKED")
    uv[5].vector = uv[4].vector
    mesh.update()
    bpy.context.view_layer.update()
    incomplete = success(bt.plan_uv_pack(**kwargs, timeout=60))
    check(not incomplete["ready"] and not incomplete["self_before"]["complete"]
          and incomplete["self_before"]["total"] is None, incomplete)
    return dict(cases=cases, protected_gap_blocked=True, protected_border_blocked=True,
                self_blocked=True, incomplete_blocked=True, preview_restored=True)


def run(root):
    fixture.OFFSET = (box(.0625, .0625, .875, .875) + box(.3125, .125, .1875, .125)
                      + box(.125, .125, .125, .125))
    path = root / "baseline.blend"
    uid, peer, _, other = fixture.build(path)
    fingerprint = digest(path)
    names = [fixture.target(i).name for i in (uid, peer, other)]
    try:
        result = exercise([uid, peer], other)
    finally:
        check(digest(path) == fingerprint and bpy.ops.wm.open_mainfile.poll(), "unsafe reload")
        check(bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False) == {"FINISHED"}, "load")
    a, b, control = [bpy.context.view_layer.objects[name] for name in names]
    check(a.data == b.data and fixture.layers(a.data)["Offset"] == fixture.OFFSET
          and fixture.layers(control.data)["Base"] == fixture.BASE and digest(path) == fingerprint, "reload")
    result.update(pid=os.getpid(), version=bpy.app.version_string, build=bpy.app.build_hash.decode(),
                  restored=True, reopened=True, baseline=fingerprint)
    with (root/"receipt.json").open("x", encoding="utf8") as f:
        json.dump(result, f, allow_nan=False, indent=2)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    import bpy

    sys.dont_write_bytecode = True
    tests = Path(__file__).resolve().parent
    sys.path[:0] = [str(tests), str(tests.parent)]
    import BlenderTools as bt
    from blender_phase_one import check, destination, digest, failure, snapshot, success
    from blender_uv_pack import box
    import blender_uv as fixture

    fixture.bpy, fixture.check, fixture.snapshot = bpy, check, snapshot
    run(destination(__file__))
