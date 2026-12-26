"""在相同绝对秒数上复读四档采样，分开报告采样点通过与键间损耗。"""

import argparse
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
import json
from math import dist, isclose, radians, sin
from pathlib import Path
import sys

if __package__:
    from . import run_fidelity_test as base
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    import run_fidelity_test as base
    from run_exchange_test import _helper, _stage, _SUFFIX, require


fixture = _helper("blender_interval_axes")
metrics = _helper("exchange_interval_metrics")
GRIDS = {"x1": 1, "x2": 2, "x4": 4, "x8": 8}
SPANS = {"First": (1, 9), "Return": (11, 19)}


def _check_clip(output, fmt, clip, original, n, *, reverse=False, reverse_scale=2):
    name = original["name"]
    start, end = SPANS[name]
    plan = output["plan"]
    require(all(clip[k] == original[k] for k in ("name", "kind", "action", "slot", "action_range", "scene_range"))
            and clip["scene_range"] == [start, end]
            and clip["action_range"] == ([1+(end-start)/reverse_scale, 1] if reverse and name == "Return" else [1, 9])
            and clip["kind"] == ("ACTIVE" if name == "First" else "NLA")
            and clip["file_range"] == [start*n, end*n] and clip["sample_count"] == 8*n+1
            and clip["seconds"] == [t/plan["review"]["fps_effective"] for t in (start, end)],
            "片段来源、范围或秒数不符")
    # 四个动态骨架通道和一个形态通道，每条新增一个窄峰及右侧四分之一帧保护键。
    count = 2 if reverse else {1: 3, 2: 3, 4: 1, 8: 0}[n]
    grid = clip["off_grid"]
    require(grid["pose"]["count"] == 4*count and grid["shape"]["count"] == count
            and ("CLIP_KEYS_OFF_GRID" in plan["warnings"]) == bool(count), "脱离网格的原键数量不符")
    record = output["handoffs"][name]
    meta = record["meta"]
    hashes = {k: v["sha256"] for k, v in base._files(output, name).items()}
    require(record["digest"] == base._digest(meta) and hashes and hashes == meta["files"]
            and (meta["name"], meta["format"], meta["start"], meta["end"], meta["subdivisions"])
            == (name, fmt, start, end, n) and all(meta[k] == v for k, v in plan["reference"].items())
            and all(meta[k] == plan["review"][k] for k in ("fps", "fps_base")), "交接记录错误")


def _source(folder, src, *, grids=GRIDS, validate=fixture.validate_source, cases=fixture.CASES, reverse=False,
            reverse_scale=2):
    fmt, outputs = src["format"], src["outputs"]
    require(src["ok"] and src["mode"] == "export" and src["restored"] and src["build"]
            and fmt in _SUFFIX and src["case"] in cases and outputs.keys() == grids.keys()
            and src["source"]["sha256"] == sha256(base.png()).hexdigest(), "源样本或恢复不符")
    snap = src["before"]["snapshot"]
    validate(src["case"], snap)
    fps = snap["fps"]/snap["fps_base"]
    first = outputs[next(iter(grids))]["plan"]
    require([c["name"] for c in first["clips"]] == list(SPANS)
            and first["clips"][0]["action"] != first["clips"][1]["action"]
            and first["guard"] and first["review"]["fps_effective"] == fps, "源动作或时钟不符")
    ref = first["reference"]
    chain = src["case"] in ("N2_60", "F2_60")
    require(ref["parents"] == {b["name"]: b["parent"] for b in snap["bones"]}
            == {"Root": None, "Tip": "Root", "Side": "Tip" if chain else "Root"}
            and set(ref["tails"]) == set(ref["lengths"]) == ({"Side"} if chain else {"Tip", "Side"})
            and ref["shape_animated"],
            "静止层级或叶骨不符")
    for bone in snap["bones"]:
        for key in ("head", "tail") if bone["name"] in ref["tails"] else ("head",):
            point = [v*snap["scale"] for v in bone[key]]
            require(dist(ref[key+"s"][bone["name"]], point) < 1e-8, "记录的源静止端点不符")
    for name in (*grids, "BT_Color.png"):
        path = folder/name
        require(not path.exists() and not path.is_symlink(), "源图或导出文件未清理")
    removed = []
    for profile, n in grids.items():
        output = outputs[profile]
        plan, clean = output["plan"], output["cleanup"]
        require(plan["format"] == fmt and not plan["blockers"] and plan["subdivisions"] == n
                and all(plan[k] == first[k] for k in ("guard", "reference", "receiver", "review"))
                and output["handoffs"].keys() == SPANS.keys(), "各倍率的源、参考轴向或接收参数不符")
        require(clean["restored"] and clean["removed"] == sorted(output["files"]) and
                all(k.startswith(("First/", "Return/")) and v["size"] > 0 and len(v["sha256"]) == 64
                    for k, v in output["files"].items()), "文件清单或回收异常")
        removed.extend(profile+"/"+k for k in clean["removed"])
        for clip, original in zip(plan["clips"], first["clips"], strict=True):
            _check_clip(output, fmt, clip, original, n, reverse=reverse, reverse_scale=reverse_scale)
    return fps, sorted(removed)


