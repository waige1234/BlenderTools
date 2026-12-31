"""只在独立验收进程中记录公开调用的简短结果，不保留实参值和恢复凭据。"""

import json
import os
from pathlib import Path
import sys


def install():
    import bpy
    root = Path.cwd().resolve()
    profile = Path(os.environ["BLENDER_USER_RESOURCES"]).resolve()
    if (profile.parent != root or profile.name not in {"profile", "prefs"}
            or not {"--factory-startup", "--disable-autoexec", "--offline-mode"} <= set(sys.argv)
            or bpy.data.filepath or bpy.data.is_dirty):
        raise RuntimeError("fresh factory process required")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        import BlenderTools as bt
    finally:
        sys.path.pop(0)
    dest = root/"calls.jsonl"
    with dest.open("x", encoding="utf8") as f:
        f.write(json.dumps(dict(pid=os.getpid(), build=bpy.app.build_hash.decode(),
                                version=bpy.app.version_string, background=bpy.app.background))+"\n")
    call, batch = bt.call, bt.batch

    def record(tool, args, response, route):
        if not isinstance(tool, str) or tool not in bt._TOOLS:
            return
        data = response.get("data")
        row = dict(tool=tool, route=route, args=sorted(args), ok=response["ok"])
        if not row["ok"]:
            row["error"] = response["error"]["code"]
        elif isinstance(data, dict):
            for key in ("ready", "restored", "status", "state", "total", "complete", "completed", "available", "checked_pixels"):
                if type(data.get(key)) in (str, int, bool):
                    row[key] = data[key]
            if isinstance(data.get("items"), list):
                row["items"] = len(data["items"])
            if isinstance(data.get("blockers"), list):
                row["blocked"] = bool(data["blockers"])
        with dest.open("a", encoding="utf8") as f:
            f.write(json.dumps(row, allow_nan=False)+"\n")

    def single(tool, /, **kwargs):
        reply = call(tool, **kwargs)
        record(tool, kwargs, reply, "single")
        return reply

    def group(steps, **kwargs):
        reply = batch(steps, **kwargs)
        for step, result in zip(steps, reply["results"]):
            if result["status"] == "ok":
                record(step["tool"], step.get("args", {}), result, "batch")
        return reply

    bt.call, bt.batch = single, group


if __name__ == "__main__":
    install()
