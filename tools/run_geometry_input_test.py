"""独立 Blender 后台验证局部几何节点输入调整，或离线重算坐标和复核恢复记录。"""

import argparse
from itertools import product
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
    from .run_geometry_nodes_test import BASE, attr
else:
    from run_material_test import _launch, read, require
    from run_geometry_nodes_test import BASE, attr


CHANGES = {"size": 1, "literal": 2, "rebind": 2, "scale": 5, "alternate": 5, "realized": 3,
           "steps": 6, "offset": 7, "color": 8}
ERRORS = dict(no_change="NO_CHANGE", missing="ATTRIBUTE_NOT_FOUND", type="UNSAFE_ATTRIBUTE",
              domain="UNSAFE_ATTRIBUTE", non_field="NOT_FIELD", by_name="NOT_FOUND", group="IDENTITY_MISMATCH",
              boolean="INVALID_ARGUMENT", animated="ANIMATED_INPUT", prior_stack="ATTRIBUTE_SCOPE",
              tamper="STALE_PLAN", peer_stale="STALE_PLAN", cancel="CANCELLED")
CONFLICTS = ("target", "peer", "inactive_value", "mesh", "tree", "time", "new_user", "order",
             "during_write", "late_preview")


def expected(name):
    scales = {"scale": [1, 2, 3], "alternate": [3, 1, 2], "realized": [3, 1, 2], "size": [2]*3}
    coords = []
    for (x, y, z), size in zip(BASE, scales.get(name, [1]*3)):
        h = size/2
        if name == "offset":
            x, y, z = x+1, y+2, z+3
        for i, j, k in product((-h, 0, h) if name == "steps" else (-h, h), (-h, h), (-h, h)):
            coords.append([x+i, y+j, z+k])
    return sorted(coords)


def check_case(name, row, cases, change):
    start = cases["start"]
    require(all(row[k] == start[k] for k in ("peer", "other", "group", "control")), name+" shared")
    result, actual = row["result"], row["observed"]
    coords = expected(name)
    bounds = dict(min=list(map(min, zip(*coords))), max=list(map(max, zip(*coords))))
    full = result["expanded"]
    require(full["complete"] and full["world_bounds"] == bounds and result["original"] == start["result"]["original"]
            and full["vertices"] == len(coords) and full["polygons"] == len(actual["faces"]) ==
            (30 if name == "steps" else 18) and coords == actual["vertices"], name+" geometry")
    real = name == "realized"
    require(result["instances"] == len(actual["matrices"]) == (0 if real else 3)
            and result["direct"]["vertices"] == len(actual["direct"]) == (24 if real else 0), name+" realization")
    field = attr(row["field"], "from_input")
    values = {"literal": [4.5]*3, "rebind": [3, 1, 2], "realized": [1]*4}.get(name, [1, 2, 3])
    require(field["domain"] == ("POINT" if real else "INSTANCE") and field["samples"] == values
            and field["stats"]["mean"] == (4.5 if name == "literal" else 2), name+" field")
    pigment = attr(row["color"], "pigment")
    require(pigment["domain"] == "FACE" and pigment["samples"] ==
            [[1, 0, 0, 1] if name == "color" else [0, 0, 1, 1]]*4, name+" color")
    if not change:
        return
    plan, after = change["plan"], change["after"]
    base = cases[{"alternate": "scale", "realized": "alternate"}.get(name, "start")]
    idx = CHANGES[name]
    old, new = base["inputs"]["items"], row["inputs"]["items"]
    require([i for i, (a, b) in enumerate(zip(old, new, strict=True)) if a != b] == [idx]
            and new[idx]["identifier"] == plan["args"]["identifier"] and plan["group"]["users"] == 2
            and plan["modifier_users"] == plan["data_users"] == 2 and plan["status"] == "READY"
            and plan["args"]["uid"] == result["object"]["uid"] and plan["group"]["uid"] ==
            row["other"]["group"]["uid"] == row["inputs"]["group"]["uid"], name+" isolated")
    for key, observed in (("original", old[idx]), ("requested", new[idx])):
        saved = plan[key]
        require(saved["value"] == observed["stored"] and saved["use_attribute"] ==
                (observed["source"] == "ATTRIBUTE") and
                (not saved["use_attribute"] or saved["attribute_name"] == observed["attribute"]), name+" value")
    if name in ("scale", "alternate", "rebind"):
        require(plan["binding"] == dict(domain="POINT", count=3, data_type="FLOAT",
                name="strength" if name == "scale" else "alternate"), name+" source")
    for k in ("direct", "expanded", "instances"):
        require(plan["before"][k] == base["result"][k] and after[k] == result[k], name+" readback")
    for k, flag, changes in (("geometry_id", "geometry_changed", ("size", "scale", "alternate", "realized",
                                                                 "steps", "offset")),
                             ("attribute_id", "attributes_changed", ("literal", "rebind", "color", "steps", "realized"))):
        require((plan["before"][k] != after[k]) == change[flag] == (name in changes), name+" "+flag)


def review(folder):
    folder = Path(folder).resolve(strict=True)
    data = read(folder/"result"/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=data["pid"], code=0) and data["restored"], "host")
    cases, changes, events = data["cases"], data["changes"], data["events"]
    require(set(cases) == set(CHANGES) | {"start", "after"} and set(changes) == set(CHANGES)
            and cases["start"] == cases["after"], "coverage")
    base = data["baseline"]
    require(not base["saved"] and base["mode"] == "OBJECT" and not base["selected"] and base["active"] is None
            and base["weights"] == [1, 2, 3] and base["users"] == 2, "baseline")
    start = cases["start"]
    a, b = start["inputs"]["items"][1:3]
    require(a["name"] == b["name"] and a["identifier"] != b["identifier"] and
            start["peer"]["direct"]["vertices"] == 24 and start["peer"]["object"]["uid"] !=
            start["result"]["object"]["uid"] and start["peer"]["object"]["data_uid"] ==
            start["result"]["object"]["data_uid"], "peer")
    for name, row in cases.items():
        check_case(name, row, cases, changes.get(name))
    require(all(cases["alternate"]["observed"][k] == cases["realized"]["observed"][k]
                for k in ("vertices", "faces")), "world geometry")
    require({k: v["code"] for k, v in events.items()} == dict(ERRORS, **dict.fromkeys(CONFLICTS, "RESTORE_CONFLICT"))
            and all(not events[k]["details"]["recovery_started"] and not events[k]["details"]["restored"]
                    for k in CONFLICTS) and events["cancel"]["details"]["restored"], "negative cases")
    preview = data["preview"]
    require(preview["restored"] and preview["geometry_changed"] and not preview["recovery"]
            and abs(preview["applied"]["value"]-1.23) < 1e-6, "preview")
    return dict(pid=data["pid"], version=data["version"], build=data["build"], restored=True,
                cases=len(cases), events=len(events), conflicts=len(CONFLICTS), changes=len(changes))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    root = args.output if args.review else _launch(args.blender, args.output, "blender_geometry_input_edit.py")
    print(json.dumps(review(root), allow_nan=False))
