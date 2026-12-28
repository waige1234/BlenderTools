"""审计本地 Git 快照并生成最小运行副本。默认只做离线验证，传 --blender 才启动工厂进程。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns as clock
from zipfile import BadZipFile

if __package__:
    from .delivery_metrics import digest, require, review_samples
    from .delivery_scope import git_sources, inventory, verify_runtime, write_runtime
    from .run_material_test import _launch, read
else:
    from delivery_metrics import digest, require, review_samples
    from delivery_scope import git_sources, inventory, verify_runtime, write_runtime
    from run_material_test import _launch, read


REPO = Path(__file__).resolve().parents[1]
REPORT = "delivery.json"
HOSTS = ("first", "second")


def save(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)


def _python(runtime, args):
    start = clock()
    result = subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", "-W", "error", *args],
                            cwd=runtime, capture_output=True, timeout=90, check=True)
    elapsed = clock()-start
    require(not result.stderr, "unexpected Python warning")
    return json.loads(result.stdout), elapsed, len(result.stdout)


def offline(clean, root):
    runtime = root/"runtime"
    isolated, _, _ = _python(runtime, ["-I", clean/"tests"/"offline_delivery.py", runtime])
    cli = {}
    for key, args in (("catalog", []), ("mesh", ["help", "mesh"])):
        data, elapsed, size = _python(runtime, ["-E", "-m", "BlenderTools", *args])
        require(data == isolated.pop(key), "clean CLI mismatch "+key)
        cli[key] = dict(ns=elapsed, bytes=size, digest=digest(data))
        if key == "catalog":
            isolated["tools"] = len(data)
    save(root/"offline.json", dict(isolated, cli=cli))


def check_host(path, total):
    folder = path/"result"
    data = read(folder/"receipt.json")
    require(read(path/"exit.json") == dict(pid=data["pid"], code=0) and data["isolated"]
            and data["import_ns"] > 0 and data["original"] == data["restored"], "host receipt")
    require(sha256((folder/"baseline.blend").read_bytes()).hexdigest() == data["baseline"], "file change")
    m = data["minimal"]
    require(m["scene"] == "Scene" and m["objects"] == 3 and m["active"] == "Cube" and m["vertices"] == 8
            and m["triangles_excluded"] and m["batch"] == 3 and m["tools"] == total, "minimal example")
    return dict(pid=data["pid"], build=data["build"], version=data["version"], python=data["python"],
                reference_match=m["reference_match"], import_ns=data["import_ns"], modules=data["modules"],
                restored=True, metrics=review_samples(data["samples"]), receipt=digest(data))


def collect(root, tree, manifest, host):
    require(read(root/"scope.json") == manifest, "scope changed")
    package = verify_runtime(root, manifest)
    checks = read(root/"offline.json")
    require(checks["isolated"] and checks["guards"] == 3 and checks["import_ns"] > 0 and checks["tools"] > 0
            and set(checks["cli"]) == {"catalog", "mesh"}
            and all(x["ns"] > 0 and x["bytes"] > 0 for x in checks["cli"].values()), "offline evidence")
    hosts = []
    if host:
        hosts = [check_host(root/name, checks["tools"]) for name in HOSTS]
        a, b = hosts
        require(a["pid"] != b["pid"] and a["build"] == b["build"] and a["version"] == b["version"],
                "independent processes")
        require(a["reference_match"] == b["reference_match"] and
                all(item["semantic"] == b["metrics"][n]["semantic"] for n, item in a["metrics"].items()),
                "host result mismatch")
    return dict(schema=1, status="VERIFIED" if host else "OFFLINE_ONLY", tree=tree, scope=digest(manifest),
                counts=manifest["counts"], package=package, checks=checks, hosts=hosts)


def run(output, *, blender=None, staged=False):
    tree, blobs = git_sources(REPO, staged)
    manifest = inventory(blobs)
    root = Path(output).resolve()
    root.mkdir()
    save(root/"scope.json", manifest)
    write_runtime(root, blobs, manifest)
    verify_runtime(root, manifest)
    with TemporaryDirectory(dir=root, prefix="干净副本 ") as tmp:
        clean = Path(tmp)
        for name, raw in blobs.items():
            path = clean/name
            path.parent.mkdir(exist_ok=True)
            with path.open("xb") as f:
                f.write(raw)
        offline(clean, root)
        if blender:
            for name in HOSTS:
                _launch(blender, root/name, clean/"tests"/"blender_delivery.py")
    require(not clean.exists(), "temporary checkout retained")
    result = collect(root, tree, manifest, bool(blender))
    save(root/REPORT, result)
    return result


def review(output, *, staged=False):
    root = Path(output).resolve(strict=True)
    tree, blobs = git_sources(REPO, staged)
    recorded = read(root/REPORT)
    require(tree == recorded["tree"], "use the original Git snapshot")
    host = recorded["status"] == "VERIFIED"
    require(host or not any((root/name).exists() for name in HOSTS), "host evidence omitted")
    result = collect(root, tree, inventory(blobs), host)
    require(result == recorded, "report drift")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--blender")
    mode.add_argument("--review", action="store_true")
    parser.add_argument("--staged", action="store_true", help="核对当前暂存树，默认 HEAD")
    parser.add_argument("output")
    args = parser.parse_args()
    try:
        if args.review:
            result = review(args.output, staged=args.staged)
        else:
            result = run(args.output, blender=args.blender, staged=args.staged)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RuntimeError, SyntaxError, BadZipFile,
            subprocess.SubprocessError) as exc:
        print(json.dumps(dict(status="FAIL", error=type(exc).__name__,
                              reason=str(exc) if type(exc) in (ValueError, RuntimeError) else "inspect local evidence")))
        return 1
    print(json.dumps(result, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
