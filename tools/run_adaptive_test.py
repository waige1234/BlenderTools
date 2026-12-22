"""在同一份八倍交换文件上比较基准与四档源端补采。独立复核未参加选点的键间时刻。"""

import argparse
from datetime import datetime, timezone
import json
from math import dist
from pathlib import Path
import sys

if __package__:
    from . import run_precision_test as precision
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    import run_precision_test as precision
    from run_exchange_test import _helper, _stage, _SUFFIX, require


rotation = precision.rotation
intervals, base, fixture = precision.intervals, precision.base, precision.fixture
profiles = _helper("blender_adaptive").PROFILES
verify_keys = _helper("exchange_adaptive_keys").verify
source_metrics = precision.source_metrics


def _readings(src, dst, start, end):
    size = 1+(end-start)*256
    subsets = dict(on_grid=range(0, size, 32), probes=range(0, size, 2), held_out=range(1, size, 2))
    result = rotation.metrics._variant._compare(src, dst, start, end, ticks=256, subsets=subsets)
    frames = []
    for x, y in zip(src["snapshot"]["samples"], dst["snapshot"]["samples"], strict=True):
        errors = []
        for name in ("Root", "Tip", "Side"):
            a, b = (source_metrics._quat(row["pose"][name]) for row in (x, y))
            _, angle = source_metrics._arc(a, b)
            errors.append((name, 2*angle, x["frame"], y["received_frame"]))
        frames.append(errors)
    for group, indices in dict(all=range(size), **subsets).items():
        result[group]["rotation"] = rotation.metrics._variant._stats(r for i in indices for r in frames[i])
    return result


def _within(row, limits):
    return (row["rotation"]["max"] <= limits["angle_rad"] and row["shape_max"] <= limits["shape"]
            and max(row["root_max"], row["tail_max"]) <= limits["position_m"]
            and row["skin_max"] <= limits["skin_m"])


def _samples(handoff, expected, stats, options, source):
    meta = handoff["meta"].copy()
    adaptive = meta.pop("adaptive")
    require(base._digest(handoff["meta"]) == handoff["digest"] and meta == expected["meta"]
            and adaptive["root"] == "Root" and adaptive["shape"] is True and adaptive["stride"] == 16
            and adaptive["options"] == options and stats == adaptive["stats"]
            and stats["baseline"] == 65 and stats["probes"] == 1025
            and sum(stats["triggers"].values()) == stats["inserted"] == len(adaptive["samples"])
            and stats["inserted"] <= options["max_keys"]
            and all(0 <= stats["after"][key] <= options[key] for key in stats["before"])
            and max(stats["model"].values()) < 1e-6, "源补采交接、模型或预算不符")
    original = {row["frame"]: row for row in source["samples"][::2]}
    for sample in adaptive["samples"]:
        row = original[sample["frame"]]
        position = [x*source["scale"] for x in row["root"]]
        require(dist(sample["root"], position) < 1e-8 and sample["shape"] == row["shape"],
                "交接与实测根位置或形态系数不同")
        for name in ("Tip", "Side"):
            a = source_metrics._quat(dict(rotation=sample["rotations"][name]))
            b = source_metrics._quat(row["pose"][name])
            require(2*source_metrics._arc(a, b)[1] < 1e-6, "交接与实测世界旋转不同")


def _measure(data, source, output, inputs, name, timing, start, end):
    runs, results = data["variants"], {}
    require(output["plan"]["adaptive"] == profiles and output["blocked"] == "SOURCE_BUDGET"
            and runs.keys() == profiles.keys() | {"base"}
            and data["blocked"] == ["INVALID_ARGUMENT", "INVALID_HANDOFF", "STALE_PLAN"]
            and inputs["adaptive_handoffs"] == {k: output["adaptive_handoffs"][k][name] for k in profiles},
            "补采档位、交接输入或保护用例不符")
    original, control = data["original_keys"], runs["base"]
    for label, run in runs.items():
        handoffs, stats = output["handoffs"], None
        if label == "base":
            keys = rotation.verify_keys(original, run["keys"], run["keys"], run["plan"]["timing"])
        else:
            handoffs = output["adaptive_handoffs"][label]
            stats = output["adaptive"][label][name]
            _samples(handoffs[name], output["handoffs"][name], stats, profiles[label], source["snapshot"])
            keys = verify_keys(original, control, run, handoffs[name])
            require(not keys["inserted"] or run.get("guards_copy"), "未验证新增键冲突")
        actual = base._corrected(dict(data, **run), source, dict(output, handoffs=handoffs),
                                 name, "60", start, end, subdivisions=8, compare=_readings)
        status = intervals._status(timing, actual)
        status["sampled_faithful"] &= actual["on_grid"]["rotation"]["max"] <= actual["tolerance"]
        status["faithful"] &= actual["all"]["rotation"]["max"] <= actual["tolerance"]
        within = {k: _within(actual[k], profiles[label]) if stats else None for k in ("all", "probes", "held_out")}
        results[label] = dict(keys=keys, model=stats, corrected=actual, within=within, restored=True, **status)
    return results


def verify(folder, src):
    """从源、原始导入和每组保持期间的读数重算。保真不通过的样本仍保留损耗。"""
    fps, removed = intervals._source(folder, src, grids={"x8": 8},
                                     validate=fixture.validate_source, cases=fixture.CASES)
    output = src["outputs"]["x8"]
    precision._risks(output["plan"], src["case"])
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
        inputs = json.loads((folder/("read-x8-"+name+"-60")/"expected.json").read_bytes())
        results = _measure(data, original, output, inputs, name, timing, start, end)
        validation[name] = dict(initial=initial, timing=timing, variants=results)
    return dict(format=src["format"], case=src["case"], build=src["build"], processes=pids,
                validation=validation, removed=removed)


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
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="ADAPTIVE:"+case)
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
    print(json.dumps({name: {k: dict(inserted=v["keys"]["inserted"], held_out=v["within"]["held_out"],
                                     skin=v["corrected"]["all"]["skin_max"]) for k, v in group["variants"].items()}
                      for name, group in result["validation"].items()}))
