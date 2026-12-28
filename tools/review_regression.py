"""离线复核同一角色的原始读数、回归判定、分步任务及文件重开。"""

from hashlib import sha256

if __package__:
    from .run_material_test import read, require
    from .run_tasks_test import _digest
else:
    from run_material_test import read, require
    from run_tasks_test import _digest


TOOLS = ("asset_check", "rig_check", "animation_check")
GROUPS = (dict(material=2), dict(weights=2), dict(sampling=1))
STEPS = [dict(tool="quality_regression", args=dict(cases=[dict(tool=t)])) for t in TOOLS]


def _verdict(data, actual, mismatches=(), groups=GROUPS):
    require(data["total"] == len(data["items"]) == 3 and data["matched"] is (not mismatches)
            and data["status"] == ("MISMATCH" if mismatches else "MATCH")
            and data["mismatches"] == list(mismatches), "regression verdict")
    for i, (row, expected) in enumerate(zip(data["items"], actual, strict=True)):
        require(row["tool"] == TOOLS[i] and row["index"] == i and row["actual"] == expected
                and row["matched"] is (i not in mismatches), "case "+TOOLS[i])
        counts = {k: v for k, v in row["violations"].items() if v}
        require(counts == (groups[i] if expected == "FAIL" else {}), "violations "+TOOLS[i])
        require(row["total"] == (0 if expected == "EMPTY" else (1, 2, 1)[i]), "scope")
    return list(actual)


def _task(data, key, state, matches, baseline):
    status = data["task"]
    n = len(matches)
    code = {"TIMED_OUT": "TIMEOUT", "INVALIDATED": "FILE_RELOAD"}.get(state)
    require(status["run_id"] == key and status["terminal"] and status["state"] == state
            and status["dispatch"] == "MANUAL" and status["total"] == 3 and status["progress"] == n/3
            and status["completed"] == data["total"] == len(data["items"]) == n
            and data["complete"] is (state == "SUCCEEDED") and data["integrity_verified"]
            and (status["error"]["code"] if status["error"] else None) == code, "task "+key)
    require([x.get("matches") for x in data["items"]] == matches
            and data["matches"] is (None if matches[0] is None else all(matches)), "recheck "+key)
    checksum = _digest([key, STEPS, float(status["deadline_seconds"])])
    for i, item in enumerate(data["items"]):
        result = item["data"]
        require(item["index"] == i and item["tool"] == "quality_regression"
                and result["matched"] and result["status"] == "MATCH" and result["total"] == 1
                and result["items"] == [dict(baseline["items"][i], index=0)], "saved result "+key)
        checksum = _digest([checksum, dict(index=i, tool=item["tool"], data=result)])
    require(checksum == status["result_digest"], "task digest "+key)


def combined(path):
    src = path/"result"
    r = read(src/"receipt.json")
    require(read(path/"exit.json") == dict(code=0, pid=r["pid"]) and r["before"] == r["after"]
            and r["steps"] == STEPS, "factory restoration")
    for key in ("original", "character"):
        require(sha256((src/(key+".blend")).read_bytes()).hexdigest() == r[key], "file digest "+key)
    passed, failed = ["PASS"]*3, ["FAIL"]*3
    matrix = {}
    for name, expected in (("empty", ["EMPTY"]*3), ("good", passed), ("broken", failed),
                           ("partial", ["PASS", "FAIL", "FAIL"]), ("restored", passed),
                           ("before_reload", ["PASS", "FAIL", "PASS"]), ("reopened", passed)):
        groups = ({}, dict(weights=1), {}) if name == "before_reload" else GROUPS
        matrix[name] = _verdict(r[name], expected, groups=groups)
        require([x["expected"] for x in r[name]["items"]] == expected, "expected "+name)
    _verdict(r["unexpected"], failed, (0, 1, 2))
    _verdict(r["wrong_count"], failed, (1,))
    wrong = r["wrong_count"]["items"][1]
    require([x["expected_violations"] for x in r["broken"]["items"]] == list(GROUPS)
            and wrong["expected"] == "FAIL" and wrong["expected_violations"] == dict(weights=1)
            and wrong["differing_groups"] == ["weights"], "wrong count")
    require(r["good"] == r["restored"] and r["baseline"] == r["repaired"] == r["reopened_state"],
            "restored inputs")
    original, changed = r["baseline"], r["damage"]
    require(original["material"] == ["Surface"] and original["locks"] == [True, False]
            and original["weights"] == [{"A": 1}, {"A": .5, "B": .5}, {"B": 1}]
            and original["keys"][1] == [[3, 2], "LINEAR"], "baseline")
    keys = list(original["keys"])
    keys[1] = [[3.5, 2], "LINEAR"]
    require(changed == dict(original, material=[None], weights=[{"A": 1}, {"A": .5, "B": .25}, {"B": 0}],
                            keys=keys), "controlled edits")
    for name, matches in (("prior", [True]*3), ("drift", [False]*3),
                          ("partial_recheck", [True, False, False]), ("returned", [True]*3)):
        _task(r[name], "compare", "SUCCEEDED", matches, r["good"])
    require(r["prior"] == r["returned"] and r["late"]["task"]["deadline_reached"], "late/restore")
    _task(r["late"], "late", "TIMED_OUT", [True], r["good"])
    _task(r["reload"], "reload", "INVALIDATED", [None], r["before_reload"])
    _task(r["fresh"], "fresh", "SUCCEEDED", [True]*3, r["reopened"])
    return dict(pid=r["pid"], build=r["build"], restored=True, matrix=matrix, mismatch_controls=2,
                partial_timeout=r["late"]["total"], reload=r["reload"]["task"]["state"],
                fresh=r["fresh"]["task"]["state"])
