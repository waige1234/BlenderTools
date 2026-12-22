"""独立组装两段场景动作，检查每个校正文件在全新 Blender 中的实际运动并验证恢复。"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

if __package__:
    from .run_dependency_test import _write
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    from run_dependency_test import _write
    from run_exchange_test import _helper, _stage, _SUFFIX, require


def cut(data, start, end):
    """裁剪测量时刻，保留真实动作、槽、导入键范围等原始元数据。"""
    snap = data["snapshot"]
    return dict(data, snapshot=dict(snap, samples=[v for v in snap["samples"] if start <= v["frame"] <= end]))


def verify(folder, src):
    check = _helper("exchange_clip_measure").verify_clip
    fmt, plan = src["format"], src["plan"]
    require(src["ok"] and src["restored"] and src["cleanup"]["restored"] and
            sorted(src["files"]) == src["cleanup"]["removed"], "源或文件恢复失败")
    require(not any((folder/p).exists() or (folder/p).is_symlink()
                    for p in ("output", "interrupted", "BT_Color.png", "stale")), "残留交换资源")
    require(all(src["guards"].get(k) for k in ("stale", "existing", "conflict", "interrupted", "replay")) and
            "CLIP_DISABLED" in src["guards"]["disabled"], "保护测试失败")
    require(len(src["readers"]) == len(plan["clips"]) == 2 and
            [c["kind"] for c in plan["clips"]] == ["ACTIVE", "NLA"], "动作来源错误")
    pids = [src["pid"]]
    metrics = {}
    for row, clip, name, start in zip(src["readers"], plan["clips"], ("First", "Return"), (1, 11), strict=True):
        end = start + 8
        require(row["name"] == clip["name"] == name and clip["scene_range"] == [start, end] and
                clip["action_range"] == [1, 9] and not clip["blockers"], "源区间错误")
        data = json.loads((folder/("read-"+name)/"import.json").read_text(encoding="utf8"))
        expected = {k.split("/", 1)[1]:v for k, v in src["files"].items() if k.startswith(name+"/")}
        require(data["files"] == expected and data["pid"] == row["pid"] and data["build"] == src["build"]
                and data["format"] == fmt and data["ok"] and data["pid"] not in pids, "复读身份或文件不符")
        pids.append(row["pid"])
        info = data["file"]
        require(info["container"] == fmt and info["animations"] == info["morph"] == 1, "文件片段数不符")
        if fmt == "USD":
            require(info["up"] == "Y" and info["unit"] == 1 and info["rate"] == 24 and
                    info["translations"] == info["shapes"] == list(range(start, end+1)), "USD 时间码或单位不符")
        elif fmt == "FBX":
            require(info["up"] == 1 and abs(info["unit"]-1) < 1e-5 and data["options"]["anim_offset"] == 0,
                    "FBX 单位、轴或偏移错误")
        else:
            require(set(info["clips"][0]["paths"]) == {"rotation", "translation", "scale", "weights"},
                    "glTF 缺少骨架或形态动画")
        metrics[name] = check(cut(src["before"], start, end), data, start, end)
    return dict(format=fmt, processes=pids, validation=metrics, removed=src["cleanup"]["removed"])


def run(blender, output, fmt, *, timeout=480):
    if fmt not in _SUFFIX or type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("须指定已支持的格式与进程时限")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    _write(root/"start.json", dict(utc=started, fmt=fmt))
    src, ms = _stage(exe, root, "export", fmt, 1, timeout, variant="CLIPS")
    result = dict(verify(root, src), started_utc=started, elapsed_ms=ms, build=src["build"])
    _write(root/"receipt.json", result)
    return result


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", required=True, choices=_SUFFIX)
    parser.add_argument("--timeout", type=int, default=480)
    args = parser.parse_args()
    receipt = run(args.blender, args.output, args.format, timeout=args.timeout)
    print(json.dumps(receipt["validation"]))
