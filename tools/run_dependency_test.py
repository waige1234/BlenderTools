"""在两个独立工厂进程间测量纹理、形态键、动作、单位和轴向的实际传递。"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import stat
import struct
import sys
import zlib

if __package__:
    from .run_exchange_test import _helper, _stage, _SUFFIX, require
else:
    from run_exchange_test import _helper, _stage, _SUFFIX, require


CASES = ("REFERENCE", "SCALE", "AXES", "SPLIT")


def parameters(fmt, variant):
    if fmt not in _SUFFIX or variant not in CASES:
        raise ValueError("未知格式或台架")
    plan = dict(format=fmt, root_bone="Root")
    if variant == "SPLIT":
        if fmt not in ("GLTF", "GLB"):
            raise ValueError("仅 glTF 和 GLB 支持拆分对照")
        plan.update(gltf_split_objects=True)
    if variant in ("AXES", "SPLIT"):
        if fmt == "FBX":
            plan.update(axis_forward="-Y", axis_up="Z")
        elif fmt == "USD":
            plan.update(axis_forward="-Z", axis_up="Y")
        else:
            plan.update(gltf_native_axes=True)
    return dict(scale=1. if variant == "REFERENCE" else .01, plan=plan)


def png():
    """固定的红、绿、蓝、白四像素，无色彩配置或外部依赖。"""
    def chunk(name, data):
        return struct.pack(">I", len(data))+name+data+struct.pack(">I", zlib.crc32(name+data))
    rows = bytes((0, 255, 0, 0, 0, 255, 0, 0, 0, 0, 255, 255, 255, 255))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
            +chunk(b"IDAT", zlib.compress(rows))+chunk(b"IEND", b""))


def _safe(p, directory):
    info = p.lstat()
    require(p.resolve() == p and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            and (stat.S_ISDIR(info.st_mode) if directory else
                 stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0), "文件身份异常")
    return info


def identity(path):
    info = _safe(path, False)
    return dict(size=info.st_size, inode=info.st_ino, modified=info.st_mtime_ns,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def manifest(folder, fmt):
    main = "sample"+_SUFFIX[fmt]
    sub = {"FBX": "sample.fbm", "USD": "textures"}.get(fmt)
    files = {main}
    if fmt == "GLTF":
        files.update(("sample.bin", "BT_Color.png"))
    _safe(folder, True)
    require({p.name for p in folder.iterdir()} == files | ({sub} if sub else set()), "顶层清单异常")
    if sub:
        _safe(folder/sub, True)
        require([p.name for p in (folder/sub).iterdir()] == ["BT_Color.png"], "纹理清单异常")
        files.add(sub+"/BT_Color.png")
    return {name: identity(folder/name) for name in sorted(files)}


def _fbx(path):
    # 仅识别本机构建生成的 7400 测试样本，拒绝不符合预期的引用。
    raw = path.read_bytes()
    require(raw.startswith(b"Kaydara FBX Binary  \x00\x1a\x00"+struct.pack("<I", 7400)), "FBX 头不符")

    def string(s):
        return b"S"+struct.pack("<I", len(s))+s

    def field(key, real=False):
        tag = (string(b"double")+string(b"Number") if real else string(b"int")+string(b"Integer"))
        token = string(key.encode())+tag+string(b"")+(b"D" if real else b"I")
        require(raw.count(token) == 1, "坐标元数据丢失")
        return struct.unpack_from("<d" if real else "<i", raw, raw.index(token)+len(token))[0]

    relative = Path("sample.fbm") / "BT_Color.png"
    paths = []
    for match in re.finditer(b"(?:\x08File[Nn]ame|\x10RelativeFile[Nn]ame)S", raw):
        i = match.end()
        require(i+4 <= len(raw), "FBX 文件名长度缺失")
        n, = struct.unpack_from("<I", raw, i)
        require(0 < n <= len(raw)-i-4, "FBX 文件名越界")
        if raw[i+4:i+4+n] == b"Scene.tak":
            continue
        paths.append(Path(raw[i+4:i+4+n].decode().replace("\\", "/")))
    require(paths.count(relative) == paths.count(path.parent/relative) == 2 and len(paths) == 4,
            "FBX 纹理引用不符")
    return dict(container="FBX", sidecar=relative.as_posix(), up=field("UpAxis"), sign=field("UpAxisSign"),
                front=field("FrontAxis"), front_sign=field("FrontAxisSign"), unit=field("UnitScaleFactor", True),
                morph=raw.count(b"BlendShapeChannel"), animations=raw.count(b"\0\x01AnimStack"))


def _usd(path):
    s = path.read_text(encoding="utf8")
    require(s.startswith("#usda ") and s.count("@") == 2 and "@./textures/BT_Color.png@" in s,
            "USD 纹理引用不符")
    def field(key):
        value, = re.findall(r"^\s*"+key+r"\s*=\s*(\S+)", s, re.M)
        return value.strip('"')
    def times(key):
        block, = re.findall(key+r"\.timeSamples\s*=\s*\{([^}]+)\}", s)
        return [float(t) for t in re.findall(r"^\s*([0-9.]+):", block, re.M)]
    return dict(container="USD", sidecar="textures/BT_Color.png", up=field("upAxis"),
                unit=float(field("metersPerUnit")), rate=float(field("timeCodesPerSecond")),
                translations=times("translations"), shapes=times("blendShapeWeights"),
                animations=s.count("def SkelAnimation "), morph=s.count("def BlendShape "))


def _gltf(path, fmt, *, start=1, end=19):
    gltf = _helper("exchange_gltf")
    doc, data, bins = gltf._load(path, textured=True)
    image, = doc["images"]
    mat, = doc["materials"]
    tex, = doc["textures"]
    require(gltf._integer(mat["pbrMetallicRoughness"]["baseColorTexture"]["index"]) ==
            gltf._integer(tex["source"]) == 0 and
            image["mimeType"] == "image/png", "颜色贴图未绑定")
    views = doc["bufferViews"]
    for view in views:
        require(gltf._integer(view["buffer"]) == 0 and gltf._integer(view.get("byteOffset", 0))+
                gltf._integer(view["byteLength"], 1) <= len(data), "视图越界")
    if fmt == "GLTF":
        require(bins == ["sample.bin"] and image.get("uri") == "BT_Color.png" and
                "bufferView" not in image, "外部资源引用错误")
    else:
        view = gltf._entry(views, image["bufferView"])
        byte_start = view.get("byteOffset", 0)
        require(not bins and "uri" not in image and
                data[byte_start:byte_start+view["byteLength"]] == png(), "内嵌 PNG 不符")
    clips = []
    for action in gltf._records(doc, "animations"):
        paths = set()
        samplers = gltf._records(action, "samplers")
        for channel in gltf._records(action, "channels"):
            gltf._entry(samplers, channel["sampler"])
            gltf._entry(doc["nodes"], channel["target"]["node"])
            paths.add(channel["target"]["path"])
        for sampler in samplers:
            gltf._entry(doc["accessors"], sampler["output"])
            times = gltf._times(gltf._entry(doc["accessors"], sampler["input"]), views, data)
            require(len(times) == end-start+1 and all(abs(t*24-i) < 1e-5 for i, t in enumerate(times, start)),
                    "采样时间错误")
        clips.append(dict(name=action.get("name"), paths=sorted(paths)))
    mesh, = doc["meshes"]
    primitive, = mesh["primitives"]
    require(gltf._integer(primitive["material"]) == 0 and len(doc["skins"]) == 1, "网格范围或材质不符")
    return dict(container=fmt, sidecar=image.get("uri"), animations=len(clips), clips=clips,
                morph=len(primitive.get("targets", [])))


def inspect(folder, fmt, *, start=1, end=19):
    path = folder / ("sample"+_SUFFIX[fmt])
    file = (_fbx(path) if fmt == "FBX" else _usd(path) if fmt == "USD"
            else _gltf(path, fmt, start=start, end=end))
    if file["sidecar"]:
        require((folder/file["sidecar"]).read_bytes() == png(), "外部 PNG 与源不同")
    return file


def isolate(root, src):
    """隔离源图，令复读无法退回到源文件。"""
    path = root / "BT_Color.png"
    folder, fmt = root/"assets", src["format"]
    require(manifest(folder, fmt) == src["files"], "导出清单不符")
    info = inspect(folder, fmt)
    require(identity(path) == src["source"] and path.read_bytes() == png(), "原图发生变化")
    path.unlink()
    return info


def cleanup(root, src):
    folder, fmt = root/"assets", src["format"]
    require(manifest(folder, fmt) == src["files"], "复读期间文件发生变化")
    for name, record in src["files"].items():
        require(identity(folder/name) == record, "清理前身份不符")
        (folder/name).unlink()
    if fmt in ("FBX", "USD"):
        (folder/("sample.fbm" if fmt == "FBX" else "textures")).rmdir()
    require(not any(folder.iterdir()), "未清空独立样本")


def verify(src, dst, file, diff):
    """校验这组工厂样本的实测约定。预期损耗要能被测出，不能让坐标对齐掩盖损耗。"""
    from math import isclose

    fmt, variant = src["format"], src["variant"]
    gltf = fmt in ("GLTF", "GLB")
    split = variant == "SPLIT"
    axes = variant in ("AXES", "SPLIT")
    require(file["container"] == fmt and file["morph"] == 1 and file["animations"] == (2 if split else 1),
            "形态目标或动画片段数量不符")
    if fmt == "FBX":
        require(file["up"] == (2 if axes else 1) and file["sign"] == 1 and
                isclose(file["unit"], src["snapshot"]["scale"]*100, rel_tol=1e-6), "FBX 单位或上轴不符")
    elif fmt == "USD":
        require(file["up"] == ("Y" if axes else "Z") and file["unit"] == 1 and file["rate"] == 24 and
                file["shapes"] == list(range(1, 20)) and
                file["translations"] in (file["shapes"], [t for t in file["shapes"] if t != 10]),
                "USD 时间、单位或上轴不符")
    else:
        paths = [set(a["paths"]) for a in file["clips"]]
        require(set.union(*paths) == {"translation", "rotation", "scale", "weights"} and
                (not split or {"weights"} in paths), "glTF 动画通道不全")
    a, b = src["texture"], dst["texture"]
    require(len(a) == len(b) == 1 and a[0]["pixels"] == b[0]["pixels"] and len(a[0]["pixels"]) == 16 and
            a[0]["size"] == b[0]["size"] == [2, 2] and a[0]["space"] == b[0]["space"] == "sRGB" and
            a[0]["connections"] == b[0]["connections"] == [["BSDF_PRINCIPLED", "Base Color"]] and
            dst["materials"]["items"][0]["connection"] == "OUTPUT", "纹理或着色器连接不符")
    for data in (src, dst):
        sample = data["snapshot"]
        require(sample["fps"] == 24 and sample["fps_base"] == 1 and sample["bound"] and
                [row["frame"] for row in sample["samples"]] == [1+i/2 for i in range(37)], "时间或绑定不符")
    require(src["source_preserved"] and src["rig_clips"]["action_total"] == 2 and
            src["mesh_clips"]["shape"]["keys"] == 5 and dst["rig_clips"]["action_total"] == 1 and
            dst["mesh_clips"]["shape"]["keys"] == 19 and "MISSING_TEXTURE" in src["missing"],
            "源端或复读动画依赖不符")
    fit, aligned = diff["alignment"], diff["aligned"]
    require(aligned is not None and not aligned["issues"] and not fit["reflected"] and
            all(r["count"] and not r["violations"] for r in aligned["rest"].values()), "对齐或静止数据不符")
    values = aligned["all"]
    require(all(values[k]["count"] == 37 and not values[k]["violations"] for k in ("root", "head", "tail"))
            and values["shape"]["count"] == 37 and values["vertices"]["count"] == 222, "求值覆盖不足")
    if split:
        require(not dst["mesh_clips"]["active_total"] and dst["mesh_clips"]["disabled_total"] == 1
                and values["shape"]["max"] == 1 and abs(values["vertices"]["max"]-.25) < 2e-5,
                "未重现分离形态动画静音")
    else:
        require(dst["mesh_clips"]["active_total"] and not values["shape"]["violations"] and
                not values["vertices"]["violations"], "形态动画或蒙皮不符")
    require(isclose(src["snapshot"]["scale"], parameters(fmt, variant)["scale"], rel_tol=1e-6)
            and dst["snapshot"]["scale"] == 1, "源端或接收端单位非本样本约定")
    return dict(texture=True, axes=fit["axes"], physical_ratio=fit["physical_ratio"],
                physical_scale_ok=isclose(fit["physical_ratio"], 1, rel_tol=2e-5),
                orientation_ok=fit["axes"] == ["X", "Y", "Z"],
                simultaneous_shape=not split, source_rig_actions=2, received_rig_actions=1,
                aligned_root_max=values["root"]["max"], aligned_skin_max=values["vertices"]["max"],
                physical_skin_max=diff["physical"]["all"]["vertices"]["max"])

def _write(path, value):
    with path.open("x", encoding="utf8") as stream:
        json.dump(value, stream, allow_nan=False)


def run(blender, output, fmt, *, variant="AXES", timeout=240):
    parameters(fmt, variant)
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("时限须为 1 到 3600 秒")
    exe = blender.resolve(strict=True)
    output.mkdir(parents=True, exist_ok=False)
    root = output.resolve(strict=True)
    (root/"assets").mkdir()
    started = datetime.now(timezone.utc).isoformat()
    src, export_ms = _stage(exe, root, "export", fmt, 1, timeout, variant=variant)
    info = isolate(root, src)
    require(manifest(root/"assets", fmt) == src["files"], "清除源图后导出资产改变")
    dst, import_ms = _stage(exe, root, "import", fmt, 1, timeout, variant=variant)
    require(dst["pid"] != src["pid"] and dst["build"] == src["build"] and
            dst["variant"] == src["variant"] == variant and src["files"] == dst["files"], "隔离复读身份异常")
    diff = _helper("exchange_scaled").compare_scaled(src["snapshot"], dst["snapshot"])
    receipt = dict(format=fmt, variant=variant, started_utc=started, build=src["build"],
                   processes=[src["pid"], dst["pid"]], elapsed_ms=[export_ms, import_ms], file=info,
                   files=src["files"], source=src["source"], differences=diff)
    _write(root/"comparison.json", receipt)
    receipt["validation"] = verify(src, dst, info, diff)
    cleanup(root, src)
    receipt["removed"] = ["BT_Color.png"]+["assets/"+k for k in sorted(src["files"])]
    _write(root/"receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--blender", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--format", required=True, choices=_SUFFIX)
    parser.add_argument("--variant", default="AXES", choices=CASES)
    parser.add_argument("--timeout", type=int, default=240)
    args = parser.parse_args()
    result = run(args.blender, args.output, args.format, variant=args.variant, timeout=args.timeout)
    print(json.dumps(result["validation"]))
