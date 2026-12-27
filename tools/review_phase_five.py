"""第五阶段收尾复核。只读合成台架，不连接宿主，不重新导入。"""

import argparse
from hashlib import sha256
from math import isfinite
from pathlib import Path
import json
import sys
import zlib

if __package__:
    from . import review_cascadeur_exchange as cascadeur, review_unreal_exchange as ue
    from . import run_fidelity_test as clips, review_image_exchange as images
    from .run_exchange_test import require
    from .run_unreal_exchange_test import manifest
else:
    import review_cascadeur_exchange as cascadeur, review_unreal_exchange as ue
    import run_fidelity_test as clips, review_image_exchange as images
    from run_exchange_test import require
    from run_unreal_exchange_test import manifest


def read(path):
    return json.loads(path.read_bytes())


def format_report(root, fmt):
    folder, texture = root/("clip-"+fmt), root/("image-"+fmt)
    source = read(folder/"export.json")
    result = clips.verify(folder, source)
    receipt = read(folder/"receipt.json")
    require(all(receipt[k] == v for k, v in result.items()) and result["format"] == fmt, "clip replay")
    stats = [row["dense"] for clocks in result["validation"].values() for row in clocks.values()]
    require(len(stats) == 6 and len(result["processes"]) == 13, "clip matrix")

    def maxima(key):
        return {metric: max(row[key]["all"][metric+"_max"] for row in stats)
                for metric in ("tail", "root", "skin", "shape")}

    src, dst = [read(texture/(name+".json")) for name in ("export", "import")]
    require(src["format"] == fmt and src["source_preserved"] and src["build"] == result["build"]
            and src["pid"] != dst["pid"], "image run")
    return dict(build=result["build"], faithful=result["faithful"], removed=len(result["removed"]),
                initial=maxima("initial"), corrected=maxima("corrected"), restored=len(stats),
                textures=images.review(texture))


def compare_sources(left, right):
    """两个接收器使用同一批 FBX 字节和相同的 Blender 实测参考。"""
    cases = {"gauge", "fps24", "half24", "fps30", "zero24", "dense24", "dense30"}
    for data in (left, right):
        require(set(data["cases"]) == cases and data["source_preserved"] and data["ok"], "source cases")
    for name in cases:
        a, b = [s["cases"][name] for s in (left, right)]
        require(a["file"]["sha256"] == b["file"]["sha256"] and
                {k: v for k, v in a.items() if k != "file"} == {k: v for k, v in b.items() if k != "file"},
                "source mismatch: "+name)


def raster(raw):
    # 仅比较本探针同一编码器的过滤后像素流，排除时间等 PNG 元数据。
    offset = 8
    blocks = []
    while offset < len(raw):
        length = int.from_bytes(raw[offset:offset+4], "big")
        if raw[offset+4:offset+8] == b"IDAT":
            blocks.append(raw[offset+8:offset+8+length])
        offset += length+12
    require(offset == len(raw) and blocks, "invalid PNG")
    return zlib.decompress(b"".join(blocks))


def verify_panels(folder):
    data = read(folder/"receipt.json")
    require(data["restored"] and data["users"] == 2 and len(data["graph"]) == 3 and
            len(data["missing"]) == 2 and all("MISSING_TEXTURE" in row for row in data["missing"]),
            "material probe")
    require(data["source"] == sha256((folder/"blue.png").read_bytes()).hexdigest(), "changed source")
    frames = []
    for name, row, channels in zip(("before", "single", "after"), data["frames"],
                                   ((2, 2), (0, 2), (2, 2)), strict=True):
        raw = (folder/(name+".png")).read_bytes()
        require(raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[16:24] == bytes.fromhex("0000002000000010")
                and sha256(raw).hexdigest() == row["sha256"], "render output")
        frames.append(raster(raw))
        for pixel, index in zip(row["samples"], channels, strict=True):
            require(len(pixel) == 3 and all(map(isfinite, pixel)) and pixel[index] > .95
                    and sum(pixel)-pixel[index] < .03, "panel mismatch")
    require(frames[0] == frames[2] and frames[0] != frames[1], "raster restoration")
    return data["build"]


def review(root, lab, coordinates):
    formats = {fmt: format_report(root, fmt) for fmt in ("FBX", "GLTF", "GLB", "USD")}
    build = verify_panels(root/"node"/"result")
    ca = root/"cascadeur"
    left, right = read(ca/"export.json"), read(lab/"source/export.json")
    compare_sources(left, right)
    require(all(r["build"] == build for r in formats.values()) and left["build"] == right["build"] == build,
            "mixed Blender builds")
    base = read(ca/"baseline.json")
    if "signatures" in base["context"]:
        require(base == read(ca/"stable.json"), "unstable initial tabs")
    for name in left["cases"]:
        blank = read(ca/(name+"-new.json"))
        acquired = read(ca/(name+"-read.json"))["temp"]
        require(not blank["objects"]["total"] and not blank["assets"]["total"] and
                [v["id"] for v in blank["layers"]] == [v["id"] for v in acquired["layers"]], "tab identity")
    first = read(lab/"import/done.json")
    project = lab/"BTExchange.uproject"
    require(Path(first["project"]).resolve(strict=True) == project and
            manifest(project) == read(lab/"cold/files.json"), "package changed")
    return dict(formats=formats, cascadeur=cascadeur.review(ca), unreal=ue.review(lab, coordinates))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "lab", "unrealtools"):
        parser.add_argument(key, type=lambda p: Path(p).resolve(strict=True))
    args = parser.parse_args()
    sys.path.insert(0, str(args.unrealtools))
    from UnrealTools import coordinates
    result = review(args.root, args.lab, coordinates)
    print(json.dumps(result, allow_nan=False))