def _check_axes(data, initial, corrected):
    """用实测世界端点独立核准轴角与长度投影，另核对真实等长转向副本。"""
    axes = data["plan"]["leaf"]["axes"]
    probe = data["axis_probe"]
    details = probe["details"]
    tol = axes["tolerance_m"]
    require(set(axes["bones"]) == {"Tip", "Side"} and tol == 2e-5, "缺少叶骨轴向")
    for name, row in axes["bones"].items():
        before = initial["rest"][name]
        after = corrected["rest"][name]
        require(isclose(row["angle_rad"], before["direction_error"], abs_tol=1e-8)
                and isclose(row["tail_error_m"], before["tail_error"], abs_tol=1e-8)
                and row["projected_error_m"] <= tol and after["tail_error"] <= tol
                and abs(row["projected_error_m"]-after["tail_error"]) < 1e-7,
                "静止轴向或沿轴校正后的实测端点不符")
    for key in ("angle_rad", "tail_error_m", "projected_error_m"):
        maximum = axes["maxima"][key]
        require(maximum["value"] == axes["bones"][maximum["bone"]][key]
                == max(row[key] for row in axes["bones"].values()), "最大轴向误差不符")
    tip = initial["rest"]["Tip"]
    require(probe["restored"] and probe["code"] == "CLIP_RIG" and details["bone"] == "Tip"
            and details["tolerance_m"] == tol and details["projected_error_m"] > tol
            and abs(probe["rotation_rad"]-radians(15)) < 1e-8
            and abs(details["angle_rad"]-probe["rotation_rad"]) < 2e-5
            and all(abs(probe[k]-tip["received_length"]) < 1e-7 for k in ("before_length_m", "after_length_m"))
            and abs(details["projected_error_m"]-2*tip["source_length"]*sin(radians(7.5))) < 1e-7,
            "未确认等长转动、方向拒绝或副本恢复")
    return axes


def _status(timing, metrics):
    # 刻意设置不同的接收帧率。静止数据、绑定、时间和文件错误对两种判定都有效。
    issues = set(metrics["issues"])-{"FPS"}
    shared = not timing["issues"] and all(i.startswith("MOTION_") for i in issues)
    sampled = shared and all(v["count"] and not v["violations"] for v in metrics["on_grid"]["peaks"].values())
    return dict(sampled_faithful=sampled, faithful=sampled and not issues)


def verify(folder, src):
    """离线从源、独立复读与清理记录重算指标。损耗组也返回结果，查看两种通过标志。"""
    fps, removed = _source(folder, src)
    expected = {(name, profile, "60") for name in SPANS for profile in GRIDS}
    require(len(src["readers"]) == len(expected) and
            {(r["name"], r["profile"], r["clock"]) for r in src["readers"]} == expected, "复读组不完整")
    pids, validation = [src["pid"]], {}
    for reader in src["readers"]:
        name, profile = reader["name"], reader["profile"]
        n = GRIDS[profile]
        start, end = SPANS[name]
        output = src["outputs"][profile]
        data = base._reader(folder, src, reader, output, fps)
        require(data["version"] == src["version"] and data["baseline"] == src["baseline"]
                and data["operator"] == output["plan"]["receiver"]["name"], "宿主或复读入口不一致")
        pids.append(data["pid"])
        timing = base._timing(data["timing"], src["format"], start, end, fps, n)
        source = base.cut(src["before"], start, end)
        initial = metrics.interval_metrics(source, data["initial"], start, end, n)
        require(initial["time_max"] < 1e-7, "初始绝对秒不符")
        corrected = base._corrected(data, source, output, name, "60", start, end, subdivisions=n,
                                    compare=partial(metrics.interval_metrics, n=n))
        axes = _check_axes(data, initial, corrected)
        result = dict(initial=initial, corrected=corrected, timing=timing, axes=axes,
                      axis_probe=data["axis_probe"], **_status(timing, corrected))
        if n == 8:
            result["rotation_models"] = metrics.rotation_models(source, data["corrected"], start, end)
        validation.setdefault(profile, {})[name] = result
    return dict(format=src["format"], case=src["case"], build=src["build"], processes=pids,
                validation=validation, removed=removed)


def run(blender, output, fmt, case, *, timeout=1200):
    if (fmt not in _SUFFIX or case not in fixture.CASES or type(timeout) is not int or not 1 <= timeout <= 3600):
        raise ValueError("格式、样本或超时无效")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    base._write(root/"start.json", dict(utc=started, fmt=fmt, case=case))
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="INTERVAL:"+case)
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
    print(json.dumps({grid: {name: {k: row[k] for k in ("sampled_faithful", "faithful")}
                              for name, row in rows.items()} for grid, rows in result["validation"].items()}))
