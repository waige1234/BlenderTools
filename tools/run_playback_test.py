"""在另一个工厂窗口用 Blender 播放器复测 U2_60、V2_60、W2_60、X2_60、Y2_60、J2_60、Z2_60、M2_60、K2_60 或 B2_60 合成样本。只接受本项目的测试读数。"""

import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys

if __package__:
    from .run_exchange_test import require
else:
    from run_exchange_test import require


def inputs(folder, baseline=None):
    receipt = json.loads((folder/"receipt.json").read_bytes())
    data = json.loads((folder/"read-x8-Return-60"/"import.json").read_bytes())
    require(receipt["format"] == "GLB" and data["case"] == receipt["case"] in ("U2_60", "V2_60", "W2_60", "X2_60", "Y2_60", "J2_60", "Z2_60", "M2_60", "K2_60", "B2_60")
            and data["pid"] in receipt["processes"][1:] and data["name"] == "Return", "需要 U2_60、V2_60、W2_60、X2_60、Y2_60、J2_60、Z2_60、M2_60、K2_60 或 B2_60 的 GLB 记录")
    runs = data["variants"]
    old, full = ("clock", "corners") if data["case"] == "V2_60" else ("ramp", "clock")
    if data["case"] in ("W2_60", "X2_60", "Y2_60", "J2_60", "Z2_60", "M2_60", "K2_60", "B2_60"):
        old, full = "corners", "owned"
    stats = receipt["validation"]["Return"]["ownership" if full == "owned" else full]
    records = {}
    for k, run in ((old, runs[old]), (full, runs[full]), ("preview", data["preview"])):
        require(run["restored"] and run["frames"] == stats["frames"][k], "未确认接收恢复及逐帧效果")
        records[k] = [[path, i, values] for _, path, i, values in run["schedule"]]
    curves = []
    for row in runs["clock"]["keys"]:
        if row["path"] in ('pose.bones["Root"].location', 'pose.bones["Tip"].rotation_quaternion',
                          'pose.bones["Side"].rotation_quaternion', 'key_blocks["Rise"].value'):
            curves.append([row["path"], row["index"], row["keys"]])
    require(len(curves) == 12 and runs[old]["keys"] == runs[full]["keys"], "测试曲线不完整")
    meta = runs[full]["plan"]["request"]["handoff"]["meta"]
    ratio = 60/(meta["fps"]/meta["fps_base"])
    if baseline is not None:
        prior = inputs(baseline)
        require((data["case"], json.loads((baseline/"receipt.json").read_bytes())["case"])
                in (("X2_60", "W2_60"), ("J2_60", "Y2_60"), ("K2_60", "Z2_60"), ("B2_60", "B2_60"))
                and prior["ratio"] == ratio and prior["build"] == receipt["build"] and prior["curves"] == curves,
                "跨批对照需要同构建、同时钟且动作键完全一致的 W/X、Y/J、Z/K 或两版 B")
        records = dict(baseline=prior["schedules"]["owned"], owned=records["owned"], preview=records["preview"])
    return dict(curves=curves, schedules=records, build=receipt["build"], ratio=ratio)


def variability(trial):
    """保留单对与相反次序两对的结果。分别测真实波动和配对估计的波动。"""
    require(len(trial) == 42 and all(list(pair) == (["owned", "baseline"] if i % 2 else
            ["baseline", "owned"]) for i, pair in enumerate(trial)), "配对次序或数量异常")
    require(all(row["count"] == 144 and min(row["scene_ns"], row["curves_ns"]) > 0
                for pair in trial for row in pair.values()), "子帧计数或耗时异常")
    pairs = trial[2:]
    report = {}

    def mad(data):
        center = median(data)
        return median(abs(x-center) for x in data)

    for field in ("scene_ns", "curves_ns"):
        ratios = [p["owned"][field]/p["baseline"][field] for p in pairs]
        blocks = [sum(p["owned"][field] for p in pairs[i:i+2])/sum(p["baseline"][field] for p in pairs[i:i+2])
                  for i in range(0, len(pairs), 2)]
        report[field] = record = dict(median=median(ratios), faster=sum(x < 1 for x in ratios),
                                      block=median(blocks), fast=sum(x < 1 for x in blocks),
                                      mad=mad(ratios), block_mad=mad(blocks))
        for mode in ("baseline", "owned"):
            times = [pair[mode][field] for pair in pairs]
            record[mode] = dict(median=median(times), mad=mad(times), relative=mad(times)/median(times))
    return report


def run(blender, source, output, copies=1, *, threads=None, baseline=None):
    spec = inputs(source, baseline)
    require(type(copies) is int and 1 <= copies <= 32, "角色数须为 1 至 32")
    require(threads is None or type(threads) is int and 1 <= threads <= 32, "线程数须为 1 至 32")
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve()
    for folder in ("prefs", "temp"):
        (root/folder).mkdir()
    with (root/"input.json").open("x", encoding="utf8") as fp:
        json.dump(dict(spec, copies=copies), fp, allow_nan=False)
    script = Path(__file__).resolve().parents[1]/"tests"/"blender_playback.py"
    args = [str(blender.resolve(strict=True)), "--factory-startup", "--disable-autoexec", "--offline-mode",
            "--no-window-focus", "-noaudio", "-p", "30", "30", "640", "480",
            "--python-exit-code", "1", "--python", str(script), "--", str(root)]
    if threads is not None:
        args[1:1] = ["--threads", str(threads)]
    env = dict(os.environ, BLENDER_USER_RESOURCES=str(root/"prefs"), TEMP=str(root/"temp"), TMP=str(root/"temp"))
    with (root/"log.txt").open("xb") as log:
        process = subprocess.Popen(args, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
        # 超时交由外层检查新进程，不向交互窗口发送操作或强制关闭进程。
        code = process.wait(timeout=240)
    require(code == 0, "独立播放进程失败，检查专用目录日志")
    result = json.loads((root/"playback.json").read_bytes())
    require(result["pid"] == process.pid and result["build"] == spec["build"]
            and result["restored"] and result["matched_frames"] == 16 and result["copies"] == copies, "播放进程、版本或恢复不符")
    recovery = root/"temp"/"quit.blend"
    if recovery.exists():
        require(recovery.is_file() and recovery.resolve() == recovery
                and str(recovery).encode("utf8") in (root/"log.txt").read_bytes(),
                "无法确认退出恢复文件的身份，请核对临时目录")
        recovery.unlink()
    if baseline is not None:
        result["summary"]["paired"] = variability(result["paired"])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("blender", "source", "output"):
        parser.add_argument("--"+arg, type=Path, required=True)
    parser.add_argument("--copies", type=int, default=1)
    parser.add_argument("--threads", type=int, help="可选，仅固定独立测试窗口的线程数")
    parser.add_argument("--baseline", type=Path, help="X2_60、J2_60、K2_60、B2_60 可选对应 W2_60、Y2_60、Z2_60、旧 B2_60 输出目录作包络对照")
    args = parser.parse_args()
    print(json.dumps(run(args.blender, args.source, args.output, args.copies, threads=args.threads, baseline=args.baseline)["summary"], indent=2))
