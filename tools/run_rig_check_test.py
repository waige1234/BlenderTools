"""角色质量检查的独立工厂后台及窗口验收。--review 仅读回保留的证据。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
    from . import run_tasks_test as tasks
else:
    from run_material_test import _launch, read, require
    import run_tasks_test as tasks


def _verdict(r, status, violations):
    rows = r["items"]
    require(r["status"] == status and r["passed"] is (None if status == "EMPTY" else status == "PASS")
            and r["violations"] == dict(zip(("units", "hierarchy", "binding", "weights"), violations))
            and len(rows) == r["total"] and sum(o["passed"] is False for o in rows) == r["failed_objects"],
            "verdict "+status)
    config = {k: r[k] for k in ("scene", "uid", "rules", "max_influences", "tolerance", "scale_tolerance",
                                "sample_limit")}
    require(r["report_digest"] == tasks._digest([config, r["units"], [tasks._digest(o) for o in rows]]),
            "full report digest")
    return rows


def _issues(skin, reference, indices):
    for name, ids in zip(("unbound", "sum_anomalies", "over_limit"), indices):
        require(skin["issues"][name] == reference[name] == dict(count=len(ids), indices=ids, truncated=False),
                "evidence "+name)
    require(skin["group_counts"] == reference["group_counts"] and skin["metrics"]["unmatched_groups"] == 3
            and skin["metrics"]["affected"] == reference["affected"] == len(set().union(*indices)), "union")


def _rig(path):
    src = path/"result"
    r = read(src/"receipt.json")
    require(read(path/"exit.json") == dict(code=0, pid=r["pid"])
            and r["before"] == r["after"] and r["before_checks"] == r["after_checks"]
            and sha256((src/"original.blend").read_bytes()).hexdigest() == r["original"], "restore")
    none = (0, 0, 0, 0)
    require(not _verdict(r["empty"], "EMPTY", none), "empty")
    rig, good = _verdict(r["good"], "PASS", none)
    require(rig["metrics"] == dict(bones=6, roots=1, root_name="A", depth=4, deform_bones=5)
            and max(b["depth"] for b in r["armature"]["items"]) == 4 and r["armature"]["root_total"] == 1
            and good["bindings"][0]["weights"]["metrics"]["affected"] == 0, "rig")
    _verdict(r["units"], "FAIL", (2, 0, 0, 0))
    require(r["units"]["failed_objects"] == 0 and abs(r["good"]["units"]["metrics"]["unit_scale"]-.01) < 1e-6
            and r["good"]["units"]["metrics"]["unit_system"] == "METRIC", "units")
    _verdict(r["hierarchy"], "FAIL", (0, 3, 0, 0))
    for key, issue in (("parent", "min_bindings"), ("no_target", "max_unavailable")):
        row, = _verdict(r[key], "FAIL", (0, 0, 1, 0))
        require(row["inspected_bindings"] == 0 and row["failures"][0]["rule"] == issue
                and row["parent"]["uid"] == rig["object"]["uid"], "parent")
    strict = r["strict"]
    rows = _verdict(strict, "FAIL", (0, 0, 0, 4))
    require(rows[:2] == [rig, good] and strict["failed_objects"] == 1, "scope")
    for key, ids in (("strict", ([0, 1, 2, 7], [4, 5, 8, 9, 10, 11], [6])),
                     ("alt", ([0, 1, 2, 7], [4, 8, 11], [6, 9, 10]))):
        bad = _verdict(r[key], "FAIL", (0, 0, 0, 4))[-1]
        skin = bad["bindings"][0]["weights"]
        _issues(skin, r[key+"_reference"], ids)
        require(skin["metrics"]["peak_influences"] == 5 and r[key+"_reference"]["locked_groups"] == 3,
                "influences")
    _verdict(r["relaxed"], "PASS", none)
    require([row for p in r["pages"] for row in p["items"]] == rows
            and [p["next_offset"] for p in r["pages"]] == [1, 2, None, None]
            and all(p["report_digest"] == strict["report_digest"] for p in r["pages"]), "pagination")
    _, obj, second = _verdict(r["multi"], "FAIL", (0, 2, 4, 7))
    require(obj["bindings"][0] == rows[-1]["bindings"][0] and second["metrics"]["roots"] == 2
            and obj["bindings"][1]["object"]["uid"] == second["object"]["uid"]
            and r["binding_reference"]["total"] == obj["inspected_bindings"] == 2
            and obj["metrics"]["groups_disabled"] == 1 and obj["metrics"]["viewport_disabled"] == 1
            and obj["metrics"]["render_disabled"] == 1, "second target")
    _issues(obj["bindings"][1]["weights"], r["multi_reference"], ([0, 1, 2, 7, 8], [3, 4, 5, 6, 9, 10, 11], []))
    _, brief, other = _verdict(r["truncated"], "FAIL", (0, 2, 4, 7))
    require(brief["bindings_truncated"] and len(brief["bindings"]) == 1 and other["roots_truncated"]
            and brief["bindings"][0]["weights"]["issues"]["unbound"] == dict(count=4, indices=[0], truncated=True),
            "samples")
    ok, missing = r["quality"], r["missing"]
    require(ok["task"]["state"] == "SUCCEEDED" and ok["complete"] and ok["matches"]
            and r["batch"]["ok"] and [x["data"]["status"] for x in ok["items"]] == ["FAIL", "PASS"]
            and [x["data"] for x in ok["items"]] == [x["data"] for x in r["batch"]["results"]]
            and missing["task"]["state"] == "FAILED" and not missing["complete"] and missing["matches"]
            and missing["task"]["error"]["code"] == "NOT_FOUND" and missing["task"]["failed_index"] == 1
            and missing["items"] == ok["items"][:1], "execution")
    first = ok["items"][0]["data"]
    require(all(r[k]["integrity_verified"] for k in ("quality", "missing", "drift", "returned"))
            and [i["matches"] for i in r["drift"]["items"]] == [False, True] and r["returned"] == ok
            and first["items"] == r["changed"]["items"] and first["violations"] == r["changed"]["violations"]
            and first["report_digest"] != r["changed"]["report_digest"], "drift")
    return dict(pid=r["pid"], build=r["build"], restored=True,
                affected=[r[k+"_reference"]["affected"] for k in ("strict", "alt", "multi")])


def review(output):
    root = Path(output).resolve(strict=True)
    rig = _rig(root/"rig")
    hosts = tasks.review(root/"tasks")
    for mode in ("background", "window"):
        cases = read(root/"tasks"/mode/"result"/"receipt.json")["cases"]
        require({"quality", "missing", "rig_quality", "rig_missing"} <= cases.keys(), "required cases")
    runs = [rig, hosts["background"], hosts["window"]]
    require(len({x["pid"] for x in runs}) == 3 and len({x["build"] for x in runs}) == 1, "independent hosts")
    return dict(rig=rig, **hosts)


def run(blender, output):
    root = Path(output).resolve()
    root.mkdir()
    _launch(blender, root/"rig", "blender_rig_check.py")
    _rig(root/"rig")
    tasks.run(blender, root/"tasks")
    return review(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
