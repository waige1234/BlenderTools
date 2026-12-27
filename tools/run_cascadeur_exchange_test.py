"""仅用于获准的独立空白 Cascadeur 会话。通过 CascadeurTools 使用已有本机服务。"""

import argparse
import ast
import json
from pathlib import Path
import sys
import time

if __package__:
    from .run_exchange_test import _stage, require
    from .run_dependency_test import identity
else:
    from run_exchange_test import _stage, require
    from run_dependency_test import identity


def save(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, allow_nan=False)


def run(blender, root, ct, pid):
    root = Path(root).resolve()
    root.mkdir()
    assets = root/"assets"
    assets.mkdir()
    source, _ = _stage(Path(blender).resolve(strict=True), root, "export", "FBX", 1, 600, variant="CASCADEUR")
    code = (Path(__file__).resolve().parents[1]/"tests"/"cascadeur_receiver.py").read_text(encoding="utf8")
    require(ct.Bridge.health(timeout=35)["queued"] == 0, "busy server")
    diagnostic = ct.Bridge.run(dict(op="API.diagnostics"), timeout=60)
    require(Path(diagnostic["library_root"]).resolve() == Path(ct.__file__).resolve().parents[1],
            "CascadeurTools root mismatch")
    save(root/"host.json", diagnostic)

    def request(name, stage, **args):
        # 每次请求使用新命名空间，不向接收端安装或注册常驻脚本。写请求不重试。
        command = code+f"\nresult = receive({stage!r}, {pid!r}, **{args!r})"
        packet = ct.Bridge.run_script(f"(lambda scope:(exec({command!r},scope),scope['result'])[1])({{}})", timeout=60)
        response = ast.literal_eval(packet["value"])
        save(root/(name+".json"), response)
        save(root/(name+"-messages.json"), packet["messages"])
        require(not any(m.get("level", "").lower() == "error" for m in packet["messages"]), name)
        time.sleep(.5)
        return response

    base = request("baseline", "inspect")
    for case in ("zero24", "dense24", "dense30", "gauge", "fps24", "half24", "fps30"):
        data = source["cases"][case]
        path = assets/(case+".fbx")
        require(identity(path) == data["file"], "asset changed")
        if case != "gauge":
            grid = data["sampling"]
            timing = ct.AnimationTiming.plan(grid["count"], int(grid["sample_hz"]), 30, details=True)
            try:
                timing["inspection"] = ct.FBX.inspect_timing(path)
            except ValueError as exc:
                # 非零起点和声明时钟之外的烘焙网格不适用序号代理，保留直接导入对照。
                timing["inspection_error"] = str(exc)
            save(root/(case+"-clock.json"), timing)
        blank = request(case+"-new", "new", base=base)
        request(case+"-import", "import", base=base, blank=blank, case=case,
                path=str(path), sha=data["file"]["sha256"])
        sample = request(case+"-read", "read", base=base, case=case, blank=blank)
        request(case+"-park", "park", base=base, expected=sample["temp"])
        closed = request(case+"-closed", "close", base=base, expected=sample["temp"])
        after = request(case+"-after", "inspect")
        require(closed["status"] == "closed" and after == base and identity(path) == data["file"],
                "cleanup or source verification failed")
        print(case, "checked", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender")
    parser.add_argument("cascadeur_root")
    parser.add_argument("pid", type=int)
    parser.add_argument("output")
    args = parser.parse_args()
    sys.path.insert(0, str(Path(args.cascadeur_root).resolve(strict=True)))
    import CascadeurTools

    run(args.blender, args.output, CascadeurTools, args.pid)
