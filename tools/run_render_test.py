"""工厂后台静帧对照。--review 独立解码 RGB8 并验证配置、恢复与照明差异。"""

import argparse
from hashlib import sha256
import json
from math import isclose, pi
from pathlib import Path
from zlib import crc32

if __package__:
    from .run_material_test import _launch, raster, read, require
else:
    from run_material_test import _launch, raster, read, require


CASES = ("before", "perspective", "lens", "shift", "clip", "energy", "angle", "tint", "hidden",
         "world", "layer", "exposure", "world_energy", "world_exposure", "half", "after")


def decode(raw, width, height):
    """仅供本样例使用。校验块、尺寸和非交错 RGB8，反解五种 PNG 行滤波。"""
    require(raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[12:16] == b"IHDR" and
            raw[16:29] == width.to_bytes(4, "big")+height.to_bytes(4, "big")+bytes([8, 2, 0, 0, 0]), "RGB8 header")
    offset = 8
    while offset < len(raw):
        size = int.from_bytes(raw[offset:offset+4], "big")
        end = offset+8+size
        require(end+4 <= len(raw) and crc32(raw[offset+4:end]) == int.from_bytes(raw[end:end+4], "big"), "PNG CRC")
        offset = end+4
    require(raw[-8:-4] == b"IEND", "PNG end")
    data = raster(raw)
    stride = width*3
    require(len(data) == height*(stride+1), "raster size")
    result = bytearray()
    for y in range(height):
        start = y*(stride+1)
        mode = data[start]
        require(mode <= 4, "PNG filter")
        for x, value in enumerate(data[start+1:start+1+stride]):
            a = result[-3] if x >= 3 else 0
            b = result[-stride] if y else 0
            c = result[-stride-3] if y and x >= 3 else 0
            p = a+b-c
            prediction = (0, a, b, (a+b)//2, min((a, b, c), key=lambda v: abs(v-p)))[mode]
            result.append((value+prediction) % 256)
    return bytes(result)


def measure(path, name, row):
    width, height = (60, 40) if name == "half" else (120, 80)
    raw = path.read_bytes()
    data = decode(raw, width, height)

    def pixel(x, y):
        pos = ((height-1-y)*width+x)*3
        return list(data[pos:pos+3])

    center, sky = pixel(width//2, height//2), pixel(1, 1)
    require(row["pixels"] == dict(size=[width, height], center=center, sky=sky,
                                   sha256=sha256(raw).hexdigest()), name+" host samples")
    xs = [(i//3) % width for i in range(0, len(data), 3) if max(data[i:i+3]) >= 20]
    return dict(center=center, sky=sky, lit=len(xs), mean_x=sum(xs)/len(xs) if xs else None,
                pixels=sha256(data).hexdigest())


def validate(name, row, root):
    s = row["render_settings"]
    cameras, light, world = row["cameras"], row["lights"]["items"][0], row["world_environment"]
    cam, = [o for o in cameras["items"] if o["render_camera"]]
    perspective = name in ("perspective", "lens")
    require(cam["uid"] == cameras["render_camera"]["uid"] == s["camera"]["uid"]
            and cameras["active_object"]["uid"] == light["uid"] and cameras["viewport"] is None
            and cam["projection"] == ("PERSP" if perspective else "ORTHO")
            and cam["lens"] == (28 if name == "perspective" else 40 if perspective else 50)
            and cam["users"] == (1 if perspective else 2) and cam["ortho_scale"] == 6
            and cam["clip"][1] == (4 if name == "clip" else 1000)
            and isclose(cam["shift"][0], .1 if name == "shift" else 0, abs_tol=1e-6)
            and len(cam["view_frame"]) == 4, name+" camera")
    require(light["type"] == "SUN" and light["users"] == 2 and light["collection_enabled"]
            and light["hide_render"] == (name == "hidden") and
            isclose(light["energy"], 2.4 if name in ("energy", "world_energy") else 1.2, abs_tol=1e-6)
            and light["color"] == ([1, .25, .125] if name == "tint" else [1, 1, 1])
            and isclose(light["negative_z"][2], -.5 if name == "angle" else -3**.5/2, abs_tol=1e-6), name+" sun")
    bg, = [n for n in world["items"] if n["type"] == "BACKGROUND"]
    require(world["scene_world"]["uid"] == s["world"]["uid"] and world["graph"]["complete"]
            and bool(world["override"]) == (name == "layer") and bg["connection"] == "OUTPUT"
            and bg["strength"] == dict(linked=False, default=.5 if name == "layer" else int(name.startswith("world")))
            and world["world"]["uid"] == (s["items"][0]["world_override"] or s["world"])["uid"], name+" world")
    settings = s["sampling"]
    path = root/(name+".png")
    require(s["engine"] == "CYCLES" and settings["device"] == "CPU" and settings["samples"] == 16
            and not settings["adaptive"] and not settings["denoise"] and s["color"]["transform"] == "Standard"
            and s["color"]["exposure"] == int(name in ("exposure", "world_exposure"))
            and s["resolution_full"] == row["pixels"]["size"] and not s["compositing"] and not s["sequencer"]
            and not s["risks"] and s["output"]["still"]["status"] == "MISSING"
            and Path(s["output"]["still"]["path"]) == path, name+" output")
    return measure(path, name, row)


def srgb(value):
    return round(255*(12.92*value if value <= .0031308 else 1.055*value**(1/2.4)-.055))


def check_effects(rows):
    def close(actual, expected):
        require(max(abs(i-j) for i, j in zip(actual, expected, strict=True)) <= 2, (actual, expected))

    base = rows["before"]
    require(rows["after"] == base and rows["exposure"] == rows["energy"], "recovery or exposure")
    require(rows["clip"] == rows["hidden"] and rows["clip"]["lit"] == 0, "clip and hidden")
    require(rows["perspective"]["lit"] < base["lit"] < rows["lens"]["lit"]
            and abs(rows["shift"]["mean_x"]-base["mean_x"]+12) < .4, "framing")
    # 正对相机的漫反射方块中心，零环境强度时，按入射余弦与能量预测颜色。
    for name in ("before", "angle", "energy", "tint", "perspective", "lens", "half"):
        power = (2.4 if name == "energy" else 1.2) * (.5 if name == "angle" else 3**.5/2) / pi
        tint = (1, .25, .125) if name == "tint" else (1, 1, 1)
        close(rows[name]["center"], [srgb(power*a*b) for a, b in zip((.85, .21, .09), tint)])
    for name, strength in (("world", 1), ("layer", .5), ("world_energy", 1), ("world_exposure", 2)):
        close(rows[name]["sky"], [srgb(strength*x) for x in (.06, .14, .32)])
    require(rows["world"]["sky"] == rows["world_energy"]["sky"] != rows["world_exposure"]["sky"]
            and rows["world"]["center"][0] > rows["layer"]["center"][0] > base["center"][0], "environment")


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    data = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=data["pid"], code=0) and data["restored"]
            and data["events"] == ["cancel", "failure"], "host")
    require(set(data["cases"]) == set(CASES) and
            {p.name for p in root.iterdir()} == {"receipt.json"} | {n+".png" for n in CASES}, "output scope")
    control = data["control"]["items"]
    require({o["type"] for o in control} == {"SUN", "POINT", "SPOT", "AREA"}
            and all(o["collection_enabled"] == (o["type"] == "SUN") for o in control), "light visibility")
    linked = {n["type"]: n for n in data["linked"]["items"]}
    require(linked["BACKGROUND"]["color"]["linked"] and linked["TEX_ENVIRONMENT"]["connection"] == "OUTPUT"
            and not linked["TEX_ENVIRONMENT"]["image"] and linked["TEX_SKY"]["connection"] == "UNUSED", "graph")
    require(data["relative"]["output"]["still"]["status"] == "UNSAVED_RELATIVE"
            and data["color_override"]["output_color"]["exposure"] == -.5
            and data["markers"]["next_marker"][:2] == [20, "Next"]
            and "NO_CAMERA" in data["empty"]["render_settings"]["risks"], "metadata")
    rows = {name: validate(name, data["cases"][name], root) for name in CASES}
    check_effects(rows)
    return dict(pid=data["pid"], build=data["build"], version=data["version"], cases=rows, restored=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    output = args.output if args.review else _launch(args.blender, args.output, "blender_render.py")
    print(json.dumps(review(output), allow_nan=False))
