"""一个工厂样例一组回执。实际交换损耗单列，不把子进程退出成功当成数值一致。"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

if __package__:
    from .run_clip_exchange_test import cut
    from .run_dependency_test import _write, png
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    from run_clip_exchange_test import cut
    from run_dependency_test import _write, png
    from run_exchange_test import _helper, _stage, _SUFFIX, require


variants = _helper("blender_clip_variants")
measure = _helper("exchange_variant_metrics").variant_metrics


def _plan(src):
    case, plan = src["case"], src["plan"]
    review = plan["review"]
    fps, base = variants.rate(case)
    require(not plan["blockers"] and len(plan["clips"]) == 2 and
            plan["format"] == src["format"] and plan["guard"], "源方案异常")
    require(fps == review["fps"] and abs(review["fps_base"]-base) < 1e-7 and
            abs(review["fps_effective"]-fps/base) < 2e-5, "源帧率不符")
    combined = case == "COMBINED"
    require(review["branch_count"] == int(combined or case == "BRANCH") and
            review["offset_root_count"] == int(combined or case == "OFFSET") and
            review["unequal_pairs"] == (2 if combined else int(case in ("BRANCH", "LENGTH"))),
            "源骨架风险不符")
    for code, cases in (("CHECK_BONE_TAILS", ("BRANCH", "LENGTH")), ("CHECK_ROOT_OFFSET", ("OFFSET",)),
                        ("CHECK_RECEIVER_FPS", ("RATE",)), ("CLIP_KEYS_OFF_GRID", ("PEAK",))):
        require((code in plan["warnings"]) == (combined or case in cases), ("警告不符", code))
    for c, (name, kind, start) in zip(plan["clips"], (("First", "ACTIVE", 1), ("Return", "NLA", 11))):
        require((c["name"], c["kind"], c["scene_range"], c["action_range"]) ==
                (name, kind, [start, start+8], [1, 9]), "片段来源不符")
        for channel, count in (("pose", 4), ("shape", 1)):
            keys = c["off_grid"][channel]
            expected = count if combined or case == "PEAK" else 0
            require(keys["count"] == len(keys["examples"]) == expected and
                    all(k["scene_frame"] == (4.25 if start == 1 else 14.75) for k in keys["examples"]),
                    "子帧键预检错误")
    require(plan["clips"][0]["action"] != plan["clips"][1]["action"], "两个片段引用相同动作")


def verify(folder, src):
    case, fmt = src["case"], src["format"]
    require(src["ok"] and src["mode"] == "export" and src["restored"] and src["cleanup"]["restored"] and
            src["cleanup"]["removed"] == sorted(src["files"]) and
            src["source"]["sha256"] == sha256(png()).hexdigest(), "恢复或源图不符")
    for path in (folder/"output", folder/"BT_Color.png"):
        require(not path.exists() and not path.is_symlink(), "未清理样本资源")
    _plan(src)
    pids, validation = [src["pid"]], {}
    clocks = ("match", "default") if case == "RATE" else ("match",)
    expected = {(c["name"], clock) for c in src["plan"]["clips"] for clock in clocks}
    require(len(src["readers"]) == len(expected) and
            {(r["name"], r["clock"]) for r in src["readers"]} == expected, "缺少独立读数")
    for reader in src["readers"]:
        name, clock = reader["name"], reader["clock"]
        clip, = [c for c in src["plan"]["clips"] if c["name"] == name]
        start, end = clip["scene_range"]
        source = cut(src["before"], start, end)
        directory = folder/("read-"+name+"-"+clock)
        data = json.loads((directory/"import.json").read_bytes())
        inputs = json.loads((directory/"expected.json").read_bytes())
        manifest = {k.split("/", 1)[1]: v for k, v in src["files"].items() if k.startswith(name+"/")}
        requested = variants.rate(case) if clock == "match" else (24, 1.)
        require(tuple(data["import_rate"]) == requested and manifest and manifest == data["files"] == inputs["files"] and
                src["plan"]["receiver"]["options"] == inputs["options"] == data["options"] and
                inputs["fps"] == src["plan"]["review"]["fps_effective"], "复读输入不符")
        require(data["ok"] and data["mode"] == "import" and data["build"] == src["build"] and
                (data["format"], data["case"], data["clip"], data["clock"]) == (fmt, case, name, clock)
                and data["pid"] == reader["pid"] and data["pid"] != src["pid"], "复读身份不符")
        pids.append(reader["pid"])
        timing = data["timing"]
        require(timing["container"] == fmt and timing["source_fps"] == inputs["fps"] and
                timing["channels"] and timing["animations"] == timing["morph"] == 1, "未记录片段时间")
        same_frame = measure(source, data, start, end)
        require(("seconds" in data) == (abs(same_frame["received_fps"]/inputs["fps"]-1) > 1e-10),
                "时间对照缺失")
        row = dict(timing={k: timing[k] for k in ("fps", "timecode_fps", "first_frame", "last_frame",
                                                 "max_error_frames", "issues", "unverified")},
                   frame=same_frame)
        if "seconds" in data:
            row["seconds"] = measure(source, dict(data, snapshot=data["seconds"]), start, end)
            require(row["seconds"]["time_max"] < 1e-7, "等时刻对照未配对")
        validation.setdefault(name, {})[clock] = row
    if case == "RATE":
        for name in validation:
            require(validation[name]["match"]["timing"] == validation[name]["default"]["timing"],
                    "改变接收帧率时文件时刻不一致")
    # 只有主对照的全部实测指标都在容差内，才能声称片段保真。
    faithful = all(not item["match"][key]["issues"] for item in validation.values() for key in ("timing", "frame"))
    return dict(case=case, format=fmt, processes=pids, build=src["build"], faithful=faithful,
                validation=validation, removed=src["cleanup"]["removed"])


def summary(receipt):
    """只汇总主对照。保留逐片段的文件时间、整数帧及全时段最大误差。"""
    result = dict(format=receipt["format"], case=receipt["case"], faithful=receipt["faithful"], clips={})
    for name, readers in receipt["validation"].items():
        row = readers["match"]
        source = row["frame"]
        values = dict(file_error_frames=row["timing"]["max_error_frames"],
                      file_issues=row["timing"]["issues"], read_issues=source["issues"])
        for group in ("integer", "all"):
            values[group] = {key: value for key, value in source[group].items() if key.endswith("_max")}
        result["clips"][name] = values
    return result


def run(blender, output, fmt, case, *, timeout=600):
    if fmt not in _SUFFIX or case not in variants.CASES or type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("格式、样例或超时无效")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    _write(root/"start.json", dict(utc=started, fmt=fmt, case=case))
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="VARIANT:"+case)
    _write(root/"elapsed.json", dict(ms=ms))
    result = dict(verify(root, src), started_utc=started, elapsed_ms=ms)
    _write(root/"receipt.json", result)
    return result


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=_SUFFIX, required=True)
    parser.add_argument("--case", choices=variants.CASES, required=True)
    args = parser.parse_args()
    receipt = run(args.blender, args.output, args.format, args.case)
    print(json.dumps(summary(receipt), allow_nan=False))
