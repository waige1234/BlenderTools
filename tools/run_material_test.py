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


GRAY = (128/255,)*3
EDITS = dict(before=BLUE, cancelled=BLUE, disconnect=(1, 0, 0), reconnected=BLUE,
             replace=GRAY, external=BLUE, confirmed=GRAY, restored=BLUE, object=GREEN, after=BLUE)


def review_edit(folder):
    """离线复核第二批的冲突、组路径、插口、对照对象和渲染恢复。"""
    folder = Path(folder).resolve(strict=True)
    root = folder/"result"
    receipt = read(root/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=receipt["pid"], code=0) and receipt["restored"]
            and receipt["frames"] == list(EDITS), "incomplete edit receipt")
    require(sha256((root/"linked.blend").read_bytes()).hexdigest() == receipt["library"], "changed library")
    plan, events = receipt["plan"], receipt["events"]
    require([g["instances"] for g in plan["before"]["groups"]] == [2, 2], "path counts")
    require(plan["copies"] == 3 and plan["args"]["path"] == ["A", "Inner"] and
            plan["before"]["effective_objects"] == 2 and receipt["preview"]["restored"] and
            not receipt["preview"]["recovery"], "plan or preview")
    for name, code in dict(stale="STALE_PLAN", consumed="UNKNOWN_RECOVERY", wrong_type="TYPE_MISMATCH",
                           wrong_instance="NOT_FOUND", unchanged="NO_CHANGE", hidden="HIDDEN_SLOT",
                           interrupt="CANCELLED", library="READ_ONLY", timeout="TIMEOUT",
                           partial="CHANGE_FAILED").items():
        require(events[name]["code"] == code, name)
    for name in ("interrupt", "hidden", "partial"):
        require(events[name]["details"]["restored"], name)
    for name in ("rewire", "copy_node", "source", "new_user", "new_group_user", "rebind", "during"):
        event = events[name]
        require(event["code"] == "RESTORE_CONFLICT" and event["details"]["recovery_started"] is False
                and not event["details"]["restored"], name)
    rows, frames = {}, {}
    for name, expected in EDITS.items():
        data = (root/("render-"+name+".png")).read_bytes()
        row = read(root/(name+".json"))
        require(sha256(data).hexdigest() == row.pop("sha256") and
                data[16:24] == bytes.fromhex("0000002000000010"), "changed PNG")
        rows[name], frames[name] = row, raster(data)
        require(len(row["samples"]) == 2 and all(len(p) == 3 and dist(p, q) < .008
                for p, q in zip(row["samples"], (expected, BLUE))), name+" pixels")
        start = rows["before"]
        nested = name in ("disconnect", "replace", "external", "confirmed")
        local = nested or name == "object"
        uid = row["material"]
        require(row["original"] == start["original"] and (uid != start["original"]) == local and
                row["slots"] == [["OBJECT" if local else "DATA", uid], ["DATA", start["original"]],
                                 ["OBJECT", None]] and row["b"] == start["b"] and
                row["materials"] == start["materials"] + local and row["groups"] == start["groups"] + 2*nested,
                name+" copies")
        if local:
            require(row["after"]["material_uid"] == uid and
                    row["after"]["group_uids"] == (row["a"] if nested else []) and
                    all((x != y) == nested for x, y in zip(row["a"], row["b"], strict=True)), name+" path")
        else:
            require(row == start and frames[name] == frames["before"], name+" baseline")
        peers = [s["peer"] for s in row["sockets"] if s["kind"] == "LINK"]
        ref = plan["args"]["replacement"] if name in ("replace", "confirmed") else plan["before"]["source"]
        require(len(peers) == (name != "disconnect") and all(p["path"] == ["A", "Inner"] and
                all(p[k] == v for k, v in ref.items()) for p in peers), name+" link")
    require(frames["external"] == frames["before"] and frames["replace"] == frames["confirmed"]
            and len(set(frames.values())) == 4, "expected four different images")
    for name, value in (("blue", (0, 0, 255)), ("gray", (128, 128, 128)), ("green", (0, 255, 0))):
        require((root/(name+".png")).read_bytes() == png(value), "changed texture")
    return dict(pid=receipt["pid"], build=receipt["build"], version=receipt["version"],
                samples={name: row["samples"] for name, row in rows.items()}, restored=True)


def _record_calls(args):
    probe = Path(__file__).resolve().parents[1]/"tests"/"coverage_probe.py"
    pos = args.index("--python")
    args[pos:pos] = ["--python-expr", f"import runpy; runpy.run_path({str(probe)!r}, run_name='__main__')"]


def _background(blender, output, script, monitor=None, *, record_calls=False):
    exe = Path(blender).resolve(strict=True)
    folder = Path(output).resolve()
    folder.mkdir()
    for name in ("profile", "temp", "result"):
        (folder/name).mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("BLENDER_USER_")}
    temp = str(folder/"temp")
    env.update(BLENDER_USER_RESOURCES=str(folder/"profile"), TEMP=temp, TMP=temp, TMPDIR=temp)
    script = Path(__file__).resolve().parents[1]/"tests"/script
    args = [exe, "--background", "--factory-startup", "--disable-autoexec", "--offline-mode", "--threads", "2",
            "--python-exit-code", "1", "--python", script, "--", folder/"result"]
    if record_calls:
        _record_calls(args)
    with (folder/"console.log").open("xb") as stream:
        proc = subprocess.Popen(args, cwd=folder, env=env, stdout=stream, stderr=subprocess.STDOUT)
        try:
            if monitor:
                monitor(proc, folder)
        finally:
            code = proc.wait()
    with (folder/"exit.json").open("x") as stream:
        json.dump(dict(pid=proc.pid, code=code), stream)
    return folder, code


def _launch(blender, output, script):
    folder, code = _background(blender, output, script)
    require(code == 0, "inspect the retained host log before continuing")
    return folder


def run(blender, output, *, edit=False):
    folder = _launch(blender, output, "blender_material_edit.py" if edit else "blender_materials.py")
    return review_edit(folder) if edit else review(folder)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("--edit", action="store_true", help="第六阶段第二批，局部链接编辑与恢复")
    parser.add_argument("output")
    args = parser.parse_args()
    inspect = review_edit if args.edit else review
    print(json.dumps(inspect(args.output) if args.review else run(args.blender, args.output, edit=args.edit),
                     allow_nan=False))
