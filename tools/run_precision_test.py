"""用相同的八倍采样点，分别检查源路径损失、分量插值与帧号舍入。"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

if __package__:
    from . import run_rotation_test as rotation
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    import run_rotation_test as rotation
    from run_exchange_test import _helper, _stage, _SUFFIX, require


intervals, base = rotation.intervals, rotation.base
fixture = _helper("blender_precision")
source_metrics = _helper("exchange_precision_source")
clocks = _helper("exchange_precision_clock")
_VARIANTS = {"base": None, "2e-5": 2e-5}
_CLOCKS = {"match", "60"}


def _risks(plan, case):
    multi, ease = case in ("MULTI", "BOTH"), case in ("EASE", "BOTH")
    require(("MULTI_AXIS_EULER" in plan["warnings"]) == multi
            and ("NONLINEAR_INTERPOLATION" in plan["warnings"]) == ease, "源插值风险与样本不符")
    for clip in plan["clips"]:
        risk = clip["sampling_risk"]
        pose, shape = risk["pose"], risk["shape"]
        require(pose["multi_axis_count"] == int(multi) and not shape["multi_axis_count"]
                and pose["nonlinear_segments"] == (6 if multi else 4)*int(ease)
                and shape["nonlinear_segments"] == int(ease), "风险通道或计数不符")
        if multi:
            require(pose["euler"] == [dict(path='pose.bones["Tip"].rotation_euler', axes=[0, 1, 2])],
                    "多轴旋转路径错误")
        if ease:
            peak = clip["scene_range"][0]+5
            require(len(pose["examples"]) == 4 and len(shape["examples"]) == 1 and all(
                r["interpolation"] == "SINE" and r["scene_range"] == [peak, peak+.125]
                for r in pose["examples"]+shape["examples"]), "缓动区间未按场景时间报告")


def _measure(data, source, virtual, output, name, timing, start, end):
    """输入不变，仅改变校正时钟或插键。完整旋转和骨头到骨尾的方向分开验收。"""
    groups = data["clocks"]
    require(groups.keys() == _CLOCKS and groups["match"]["original_keys"] == groups["60"]["original_keys"],
            "两个时钟必须从同一导入开始")
    results = {}
    guard = groups["60"]["variants"]["base"]["plan"]["guard"]
    for clock, group in groups.items():
        runs = group["variants"]
        require(runs["base"]["plan"]["guard"] == guard, "复测现场发生变化")
        rows = rotation._compare(dict(data, **group), source, output, name, timing, start, end,
                                 clock=clock, tolerances=_VARIANTS)
        for label, row in rows.items():
            run = runs[label]
            received = base._active_view(dict(data, **run))
            actual = row["corrected"]
            samples = received["snapshot"]["samples"]
            full = source_metrics.compare_rotations(source, received)
            model = source_metrics.compare_rotations(virtual, received)
            # 用相同的静止顶点对应关系比较只保留八倍网格的虚拟源，避免将非匀速原路径归错端。
            baseline = rotation.metrics._variant._compare(virtual, received, start, end, ticks=rotation.metrics.TICKS)
            require(actual["mapping"] == baseline["mapping"] and baseline["time_max"] == actual["time_max"],
                    "对照改变了时刻或顶点对应")
            clock_check = clocks.clock_metrics(runs["base"]["keys"], run["keys"], samples, start, end,
                                               fps=actual["received_fps"])
            clock_check["neighborhood"] = clocks.key_neighborhood(runs["base"]["keys"], run["keys"], samples)
            row.update(clock=clock_check, rotation=full, rebuilt_rotation=model, rebuilt=baseline["all"])
            row["sampled_faithful"] &= full["on_grid"]["max"] <= actual["tolerance"]
            row["faithful"] &= full["all"]["max"] <= actual["tolerance"]
        results[clock] = rows
    return results


def verify(folder, src):
    """从源、原始导入和每组保持期间的读数重算。保真不通过的样本仍保留损耗。"""
    fps, removed = intervals._source(folder, src, grids={"x8": 8},
                                     validate=fixture.validate_source, cases=fixture.CASES)
    output = src["outputs"]["x8"]
    _risks(output["plan"], src["case"])
    readers = src["readers"]
    require(len(readers) == 2 and {r["name"] for r in readers} == intervals.SPANS.keys()
            and all((r["profile"], r["clock"]) == ("x8", "60") for r in readers), "独立片段复读记录不完整")
    pids, validation = [src["pid"]], {}
    for reader in readers:
        data = base._reader(folder, src, reader, output, fps)
        require(data["version"] == src["version"] and data["baseline"] == src["baseline"]
                and data["operator"] == output["plan"]["receiver"]["name"], "复读入口或构建不符")
        pids.append(data["pid"])
        name = reader["name"]
        start, end = intervals.SPANS[name]
        original = base.cut(src["before"], start, end)
        timing = base._timing(data["timing"], src["format"], start, end, fps, 8)
        initial = rotation.metrics.rotation_metrics(original, data["initial"], start, end)
        require(initial["time_max"] < 1e-7, "导入时刻未按绝对秒对齐")
        virtual, source = source_metrics.source_metrics(original, start, end)
        require(all(not peak["violations"] for peak in source["on_grid"]["peaks"].values()),
                "虚拟源无法在原采样点重现动作")
        results = _measure(data, original, virtual, output, name, timing, start, end)
        validation[name] = dict(initial=initial, timing=timing, source=source, clocks=results)
    return dict(format=src["format"], case=src["case"], build=src["build"], processes=pids,
                validation=validation, removed=removed)


def compare_pair(linear, eased):
    """对照同格式、同轴设置的两个已完成实验。精确比较原网格、实际导入键和最终读数。"""
    folders = (linear, eased)
    a, b = (json.loads((f/"export.json").read_bytes()) for f in folders)
    require(a["format"] == b["format"] and a["build"] == b["build"] and
            (a["case"], b["case"]) in (("CONTROL", "EASE"), ("MULTI", "BOTH"))
            and all(r["ok"] and r["restored"] for r in (a, b)), "需要同构建、同格式的线性和缓动样本")
    first, second = (r["before"]["snapshot"]["samples"] for r in (a, b))
    changes = [x["frame"] for x, y in zip(first, second, strict=True) if x != y]
    require(len(first) == 4609 and first[::32] == second[::32] and changes and all(
        6 < t < 6.125 or 16 < t < 16.125 for t in changes), "源样本未隔离插值差异")
    clips = {}
    for name in intervals.SPANS:
        path = "read-x8-"+name+"-60/import.json"
        left, right = (json.loads((f/path).read_bytes()) for f in folders)
        require(all(r["ok"] and r["name"] == name and r["build"] == a["build"]
                    and r["format"] == a["format"] for r in (left, right)), "对照的导入记录不匹配")
        clips[name] = dict(same_import=left["initial"]["snapshot"]["samples"] == right["initial"]["snapshot"]["samples"],
                           same_keys=all(left["clocks"][c]["original_keys"] == right["clocks"][c]["original_keys"]
                                         for c in _CLOCKS),
                           same_corrected=all(left["clocks"][c]["variants"][v]["corrected"]["snapshot"]["samples"] ==
                                              right["clocks"][c]["variants"][v]["corrected"]["snapshot"]["samples"]
                                              for c in _CLOCKS for v in _VARIANTS))
    return dict(changed_times=len(changes), clips=clips)


def probe(blender, folder, *, timeout=240):
    """在已完成的 GLB BOTH 运行目录内附加一次独立、无绑定的曲线求值实验。"""
    probe_test = _helper("blender_precision_probe")
    root = folder.resolve(strict=True)
    exe = blender.resolve(strict=True)
    src = json.loads((root/"export.json").read_bytes())
    require(src["format"] == "GLB" and src["case"] == "BOTH" and src["ok"] and src["restored"],
            "需要 GLB 多轴缓动样本")
    inputs = probe_test.inputs(root)
    out = root/"curve-probe"
    out.mkdir()
    (out/"assets").mkdir()
    base._write(out/"expected.json", inputs)
    data, ms = _stage(exe, out, "import", "GLB", 1, timeout, variant="CURVE_PROBE")
    require(data["build"] == src["build"] and data["baseline"] == src["baseline"], "曲线探测环境不符")
    result = dict(pid=data["pid"], elapsed_ms=ms, clips=probe_test.verify(root, out))
    base._write(out/"receipt.json", result)
    return result


def run(blender, output, fmt, case, *, timeout=1200):
    if (fmt not in _SUFFIX or case not in fixture.CASES or type(timeout) is not int
            or not 1 <= timeout <= 3600):
        raise ValueError("格式、样本或超时无效")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    base._write(root/"start.json", dict(utc=started, fmt=fmt, case=case))
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="PRECISION:"+case)
    base._write(root/"elapsed.json", dict(ms=ms))
    result = dict(verify(root, src), started_utc=started, elapsed_ms=ms)
    base._write(root/"receipt.json", result)
    return result


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=_SUFFIX, required=True)
    parser.add_argument("--case", choices=fixture.CASES, required=True)
    args = parser.parse_args()
    result = run(args.blender, args.output, args.format, args.case)
    print(json.dumps({name: {clock: {k: dict(faithful=v["faithful"], angle=v["rotation"]["all"]["max"],
                                              skin=v["corrected"]["all"]["skin_max"]) for k, v in rows.items()}
                             for clock, rows in group["clocks"].items()}
                      for name, group in result["validation"].items()}))
