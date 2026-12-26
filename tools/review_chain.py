"""复核三骨链的相对旋转、末端和近键时钟。仅读取已完成的工厂样本。"""

import argparse
import json
from math import acos, dist, hypot
from pathlib import Path

if __package__:
    from . import run_adaptive_test as runner
else:
    import run_adaptive_test as runner


def axis_change(a, b):
    """两个非零局部旋转轴的无向夹角，四元数换号不影响读数。"""
    x, y = a[1:], b[1:]
    length = hypot(*x)*hypot(*y)
    if not length > 1e-10:
        raise ValueError("无法确定极小旋转的轴向")
    return acos(min(1., abs(sum(u*v for u, v in zip(x, y, strict=True)))/length))


def review(folder):
    def read(name):
        return json.loads((folder/name).read_bytes())

    receipt, export = read("receipt.json"), read("export.json")
    case = receipt["case"]
    if (case not in runner.hint_fixture.CHAIN_CASES or case != export["case"]
            or not export["restored"] or export["pid"] != receipt["processes"][0]):
        raise ValueError("需要 N 或 F 的独立三骨链复读记录")
    result = {}
    output = export["outputs"]["x8"]
    metrics = runner._helper("exchange_side_metrics")
    for name, (start, end) in runner.intervals.SPANS.items():
        data = read(f"read-x8-{name}-60/import.json")
        run = data["variants"]["owned"]
        if (data["pid"] not in receipt["processes"][1:] or not run["restored"]
                or data["case"] != case or data["name"] != name):
            raise ValueError("片段或接收进程不匹配")
        before = runner.base.cut(export["before"], start, end)
        source, times = runner._side_source(output, name, before, start, end, case)
        errors = metrics._errors(source, run, start, end, times)
        rows = {}
        for snap in (source["snapshot"], run["corrected"]["snapshot"]):
            if {b["name"]: b["parent"] for b in snap["bones"]} != dict(Root=None, Tip="Root", Side="Tip"):
                raise ValueError("骨链层级变化")
        src, dst = source["snapshot"], run["corrected"]["snapshot"]
        for x, y in zip(src["samples"], dst["samples"], strict=True):
            t = x["frame"]
            rows[t] = x, y

        def point(row, factor, bone="Side", key="tail"):
            return [v*factor for v in row["pose"][bone][key]]

        def tail(t):
            x, y = rows[t]
            return dist(point(x, src["scale"]), point(y, dst["scale"]))

        a, b = (4.25, 5.) if start == 1 else (15., 15.125)
        def relative(row):
            parent = row["pose"]["Tip"]["rotation"]
            return runner.local_metrics._product([parent[0], *(-v for v in parent[1:])],
                                                 row["pose"]["Side"]["rotation"])

        angle = axis_change(*(relative(rows[t][0]) for t in (a, b)))
        if angle <= 1e-4:
            raise ValueError("未观察到非共轴的源旋转")
        sampled = runner.hint_fixture.chain_audit(start)
        result[name] = dict(axis_change_rad=angle, side_tail_m=max(map(tail, times)),
                            near_count=len(sampled), near=metrics._stats(errors, sampled))
        if start == 1:
            continue
        # 用独立源场景网格的两个相邻时刻验证预检。无需从报告取时间或从残差反推。
        pair = [14.875+j/1048576 for j in (209, 210)]
        first, second = [rows[t] for t in pair]
        ticks = [rows[t][1]["evaluated_frame"] for t in pair]
        clock, = [c["corner_clock"] for c in output["plan"]["clips"] if c["name"] == name]
        if case == "N2_60":
            hit, = clock["collisions"]
            if ([hit["inside"], hit["outside"]] != pair or ticks != [hit["tick"]]*2
                    or first[1]["vertices"] != second[1]["vertices"] or not clock["distinct_clock"]):
                raise ValueError("预警与实际接收时钟、顶点不符")
        elif ticks != [2*t for t in pair] or clock["collisions"]:
            raise ValueError("整倍时钟仍有重合")
        source_gap = max(dist(a, b) for a, b in zip(first[0]["vertices"], second[0]["vertices"], strict=True))
        result[name]["pair"] = dict(times=pair, ticks=ticks, source_gap_m=source_gap*src["scale"],
                                    skin_m=[errors[t]["skin_m"] for t in pair],
                                    root_m=[errors[t]["root_m"] for t in pair], side_tail_m=list(map(tail, pair)))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(review(parser.parse_args().folder), indent=2, allow_nan=False))
