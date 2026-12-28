"""独立工厂后台及窗口的任务生命周期验收。--review 仅复核保留记录。"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
    from .run_viewport_test import launch
else:
    from run_material_test import _launch, read, require
    from run_viewport_test import launch


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _case(key, case, mode, expected):
    task = case["task"]
    count = task["completed"]
    require(task["dispatch"] == mode and task["terminal"] and task["state"] == expected and task["run_id"] == key
            and task["total"] == len(case["steps"]) and task["progress"] == count/task["total"]
            and count == len(case["items"]) == case["total"] and case["integrity_verified"]
            and case["complete"] == (expected == "SUCCEEDED") == (task["total"] == count), "status "+key)
    history = case["history"]
    require(history[0] == 0 and history[-1] == count and history == sorted(set(history)), "progress "+key)
    normalized = [dict(tool=x["tool"], args=x.get("args", {})) for x in case["steps"]]
    value = _digest([key, normalized, float(task["deadline_seconds"])])
    for i, item in enumerate(case["items"]):
        require(item["matches"] and item["index"] == i and item["tool"] == case["steps"][i]["tool"], "result")
        value = _digest([value, dict(index=i, tool=item["tool"], data=item["data"])])
    require(task["result_digest"] == value, "receipt digest "+key)


def _host(path, mode):
    src = path/"result"
    r = read(src/"receipt.json")
    require(read(path/"exit.json") == dict(code=0, pid=r["pid"]) and r["restored"] and r["cleaned"]
            and r["before"] == r["after"] and "failure" not in r, "host restoration")
    cases = r["cases"]
    expected = dict(success="SUCCEEDED", cancel="CANCELLED", expired="TIMED_OUT", failure="FAILED")
    if mode == "MANUAL":
        expected.update(empty="SUCCEEDED", simulation="SUCCEEDED")
    if "quality" in cases:  # 兼容第九阶段首批保留的历史回执。
        expected.update(quality="SUCCEEDED", missing="FAILED")
        quality = [item["data"] for item in cases["quality"]["items"]]
        missing = cases["missing"]
        require([r["status"] for r in quality] == ["FAIL", "PASS"]
                and quality[0]["items"][0]["failures"] ==
                [dict(group="geometry", rule="max_triangles", actual=12, limit=11)]
                and missing["task"]["failed_index"] == 1 and missing["task"]["error"]["code"] == "NOT_FOUND"
                and missing["total"] == 1 and missing["items"][0]["data"] == quality[0], "asset verdict")
    if "rig_quality" in cases:
        expected.update(rig_quality="SUCCEEDED", rig_missing="FAILED")
        checks = [item["data"] for item in cases["rig_quality"]["items"]]
        missing = cases["rig_missing"]
        require([r["status"] for r in checks] == ["FAIL", "PASS"]
                and checks[0]["items"][0]["failures"] ==
                [dict(group="binding", rule="min_bindings", actual=0, limit=1)]
                and missing["task"]["failed_index"] == 1 and missing["task"]["error"]["code"] == "NOT_FOUND"
                and missing["total"] == 1 and missing["items"][0]["data"] == checks[0], "rig verdict")
    if "anim_quality" in cases:
        expected.update(anim_quality="SUCCEEDED", anim_missing="FAILED")
        checks = [item["data"] for item in cases["anim_quality"]["items"]]
        missing = cases["anim_missing"]
        require([r["status"] for r in checks] == ["FAIL", "EMPTY"]
                and checks[0]["metrics"]["bindings"] == 0 and checks[1]["passed"] is None
                and missing["task"]["failed_index"] == 1 and missing["task"]["error"]["code"] == "NOT_FOUND"
                and missing["total"] == 1 and missing["items"][0]["data"] == checks[0], "animation verdict")
    if "regression" in cases:
        expected.update(regression="SUCCEEDED", reg_cancel="CANCELLED", reg_timeout="TIMED_OUT",
                        reg_failure="FAILED")
        positive, negative = [item["data"] for item in cases["regression"]["items"]]
        error = cases["reg_failure"]["task"]["error"]
        require(positive["matched"] and positive["status"] == "MATCH"
                and [x["actual"] for x in positive["items"]] == ["PASS", "FAIL", "EMPTY"]
                and negative["status"] == "MISMATCH" and negative["mismatches"] == [1, 2]
                and 0 < cases["reg_cancel"]["total"] < 9 and cases["reg_timeout"]["total"] == 0
                and cases["reg_timeout"]["task"]["deadline_reached"]
                and error["code"] == "NOT_FOUND" and error["details"]["case_index"] == 1
                and cases["reg_failure"]["task"]["failed_index"] == 1
                and cases["reg_failure"]["items"] == cases["regression"]["items"][:1], "regression cases")
    require(cases.keys() == expected.keys(), "cases")
    for key, state in expected.items():
        _case(key, cases[key], mode, state)
    require(cases["success"]["items"][2]["data"] == dict(vertices=8, polygons=6)
            and 0 < cases["cancel"]["total"] < 18 and cases["expired"]["total"] == 0
            and cases["expired"]["task"]["deadline_reached"] and cases["failure"]["total"] == 1
            and cases["failure"]["task"]["failed_index"] == 1
            and cases["failure"]["task"]["error"]["code"] == "NOT_FOUND", "lifecycle")
    if mode == "MANUAL":
        require(sha256((src/"original.blend").read_bytes()).hexdigest() == r["original"]
                and r["context"]["state"] == "INVALIDATED" and r["load"]["task"]["error"]["code"] == "FILE_RELOAD"
                and r["load"]["total"] == 1 and r["paused"]["task"]["state"] == "TIMED_OUT"
                and r["paused"]["total"] == 1 and r["drift"]["integrity_verified"]
                and r["drift"]["matches"] is False, "stale data")
        hair, cloth, caches, _ = [x["data"] for x in cases["simulation"]["items"]]
        require(all(x["data"]["total"] == 0 for x in cases["empty"]["items"])
                and cloth["total"] == 1 and r["cloth_settings"]
                and [x["dynamics"] for x in r["static"]["items"] if x["kind"] == "PARTICLE_HAIR"] == [False]
                and [x["dynamics"] for x in hair["items"] if x["kind"] == "PARTICLE_HAIR"] == [True]
                and {x["owner"]["kind"]: x["status"] for x in caches["items"]} ==
                dict(PARTICLE_SYSTEM="UNBAKED", CLOTH="UNBAKED", NODES="CONFIG_ONLY"), "simulation boundary")
    return dict(pid=r["pid"], build=r["build"], cancelled_after=cases["cancel"]["total"],
                progress=cases["success"]["history"], restored=True)


def review(output):
    root = Path(output).resolve(strict=True)
    bg = _host(root/"background", "MANUAL")
    ui = _host(root/"window", "TIMER")
    require(bg["pid"] != ui["pid"] and bg["build"] == ui["build"], "independent hosts")
    return dict(background=bg, window=ui, restored=True)


def run(blender, output):
    root = Path(output).resolve()
    root.mkdir()
    _launch(blender, root/"background", "blender_tasks.py")
    launch(blender, root/"window", tasks=True)
    return review(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--blender")
    options.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    print(json.dumps(review(args.output) if args.review else run(args.blender, args.output), allow_nan=False))
