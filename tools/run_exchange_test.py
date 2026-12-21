"""独立 Blender 工厂进程导出和复读，每个格式单独一份新目录。"""

import argparse
from datetime import datetime, timezone
import hashlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from time import monotonic


_TESTS = Path(__file__).resolve().parents[1] / "tests"
_SUFFIX = {"FBX": ".fbx", "GLTF": ".gltf", "GLB": ".glb", "USD": ".usda"}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _helper(name):
    spec = spec_from_file_location(name, _TESTS / (name+".py"))
    helper = module_from_spec(spec)
    spec.loader.exec_module(helper)
    return helper


def assets(folder, fmt):
    names = {"sample"+_SUFFIX[fmt]}
    if fmt == "GLTF":
        names.add("sample.bin")
    require(folder.resolve() == folder and set(p.name for p in folder.iterdir()) == names, "交换清单不符")
    result = {}
    for name in sorted(names):
        p = folder / name
        info = p.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and p.resolve() == p and info.st_size > 0
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "文件身份异常")
        result[name] = dict(size=info.st_size, inode=info.st_ino, modified=info.st_mtime_ns,
                            sha256=hashlib.sha256(p.read_bytes()).hexdigest())
    return result


def _stage(exe, root, mode, fmt, step, timeout, rate=24, *, variant=None):
    profile, temp = root / (mode+"-profile"), root / (mode+"-temp")
    profile.mkdir()
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER_")}
    env.update(BLENDER_USER_RESOURCES=str(profile), TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
    args = [str(exe), "--background", "--factory-startup", "--disable-autoexec", "--offline-mode", "--threads", "2",
            "--python-exit-code", "1", "--python", str(_TESTS / "blender_exchange.py"),
            "--", mode, fmt, str(root), str(step), str(rate)]
    if variant is not None:
        args.append(variant)
    start = monotonic()
    with subprocess.Popen(args, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
        try:
            raw, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)
            raise
    ms = round(1000*(monotonic()-start))
    lines = raw.decode("utf8", "replace").splitlines()
    marker = [json.loads(line.split("=", 1)[1]) for line in lines if line.startswith("BT_EXCHANGE=")]
    if process.returncode or marker != [[mode, fmt, process.pid]]:
        raise RuntimeError(f"{mode} 进程 {process.pid} 返回 {process.returncode}，请检查保留现场。\n" +
                           "\n".join(lines[-22:]))
    output = root / (mode+".json")
    require(output.is_file() and output.resolve() == output, "回执身份异常")
    data = json.loads(output.read_text(encoding="utf8"))
    require(data["ok"] and data["pid"] == process.pid and data["format"] == fmt and data["mode"] == mode,
            "回执内容不符")
    return data, ms


def inspect_file(folder, fmt):
    path = folder / ("sample"+_SUFFIX[fmt])
    if fmt in ("GLTF", "GLB"):
        result = _helper("exchange_gltf").inspect_gltf(path)
        require(result["container"] == fmt, "容器与请求不符")
        return result
    if fmt == "FBX":
        raw = path.read_bytes()
        require(raw.startswith(b"Kaydara FBX Binary  \x00\x1a\x00"), "无效 FBX 头")
        return dict(container=fmt, version=int.from_bytes(raw[23:27], "little"))
    source = path.read_text(encoding="utf8")
    require(source.startswith("#usda ") and "Skeleton" in source and "SkelAnimation" in source, "USD 无运动骨架")
    require("@" not in source, "样本不应依赖外部资产")
    # 只检查本测试台生成的 ASCII 骨架样本，不作为一般 USD 解析器。
    curves = re.findall(r"translations\.timeSamples\s*=\s*\{([^}]+)\}", source)
    require(len(curves) == 1, "骨架平移时间序列不唯一")
    times = [float(t) for t in re.findall(r"^\s*([0-9.]+):", curves[0], re.M)]
    fields = ("timeCodesPerSecond", "framesPerSecond", "startTimeCode", "endTimeCode", "upAxis", "metersPerUnit")
    return dict(container=fmt, times=times, metadata={k: line.partition("=")[2].strip().strip('"') for k in fields
                                        for line in source.splitlines() if line.strip().startswith(k+" =")})


def lattice(rate, step):
    start, end = rate/24, 9*rate/24
    return [start+i*step for i in range(round((end-start)/step)+1)]


def verify_times(actual, expected):
    require(len(actual) == len(expected) and all(abs(a-b) < 2e-5 for a, b in zip(actual, expected)),
            "动画时间点或数量不符")


def verify_motion(src, dst, diff, rate, step, offset=0):
    """已采到的键须保真。另用独立的分段直线求出漏掉半帧峰值所产生的世界根误差。"""
    from math import dist

    grid = lattice(rate, step)
    require(not diff["issues"] and diff["matched"] and all(
        v["count"] and not v["violations"] for v in diff["rest"].values()), "几何、骨骼、UV 或权重不符")
    a, b = src["snapshot"], dst["snapshot"]
    require(a["fps"] == b["fps"] == rate and a["fps_base"] == b["fps_base"] == 1, "帧率不符")
    require(len(a["samples"]) == len(b["samples"]) == 65, "复读采样不足")
    verify_times(dst["keys"], [t+offset for t in grid])
    previous = {p["frame"]: p for p in a["samples"]}
    error, on_key, hits = 0., 0., 0
    for i, actual in enumerate(b["samples"]):
        t = actual["frame"]-offset
        require(actual["frame"] == a["samples"][i]["frame"], "帧号未对齐")
        lo = max(grid[0], min(grid[-1], grid[0]+((t-grid[0])//step)*step))
        hi = min(grid[-1], lo+step)
        k = max(0., min(1., (t-lo)/step))
        expected = [(1-k)*x+k*y for x, y in zip(previous[lo]["root"], previous[hi]["root"], strict=True)]
        error = max(error, dist(expected, actual["root"]))
        if t in grid:
            hits += 1
            for field in ("root", "head", "tail"):
                on_key = max(on_key, dist(previous[t][field], actual[field]))
            for j, v in enumerate(diff["mapping"]):
                on_key = max(on_key, dist(previous[t]["vertices"][v], actual["vertices"][j]))
    require(hits == len(grid)-int(bool(offset)) and max(error, on_key) < 2e-5, "采样键姿势或根插值不符")
    return dict(grid_frames=hits, grid_error=on_key, interpolated_root_error=error,
                off_grid_loss=diff["all"]["root"]["violations"] > 0)


def verify_file(file, rate, step):
    if file["container"] in ("GLTF", "GLB"):
        require(file["skins"] == file["meshes"] == file["animations"] == 1, "glTF 范围不符")
        require(bool(file["time_sets"]), "缺少 glTF 时间")
        for times in file["time_sets"]:
            verify_times(times, [t/rate for t in lattice(rate, step)])
    elif file["container"] == "USD":
        data = file["metadata"]
        require(float(data["timeCodesPerSecond"]) == rate and data["upAxis"] == "Z"
                and float(data["metersPerUnit"]) == 1, "USD 坐标或单位不符")
        grid = lattice(rate, step)
        verify_times([float(data["startTimeCode"]), float(data["endTimeCode"])], [grid[0], grid[-1]])
        verify_times(file["times"], grid)


def cleanup(folder, fmt, manifest):
    require(assets(folder, fmt) == manifest, "复读期间文件被修改")
    for name in manifest:
        (folder / name).unlink()


def run(blender, output, fmt, *, step=1, rate=24, timeout=240):
    if type(rate) is not int or rate not in (24, 48) or rate == 48 and step != 1:
        raise ValueError("支持 24 fps 或步长为 1 的 48 fps 样本")
    steps = {"FBX": (.5, 1, 2), "GLTF": (1, 2), "GLB": (1, 2), "USD": (1,)}
    if fmt not in steps or type(step) not in (int, float) or step not in steps[fmt]:
        raise ValueError("样本步长为 1 或 2，FBX 另支持 0.5，USD 仅 1")
    step = step if step == .5 else int(step)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("进程时限须为 1 到 3600 的整数秒")
    exe = blender.resolve(strict=True)
    compare = _helper("exchange_compare").compare
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    folder = root / "assets"
    folder.mkdir()
    started = datetime.now(timezone.utc).isoformat()
    src, export_ms = _stage(exe, root, "export", fmt, step, timeout, rate)
    manifest = assets(folder, fmt)
    require(src["files"] == manifest, "导出子进程清单不符")
    with (root / "manifest.json").open("x", encoding="utf8") as f:
        json.dump(manifest, f)
    file = inspect_file(folder, fmt)
    require(assets(folder, fmt) == manifest, "导出后文件被修改")
    if fmt == "FBX" and step == 1:
        default, default_ms = _stage(exe, root, "default", fmt, step, timeout, rate)
        require(assets(folder, fmt) == manifest, "对照复读期间文件被修改")
    dst, import_ms = _stage(exe, root, "import", fmt, step, timeout, rate)
    require(dst["pid"] != src["pid"] and dst["build"] == src["build"], "进程或构建不符")
    diff = compare(src["snapshot"], dst["snapshot"])
    receipt = dict(started_utc=started, format=fmt, step=step, rate=rate, build=src["build"],
                   processes=[src["pid"], dst["pid"]], elapsed_ms=[export_ms, import_ms],
                   operators=[src["operator"], dst["operator"]], files=manifest, file=file,
                   keys=dst["keys"], differences=diff)
    if fmt == "FBX" and step == 1:
        require(default["pid"] not in receipt["processes"] and default["build"] == dst["build"], "对照进程错误")
        receipt["default"] = dict(pid=default["pid"], elapsed_ms=default_ms, keys=default["keys"],
                                  differences=compare(src["snapshot"], default["snapshot"]))
    with (root / "comparison.json").open("x", encoding="utf8") as f:
        json.dump(receipt, f, allow_nan=False)
    verify_file(file, rate, step)
    receipt["validation"] = verify_motion(src, dst, diff, rate, step)
    if "default" in receipt:
        control = receipt["default"]
        control["validation"] = verify_motion(src, default, control["differences"], rate, step, offset=1)
    cleanup(folder, fmt, manifest)
    receipt["removed"] = sorted(manifest)
    with (root / "receipt.json").open("x", encoding="utf8") as f:
        json.dump(receipt, f, allow_nan=False)
    return receipt


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=_SUFFIX, required=True)
    parser.add_argument("--step", type=float, default=1)
    parser.add_argument("--rate", type=int, choices=(24, 48), default=24)
    parser.add_argument("--timeout", type=int, default=240)
    opts = parser.parse_args()
    print(json.dumps(run(opts.blender, opts.output, opts.format, step=opts.step, rate=opts.rate,
                         timeout=opts.timeout)))
