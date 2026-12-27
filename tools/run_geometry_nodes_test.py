"""在全新后台验证几何节点，或离线核验保留的依赖图与几何结果。"""

import argparse
from itertools import product
import json
from pathlib import Path

if __package__:
    from .run_material_test import _launch, read, require
else:
    from run_material_test import _launch, read, require


CASES = ("instances", "disabled", "curves", "mixed", "realized_mixed", "realized", "points", "scaled",
         "literal", "missing", "nested", "object", "after")
BASE = [[10, -3, 2], [14, -3, 2], [10, 0, 2]]


def attr(page, name):
    row, = [r for r in page["items"] if r["name"] == name]
    return row


def counts(mesh):
    return [mesh[k] for k in ("vertices", "edges", "polygons", "loops")]


def check_case(name, row, control):
    result, observation = row["result"], row["observed"]
    raw, direct, full = result["original"], result["direct"], result["expanded"]
    nodes, inputs = row["nodes"], row["inputs"]
    first = nodes["items"][0]
    require(nodes["data_users"] == first["group"]["users"] == 2 and first["index"] == 1
            and first["modifier_uid"] == inputs["modifier_uid"] and first["group"] == inputs["group"]
            and first["show_viewport"] == (name not in ("disabled", "curves")) and first["inputs"] == 5
            and first["instance_on_points"] == first["realize_instances"] == 1
            and first["store_domains"] == dict(POINT=1, EDGE=1, FACE=1, CORNER=1), name+" stack")
    geo, size, weight, realize, keep = inputs["items"]
    require(geo["source"] == "GEOMETRY" and size["identifier"] != weight["identifier"]
            and size["name"] == weight["name"] == "Size" and size["same_name"] == weight["same_name"] == 2
            and size["default"] == 2 and size["stored"] == (2 if name == "scaled" else 1)
            and weight["default"] == .75 and weight["source"] == ("VALUE" if name == "literal" else "ATTRIBUTE")
            and realize["stored"] == (name.startswith("realized") or name == "points") and keep["stored"] == name.endswith("mixed"),
            name+" inputs")
    expected = None if name in ("missing", "literal") else dict(domain="POINT", data_type="FLOAT", count=3)
    require(weight["original_attribute"] == expected and weight["attribute"] ==
            (None if name == "literal" else "absent" if name == "missing" else "strength"), name+" binding")
    require(row["peer"] == control and row["peer"]["object"]["uid"] != result["object"]["uid"]
            and control["object"]["data_uid"] == result["object"]["data_uid"]
            and control["direct"]["bounds"] == dict(min=[-1, -1, -1], max=[5, 4, 1])
            and attr(row["control"], "from_input")["stats"] == dict(min=.75, max=.75, mean=.75), name+" peer")
    require(counts(raw) == [3, 3, 1, 3] and attr(row["raw"], "strength")["samples"] == [1, 2, 3]
            and result["evaluation"] == "VIEWPORT", name+" source")
    instances = row["instances"]
    if name == "curves":
        field = attr(row["curves"], "strength")
        require(not full["complete"] and full["warnings"] == {"NON_MESH_CURVES": 1}
                and sorted(field["samples"]) == [1, 2, 3] and result["curve_points"] == 3
                and result["curves"] == 1 and not direct["vertices"], "curve output")
        return
    if name == "points":
        field = attr(row["points"], "from_input")
        require(not full["complete"] and full["warnings"] == {"NON_MESH_POINTCLOUD": 1}
                and field["domain"] == "POINT" and field["stats"] == dict(min=1, mean=2, max=3)
                and result["pointcloud_points"] == field["count"] == 24 and "pointcloud" in result["components"]
                and not direct["vertices"] and not instances["total"], "point cloud")
        return
    if name == "object":
        require(not full["complete"] and full["warnings"] == {"OBJECT_REFERENCE": 1}
                and instances["items"][0]["id"]["uid"] == control["object"]["uid"]
                and len(observation["vertices"]) == 24, "external object coverage")
        return
    base = int(name == "disabled" or name.endswith("mixed"))
    cubes = int(name != "disabled")
    realized = int(name.startswith("realized"))
    n = 1 if name == "nested" else 3*(cubes-realized)
    require(result["instances"] == instances["total"] == n and result["references"] == int(n > 0)
            and full["visited_instances"] == len(observation["matrices"]) == (4 if name == "nested" else n),
            name+" instance counts")
    for data, copies in ((direct, realized), (full, cubes)):
        require(counts(data) == [a*base+b*copies for a, b in zip([3, 3, 1, 3], [24, 36, 18, 72])],
                name+" mesh counts")
    half = 1 if name == "scaled" else .5
    coords = sorted(BASE*base + [[x+i, y+j, z+k] for x, y, z in BASE*cubes
                                for i, j, k in product((-half, half), repeat=3)])
    lower, upper = [list(map(f, zip(*coords))) for f in (min, max)]
    require(full["complete"] and observation["vertices"] == coords and full["world_bounds"] ==
            dict(min=lower, max=upper) and len(observation["direct"]) == direct["vertices"]
            and full["bounds"] == dict(min=[v-d for v, d in zip(lower, BASE[0])],
                                       max=[v-d for v, d in zip(upper, BASE[0])]), name+" coordinates")
    if n == 3:
        require(instances["kinds"] == {"GEOMETRY": 3} and instances["used_references"] == 1
                and sorted(item["world_matrix"] for item in instances["items"]) == observation["matrices"]
                and all(item["reference_path"] == [0] and item["reference_users"] == 3
                        and counts(item["mesh"]) == [8, 12, 6, 24] for item in instances["items"]), name+" matrices")
        require(sorted([[axis[3] for axis in item["matrix"][:3]] for item in instances["items"]]) ==
                [[0, 0, 0], [0, 3, 0], [4, 0, 0]] and "instances" in result["components"], name+" local space")
        value = attr(row["attrs"], "from_input")
        require(value["domain"] == "INSTANCE" and value["storage_domain"] == "POINT" and
                value["samples"] == {"literal": [4.5]*3, "missing": [0]*3}.get(name, [1, 2, 3]), name+" field")


