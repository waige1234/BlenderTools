"""工厂副本验证资产检查，另用后台和窗口验证任务状态。--review 只读历史证据。"""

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


def _check(r, verdict, failed):
    rows = r["items"]
    require(len(rows) == r["total"] and r["status"] == verdict and r["failed_objects"] == failed
            and r["passed"] is (None if verdict == "EMPTY" else verdict == "PASS")
            and sum(not row["passed"] for row in rows) == failed, "verdict "+verdict)
    config = {k: r[k] for k in ("scene", "source", "uid", "rules", "uv_layer", "epsilon")}
    require(r["report_digest"] == tasks._digest([config, [tasks._digest(row) for row in rows]]), "all rows")
    for row in rows:
        require(row["passed"] == (not row["failures"]), "row status")
        for issue in row["failures"]:
            rule = issue["rule"]
            limit, actual = r["rules"][rule], row["metrics"][rule[4:]]
            require(limit == issue["limit"] and actual == issue["actual"]
                    and (actual < limit if rule.startswith("min_") else actual > limit), "threshold")
    return rows


def _assets(path):
    src = path/"result"
    r = read(src/"receipt.json")
    require(read(path/"exit.json") == dict(code=0, pid=r["pid"])
            and r["before"] == r["after"] and r["fixture"] == r["after_checks"]
            and r["edit"]["error"]["code"] == "WRONG_MODE"
            and r["original"] == sha256((src/"original.blend").read_bytes()).hexdigest(), "restoration")
    require(not _check(r["empty"], "EMPTY", 0), "no meshes")
    good, = _check(r["good"], "PASS", 0)
    require(_check(r["single"], "PASS", 0) == [good] and good["uv"] == "GameUV"
            and good["metrics"]["mesh_objects"] == 1 and good["metrics"]["uv_layers"] == 2, "good")
    _check(r["relaxed"], "PASS", 0)
    _check(r["default"], "FAIL", 4)
    for key, rule in (("missing_uv", "max_missing_uv"), ("lightmap", "max_zero_area_faces")):
        row, = _check(r[key], "FAIL", 1)
        require([v["rule"] for v in row["failures"]] == [rule], "UV layer")
    strict = r["strict"]
    rows = _check(strict, "FAIL", 4)
    require(rows[0] == good and strict["total"] == 5 and strict["unique_meshes"] == 4
            and strict["violations"] == dict(geometry=6, uv=6, material=5, sharing=3)
            and r["default"]["violations"] == dict(geometry=3, uv=4, material=3, sharing=0), "counts")
    expected = {
        "A_Game": set(),
        "B_Shared": {"zero_area_faces", "outside_loops", "slots", "mesh_objects", "material_objects"},
        "C_Override": {"zero_area_faces", "outside_loops", "slots", "mesh_objects", "empty_slots", "unassigned_faces"},
        "D_Broken": {"vertices", "triangles", "ngons", "isolated_vertices", "degenerate_faces",
                     "missing_uv", "unassigned_faces"},
        "E_Blank": {"faces", "missing_uv"},
    }
    require({row["object"]["name"]: {f["rule"][4:] for f in row["failures"]} for row in rows} == expected
            and _check(r["empty_mesh"], "FAIL", 1) == r["default"]["items"][-1:]
            and rows[-1]["metrics"]["outside_loops"] is None and len(rows[-1]["skipped"]) == 3, "asset rules")
    a, b = rows[1:3]
    users = r["users"]
    require(a["object"]["data_uid"] == b["object"]["data_uid"]
            and a["metrics"]["mesh_objects"] == b["metrics"]["mesh_objects"] == 2
            and a["metrics"]["material_objects"] == users["effective_objects"] == 2
            and users["effective_slots"] == 3 and users["overridden"] == 2
            and any(not item["in_scene"] and item["effective"] for item in users["items"])
            and a["most_used_material_uid"] == users["material"]["uid"]
            and b["metrics"]["material_objects"] == 1 and r["slots"]["empty"] == 1
            and r["slots"]["items"][0]["link"] == "OBJECT" and r["slots"]["items"][0]["faces"] == 1, "owners")
    pages = r["pages"]
    require([row for p in pages for row in p["items"]] == rows
            and [p["next_offset"] for p in pages] == [2, 4, None, None]
            and all(p["report_digest"] == strict["report_digest"] and p["status"] == "FAIL"
                    and p["violations"] == strict["violations"] for p in pages), "pages")
    require(r["new_page"]["items"] == rows[:1] and r["new_page"]["violations"] == strict["violations"]
            and r["new_page"]["report_digest"] != strict["report_digest"]
            and [r[k]["matches"] for k in ("baseline", "changed", "returned")] == [True, False, True]
            and all(r[k]["integrity_verified"] for k in ("baseline", "changed", "returned")), "off-page drift")
    require(r["batch"]["ok"] and [x["data"]["status"] for x in r["batch"]["results"]] == ["FAIL", "PASS"],
            "batch")
    return dict(pid=r["pid"], build=r["build"], failed=strict["failed_objects"], violations=strict["violations"],
                restored=True)


def review(output):
    root = Path(output).resolve(strict=True)
    assets = _assets(root/"assets")
    hosts = tasks.review(root/"tasks")
    for mode in ("background", "window"):
        cases = read(root/"tasks"/mode/"result"/"receipt.json")["cases"]
        require("quality" in cases and "missing" in cases, "asset tasks required")
    runs = [assets, hosts["background"], hosts["window"]]
    require(len({x["pid"] for x in runs}) == 3 and len({x["build"] for x in runs}) == 1, "independent hosts")
    return dict(assets=assets, **hosts)


def run(blender, output):
    root = Path(output).resolve()
    root.mkdir()
    _launch(blender, root/"assets", "blender_assets.py")
    _assets(root/"assets")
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
