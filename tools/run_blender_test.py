"""显式运行独立的 Blender 验收。只接收程序路径、阶段和新目录，不接收作品。"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
from time import monotonic


_STAGES = {
    1: ("one", {"baseline.blend", "twin.blend"}),
    2: ("two", {"baseline.blend"}),
    "modeling": ("modeling", {"baseline.blend"}),
    "repair": ("repair", {"baseline.blend"}),
    "uv": ("uv", {"baseline.blend"}),
    "curve": ("curve", {"baseline.blend"}),
    "sculpt": ("sculpt", {"baseline.blend"}),
    "sculpt_modes": ("sculpt_modes", {"baseline.blend"}),
    "rig": ("rig", {"baseline.blend"}),
    "skin": ("skin", {"baseline.blend"}),
    "weight_edit": ("weight_edit", {"baseline.blend"}),
    "shape": ("shape", {"baseline.blend"}),
    "pose_edit": ("pose_edit", {"baseline.blend"}),
    "constraint_edit": ("constraint_edit", {"baseline.blend"}),
    "animation": ("animation", {"baseline.blend", "animation.blend"}),
    "keyframe_edit": ("keyframe_edit", {"baseline.blend", "edited.blend"}),
    "nla_edit": ("nla_edit", {"baseline.blend", "nla.blend"}),
    "retarget": ("retarget", {"baseline.blend", "retarget.blend"}),
    "retarget_transfer": ("retarget_transfer", {"baseline.blend", "transfer.blend"}),
    "support_edit": ("support_edit", {"baseline.blend", "support.blend"}),
    "adaptive_support": ("adaptive_support", {"baseline.blend", "adaptive.blend"}),
    "support_ik": ("support_ik", {"baseline.blend", "ik.blend"}),
}


def verify_files(folder, result, phase=1):
    """先核对整组身份，出现意外内容时保留现场。"""
    _, names = _STAGES[phase]
    if (set(result["files"]) != names or
            {p.name for p in folder.iterdir()} != names | {"result.json"}):
        raise RuntimeError("临时文件清单不符，未清理。")
    files = [folder / name for name in sorted(names)]
    for path in files:
        if (not path.is_file() or path.is_symlink() or path.resolve().parent != folder
                or hashlib.sha256(path.read_bytes()).hexdigest() != result["files"][path.name]):
            raise RuntimeError("临时文件身份或指纹不符，未清理。")
    return files


def run(blender, output, phase=1, *, timeout=120):
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("验收进程时限须为 1 到 3600 秒的整数。")
    label, _ = _STAGES[phase]
    exe = blender.resolve(strict=True)
    stem = label if isinstance(phase, str) else f"phase_{label}"
    script = Path(__file__).resolve().parents[1] / "tests" / f"blender_{stem}.py"
    root = output.absolute()
    root.mkdir(parents=True, exist_ok=False)
    root = root.resolve()
    sample, profile, temp = (root / d for d in ("sample", "profile", "temp"))
    for folder in (sample, profile, temp):
        folder.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER_")}
    env.update(BLENDER_USER_RESOURCES=str(profile), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
    cmd = [str(exe), "--background", "--factory-startup", "--disable-autoexec", "--offline-mode",
           "--python-exit-code", "1", "--python", str(script), "--", str(sample)]
    started = datetime.now(timezone.utc).isoformat()
    start = monotonic()
    with subprocess.Popen(cmd, env=env, cwd=root, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as process:
        try:
            raw, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # 这是本次创建的独立进程，禁止将超时请求重发到编辑器。
            process.kill()
            process.wait(timeout=5)
            raise
    elapsed = round((monotonic() - start) * 1000)
    lines = raw.decode("utf-8", errors="replace").splitlines()
    marker = f"BT_{stem.upper()}="
    receipts = [line[len(marker):] for line in lines if line.startswith(marker)]
    if process.returncode or len(receipts) != 1:
        raise RuntimeError(f"验收失败，退出码 {process.returncode}，保留现场。\n" + "\n".join(lines[-18:]))
    receipt = sample / "result.json"
    if not receipt.is_file() or receipt.is_symlink() or receipt.resolve().parent != sample:
        raise RuntimeError("回执文件身份不符，保留现场。")
    result = json.loads(receipt.read_text(encoding="utf-8"))
    if result != json.loads(receipts[0]) or result["pid"] != process.pid or result["ok"] is not True:
        raise RuntimeError("进程与结果回执不匹配，保留现场。")
    files = verify_files(sample, result, phase)
    for path in files:
        path.unlink()
    for directory in (temp, profile):
        if not any(directory.iterdir()):
            directory.rmdir()
    report = {
        "phase": phase, "started_utc": started, "elapsed_ms": elapsed, "timeout_seconds": timeout,
        "exit_code": process.returncode,
        "result": result, "removed": [p.name for p in files if not p.exists()],
        "remaining": sorted(p.relative_to(root).as_posix() for p in root.rglob("*")),
    }
    with (root / "receipt.json").open("x", encoding="utf-8") as fp:
        json.dump(report, fp, indent=2, ensure_ascii=False)
        fp.write("\n")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True, help="可信 Blender 可执行文件")
    parser.add_argument("--output", type=Path, required=True, help="本次新建的私有验收目录")
    parser.add_argument("--phase", choices=list(map(str, _STAGES)), default="1", help="验收阶段，默认 1")
    parser.add_argument("--timeout", type=int, default=120, help="后台进程时限秒数，含启动，默认 120")
    args = parser.parse_args()
    phase = int(args.phase) if args.phase.isdecimal() else args.phase
    print(json.dumps(run(args.blender, args.output, phase, timeout=args.timeout), ensure_ascii=False))