def review(folder):
    folder = Path(folder).resolve(strict=True)
    receipt = read(folder/"result"/"receipt.json")
    require(read(folder/"exit.json") == dict(pid=receipt["pid"], code=0) and receipt["restored"], "host")
    cases = receipt["cases"]
    start = cases["instances"]
    baseline = receipt["baseline"]
    require(not baseline["saved"] and baseline["mode"] == "OBJECT" and baseline["frame"] == 1
            and not baseline["selected"] and baseline["active"] is None and baseline["users"] == 2
            and baseline["weights"] == [1, 2, 3], "baseline")
    require(set(cases) == set(CASES) and start == cases["after"] and
            receipt["unassigned"]["items"][0]["missing_group"], "coverage")
    for name in CASES:
        check_case(name, cases[name], start["peer"])
    for source, target in (("instances", "realized"), ("mixed", "realized_mixed"), ("nested", "realized")):
        a, b = cases[source], cases[target]
        require(all(a["observed"][k] == b["observed"][k] for k in ("vertices", "faces")) and
                all(a["result"]["expanded"][k] == b["result"]["direct"][k] for k in ("bounds", "world_bounds")),
                source+" changed on realization")
    shallow = start["shallow"]["expanded"]
    nested = cases["nested"]
    require(shallow["warnings"] == {"DEPTH_LIMIT": 3} and not shallow["complete"] and
            start["page"]["items"] == start["instances"]["items"][1:2] and start["page"]["next_offset"] == 2
            and nested["instances"]["items"][0]["instances"] == nested["children"]["total"] == 3
            and all(i["world_matrix"] is None and i["reference_path"] == [0, 0]
                    for i in nested["children"]["items"]) and nested["faces"]["items"][0]["count"] == 6, "reference path")
    for domain, n, v in (("FACE", 6, 7), ("EDGE", 12, 8), ("CORNER", 24, 9)):
        for page, factor in ((start["prototype"], 1), (cases["realized"]["mesh"], 3)):
            item = attr(page, domain.lower()+"_tag")
            require(item["domain"] == domain and item["count"] == factor*n and
                    item["stats"] == dict(min=v, mean=v, max=v), domain)
    sample = attr(cases["realized"]["slice"], "from_input")
    require(sample["domain"] == "POINT" and sample["count"] == 24 and sample["samples"] == [1]+[2]*8+[3]
            and sample["stats"] == dict(min=1, mean=2, max=3) and sample["next_sample_offset"] == 17, "point field")
    return dict(pid=receipt["pid"], version=receipt["version"], build=receipt["build"], restored=True,
                cases={k: [v["result"]["direct"]["vertices"], v["result"]["instances"],
                           len(v["observed"]["vertices"])] for k, v in cases.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--blender")
    modes.add_argument("--review", action="store_true")
    parser.add_argument("output")
    args = parser.parse_args()
    folder = args.output if args.review else _launch(args.blender, args.output, "blender_geometry_nodes.py")
    print(json.dumps(review(folder), allow_nan=False))
