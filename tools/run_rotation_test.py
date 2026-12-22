"""八倍交换的旋转补偿对照。对每次独立导入反复试写、复读、恢复。"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

if __package__:
    from . import run_interval_test as intervals
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    import run_interval_test as intervals
    from run_exchange_test import _helper, _stage, _SUFFIX, require


base = intervals.base
metrics = _helper("exchange_rotation_metrics")
verify_keys = _helper("exchange_rotation_keys").verify_keys


def _settings(run, reference, tolerance):
    plan, original = run["plan"], reference["plan"]
    opts, timing = plan["request"].copy(), plan["timing"].copy()
    rotation = timing.pop("rotation", None)
    if tolerance is None:
        require(rotation is None and "rotation_tolerance" not in opts, "未关闭旋转加密")
    else:
        require(opts.pop("rotation_tolerance") == rotation["tolerance"] == tolerance and
                opts.pop("rotation_max_depth") == rotation["max_depth"] == 3 and
                opts.pop("rotation_max_keys") == rotation["max_keys"] == 4096,
                "预检容限或预算不符")
        require(0 <= rotation["after_rad"] <= min(rotation["before_rad"], tolerance)
                and rotation["depth"] <= 3 and rotation["bones"] == 3
                and rotation["changed_bones"] == int(bool(rotation["inserted"]))
                and (not rotation["inserted"] or run.get("guards_copy")), "旋转估计或新键保护不符")
    require(dict(plan, request=opts, timing=timing) == original, "各档校正必须从同一接收状态开始")
    return rotation


def _compare(data, source, output, name, timing, start, end, *, clock="60", tolerances=metrics.TOLERANCES):
    variants = data["variants"]
    require(variants.keys() == tolerances.keys() and
            data["blocked"] == ["ROTATION_BUDGET", "ROTATION_DEPTH", "STALE_PLAN"], "缺少对照或拒绝记录")
    reference = variants["base"]
    samples = reference["corrected"]["snapshot"]["samples"]
    results = {}
    for label, tolerance in tolerances.items():
        run = variants[label]
        rotation = _settings(run, reference, tolerance)
        keys = verify_keys(data["original_keys"], reference["keys"], run["keys"], run["plan"]["timing"])
        actual = base._corrected(dict(data, **run), source, output, name, clock, start, end,
                                 subdivisions=8, compare=metrics.rotation_metrics)
        current = run["corrected"]["snapshot"]["samples"]
        require(all((x["root"], x["shape"]) == (y["root"], y["shape"])
                    for x, y in zip(samples, current, strict=True)), "旋转调整改变了根运动或形态系数")
        # 固定的整段验收阈值和本档的世界方向对照分别记录。允许如实报告未通过的样本。
        meets = None if tolerance is None else actual["all"]["direction_max"] <= tolerance
        results[label] = dict(keys=keys, model=rotation, corrected=actual, direction_within_tolerance=meets,
                              restored=True, **intervals._status(timing, actual))
    return results


def verify(folder, src):
    """在普通 Python 中重算源运动、WXYZ 插键、片段时钟及各档姿势误差。"""
    source_check = {}

    def validate(case, snapshot):
        source_check.update(metrics.validate_source(case, snapshot))

    fps, removed = intervals._source(folder, src, grids={"x8": 8}, validate=validate)
    output = src["outputs"]["x8"]
    readers = src["readers"]
    require(len(readers) == 2 and {r["name"] for r in readers} == intervals.SPANS.keys()
            and all((r["profile"], r["clock"]) == ("x8", "60") for r in readers), "两段复读记录不完整")
    pids, validation = [src["pid"]], {}
    for reader in readers:
        data = base._reader(folder, src, reader, output, fps)
        require(data["version"] == src["version"] and data["baseline"] == src["baseline"]
                and data["operator"] == output["plan"]["receiver"]["name"], "宿主或复读入口不一致")
        pids.append(data["pid"])
        name = reader["name"]
        start, end = intervals.SPANS[name]
        source = base.cut(src["before"], start, end)
        timing = base._timing(data["timing"], src["format"], start, end, fps, 8)
        initial = metrics.rotation_metrics(source, data["initial"], start, end)
        require(initial["time_max"] < 1e-7, "导入时刻未按绝对秒对齐")
        rows = _compare(data, source, output, name, timing, start, end)
        validation[name] = dict(initial=initial, timing=timing, variants=rows)
    return dict(format=src["format"], case=src["case"], build=src["build"], processes=pids,
                validation=validation, source_check=source_check, removed=removed)


def run(blender, output, fmt, case, *, timeout=1200):
    if (fmt not in _SUFFIX or case not in intervals.fixture.CASES or type(timeout) is not int
            or not 1 <= timeout <= 3600):
        raise ValueError("格式、样本或超时无效")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    base._write(root/"start.json", dict(utc=started, fmt=fmt, case=case))
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="ROTATION:"+case)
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
    parser.add_argument("--case", choices=intervals.fixture.CASES, required=True)
    args = parser.parse_args()
    result = run(args.blender, args.output, args.format, args.case)
    print(json.dumps({name: {label: dict(inserted=r["keys"]["inserted"], faithful=r["faithful"],
                                         direction_within_tolerance=r["direction_within_tolerance"])
                              for label, r in runs["variants"].items()}
                      for name, runs in result["validation"].items()}))
