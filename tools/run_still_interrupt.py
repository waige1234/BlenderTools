"""Windows 实际取消实测。仅对新建独占控制台里的本次 Blender 发出一次中断。"""

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

if __package__:
    from .run_material_test import _background, read, require
else:
    from run_material_test import _background, read, require


def _members():
    import ctypes
    ids = (ctypes.c_ulong*8)()
    count = ctypes.windll.kernel32.GetConsoleProcessList(ids, len(ids))
    return set(ids[:count]) if 0 < count <= len(ids) else set()


def _monitor(proc, folder):
    import ctypes
    marker = folder/"result"/"started"
    while not marker.exists() and proc.poll() is None:
        time.sleep(.05)
    time.sleep(.35)
    require(proc.poll() is None and marker.read_text() == str(proc.pid), "render not running")
    require(_members() == {os.getpid(), proc.pid}, "unexpected console member")
    sent = ctypes.windll.kernel32.GenerateConsoleCtrlEvent(signal.CTRL_C_EVENT, 0)
    require(sent, "no interrupt sent")
    with (folder/"signal.json").open("x") as stream:
        json.dump(dict(pid=proc.pid, sender=os.getpid(), sent=True), stream)


def _worker(blender, output, sequence=False):
    require(_members() == {os.getpid()}, "requires isolated console")
    signal.signal(signal.SIGINT, lambda *args: None)
    script = "blender_sequence_interrupt.py" if sequence else "blender_still_interrupt.py"
    _background(blender, output, script, _monitor)


def launch(blender, output, *, sequence=False):
    require(os.name == "nt", "Windows only")
    config = subprocess.STARTUPINFO()
    config.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    config.wShowWindow = subprocess.SW_HIDE
    subprocess.run([sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve()), "--worker",
                    str(Path(blender).resolve(strict=True)), str(Path(output).absolute())] + (["--sequence"] if sequence else []),
                   startupinfo=config, creationflags=subprocess.CREATE_NEW_CONSOLE, check=True)


def review(output):
    folder = Path(output).resolve(strict=True)
    root = folder/"result"
    status, sent, data = read(folder/"exit.json"), read(folder/"signal.json"), read(root/"receipt.json")
    pid = status["pid"]
    require(sent["sent"] and sent["pid"] == pid == data["pid"] == int((root/"started").read_text())
            and sent["sender"] != pid and status["code"] in (0, 1), "cancel process")
    detail = data["error"]["details"]
    require(data["events"] == ["pre", "cancel"] and data["error"]["code"] == "CANCELLED"
            and data["restored"] and detail["restored"] and detail["started"] and detail["staging"] is None
            and {f.name for f in root.iterdir()} == {"started", "receipt.json"}, "native cancel")
    return dict(pid=pid, build=data["build"], code=status["code"], cancelled=True, restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--blender")
    mode.add_argument("--worker", help=argparse.SUPPRESS)
    mode.add_argument("--review", action="store_true")
    parser.add_argument("--sequence", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("output")
    args = parser.parse_args()
    if args.worker:
        _worker(args.worker, args.output, args.sequence)
    else:
        if args.blender:
            launch(args.blender, args.output)
        print(json.dumps(review(args.output)))
