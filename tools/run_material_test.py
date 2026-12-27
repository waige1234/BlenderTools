"""工厂后台实测材质查询，或用 --review 复核本次生成的专用目录。"""

import argparse
from hashlib import sha256
import json
from math import dist
import os
from pathlib import Path
import subprocess

if __package__:
    from .run_exchange_test import require
    from .review_phase_five import raster
    from .run_image_exchange_test import png
else:
    from run_exchange_test import require
    from review_phase_five import raster
    from run_image_exchange_test import png


BLUE = (0, 0, 1)
GREEN = (0, 1, 0)
YELLOW = (1, 1, 0)
PINK = (1, 0, 1)
CASES = dict(before=(BLUE, BLUE), invert=(YELLOW, YELLOW), bypass=(BLUE, BLUE),
             gray=((128/255,)*3,)*2, linear=((188/255,)*3,)*2, green=(GREEN, GREEN),
             local=(GREEN, BLUE), cached=(GREEN, PINK), missing=(GREEN, PINK), after=(BLUE, BLUE))


def read(path):
    return json.loads(path.read_bytes())


def check_frame(name, row):
    """逐个实例比对文件状态、有效槽、实际输出、非目标和插口路径。"""
    require(len(row["samples"]) == 2 and all(len(p) == 3 and dist(p, q) < .008
            for p, q in zip(row["samples"], CASES[name])), "pixel mismatch: "+name)
    local = name in ("local", "cached", "missing")
    left, right = (row[k]["items"][0] for k in ("left", "right"))
    users, groups = row["users"], row["groups"]
    uid = users["material"]["uid"]
    require(left["link"] == ("OBJECT" if local else "DATA") and right["link"] == "DATA"
            and left["faces"] == right["faces"] == 1 and row["left"]["data_users"] == 2
            and right["material"]["uid"] == left["data_material"]["uid"] == uid
            and (left["material"]["uid"] != uid) == local, "slot mismatch")
    require(users["total"] == 3 and users["data_slots"] == 2 and users["effective_objects"] == 2-local
            and users["overridden"] == 1+local and sum(not s["in_scene"] and not s["effective"]
            and s["backing"] for s in users["items"]) == 1, "user mismatch")
    expected = {(slot["material"]["uid"], n, "Inner") for slot in (left, right) for n in ("A", "B")}
    require(groups["complete"] and groups["total"] == len(expected) and
            {(item["material"]["uid"], *item["path"]) for item in groups["items"]} == expected,
            "instance mismatch")
    tex = row["textures"]
    require(tex["graph"]["complete"] and tex["total"] == 4 and tex["images"] == 3
            and tex["groups"] == 2 and tex["group_instances"] == 4, "graph mismatch")
    active, = [r for r in tex["items"] if r["connection"] == "OUTPUT"]
    filename = {"gray": "gray.png", "linear": "gray.png", "green": "green.png"}.get(name, "blue.png")
    require(active["image"]["file"] == filename and active["image"]["color_space"] ==
            ("Non-Color" if name == "linear" else "sRGB") and
            active["path"] == (["A", "Inner"] if filename == "blue.png" else []), "wrong texture")
    if name in ("cached", "missing"):
        require(tex["missing_instances"] == {"OUTPUT": 1, "UNUSED": 1}
                and active["image"]["status"] == "MISSING" and active["image"]["has_data"] == (name == "cached"),
                "cache or file status")
    else:
        require(not tex["missing_instances"] and active["image"]["status"] == "EXISTS", "source absent")
    outputs = [s for s in row["sockets"]["items"] if s["kind"] == "INTERFACE"]
    require(len(outputs) == 2 and len({s["name"] for s in outputs}) == 1 and
            len({s["identifier"] for s in outputs}) == 2 and
            all(s["identifier"] == s["peer"]["identifier"] and s["peer"]["path"] == ["A"] for s in outputs),
            "socket identity")
    require([s["index"] for s in outputs if s["connection"] == "OUTPUT"] ==
            ([] if name == "green" else [0] if name in ("gray", "linear") else [1]), "wrong output")


def review(folder):
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    receipt = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=receipt["pid"], code=0) and receipt["restored"]
            and receipt["frames"] == list(CASES), "incomplete receipt")
    require(len([r for r in receipt["bypass"]["items"] if r["kind"] == "BYPASS" and
                 r["state"] == "CONNECTED" and r["connection"] == "OUTPUT"]) == 2, "mute bypass")
    require((root/"blue.png").read_bytes() == png((0, 0, 255)) and
            sha256((root/"blue.png").read_bytes()).hexdigest() == receipt["source"], "source restoration")
    rows, frames = {}, {}
    for name in CASES:
        data = (root/("render-"+name+".png")).read_bytes()
        row = read(root/(name+".json"))
        require(sha256(data).hexdigest() == row.pop("sha256") and
                data[16:24] == bytes.fromhex("0000002000000010"), "changed PNG")
        check_frame(name, row)
        rows[name], frames[name] = row, raster(data)
    require(rows["before"] == rows["after"] and frames["before"] == frames["after"]
            and frames["local"] != frames["before"], "restore mismatch")
    return dict(pid=receipt["pid"], build=receipt["build"], version=receipt["version"],
                samples={name: row["samples"] for name, row in rows.items()}, restored=True)


def run(blender, output):
    exe = Path(blender).resolve(strict=True)
    folder = Path(output).resolve()
    folder.mkdir()
    for name in ("profile", "temp", "result"):
        (folder/name).mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER_")}
    temp = str(folder/"temp")
    env.update(BLENDER_USER_RESOURCES=str(folder/"profile"), TEMP=temp, TMP=temp, TMPDIR=temp)
    script = Path(__file__).resolve().parents[1]/"tests/blender_materials.py"
    args = [exe, "--background", "--factory-startup", "--disable-autoexec", "--offline-mode", "--threads", "2",
            "--python-exit-code", "1", "--python", script, "--", folder/"result"]
    with (folder/"console.log").open("xb") as stream:
        proc = subprocess.Popen(args, cwd=folder, env=env, stdout=stream, stderr=subprocess.STDOUT)
        code = proc.wait()
    with (folder/"exit.json").open("x") as stream:
        json.dump(dict(pid=proc.pid, code=code), stream)
    require(code == 0, "inspect the retained host log before continuing")
    return review(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
