"""等输入基准的固定规格与离线校验。只依赖标准库。"""

from hashlib import sha256
import json
from statistics import median


SIZES = (1, 65, 513)
ROUTES = ("rna", "shortcut", "call", "batch")
ROUNDS = 24
WARMUP = 4
PAGE = 8


def require(condition, label):
    if not condition:
        raise ValueError(label)


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf8")


def digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                             separators=(",", ":")).encode("utf8")).hexdigest()


def workload(count):
    page = dict(offset=count//2, limit=PAGE)
    return [
        dict(tool="scene", args=dict(fields=["scene", "layer", "frame", "mode", "types"])),
        dict(tool="objects", args=dict(scope="SCENE", type="MESH", fields=["name", "type", "data"], **page)),
        dict(tool="mesh", args=dict(fields=["vertices", "edges", "polygons", "users", "shared", "objects"], **page)),
    ]


def order(i):
    start = i % len(ROUTES)
    return ROUTES[start:]+ROUTES[:start]


def envelopes(data, route):
    replies = [dict(ok=True, data=x) for x in data]
    if route != "batch":
        return replies
    items = [dict(index=i, tool=k, status="ok", **r)
             for i, (k, r) in enumerate(zip(("scene", "objects", "mesh"), replies, strict=True))]
    return [dict(ok=True, atomic=False, requested=3, completed=3, results=items)]


def check_data(data, count):
    scene, objects, mesh = data
    require(scene == dict(scene="Scene", layer="ViewLayer", frame=1, mode="OBJECT",
                          types={"MESH": count, "CAMERA": 1, "LIGHT": 1}), "scene fields")
    offset = count//2
    stop = offset+PAGE
    page = dict(total=count, offset=offset, limit=PAGE, next_offset=stop if stop < count else None,
                truncated=stop < count)
    names = ["Cube" if n == 0 else f"共享_{n:04d}" for n in range(offset, min(stop, count))]
    require(objects == dict(scope="SCENE", **page, items=[dict(name=n, type="MESH", data="Cube")
                                                       for n in names]), "object page")
    refs = mesh["objects"]["items"]
    uids = [x["uid"] for x in refs]
    require(len(uids) == len(names) == len(set(uids)) and all(type(x) is int and x > 0 for x in uids),
            "owner ids")
    owners = [dict(name=n, uid=uid, library_uid=None) for n, uid in zip(names, uids)]
    require(mesh == dict(vertices=8, edges=12, polygons=6, users=count, shared=count > 1,
                         objects=dict(**page, items=owners)), "shared mesh")


def review_samples(samples):
    require([item["count"] for item in samples] == list(SIZES), "workload sizes")
    results = {}
    for group in samples:
        count, data, rows = group["count"], group["data"], group["records"]
        require(group["steps"] == workload(count) and group["before"] == group["after"], "inputs or state")
        check_data(data, count)
        require([(r["round"], r["route"]) for r in rows] ==
                [(i, k) for i in range(ROUNDS) for k in order(i)], "unbalanced repeats")
        metrics = {}
        for route in ROUTES:
            selected = [r for r in rows if r["route"] == route]
            expected = envelopes(data, route)
            length = sum(len(encode(x)) for x in expected)
            fingerprint = digest(expected)
            for r in selected:
                require(r["digest"] == fingerprint and r["bytes"] == length, "payload drift "+route)
                require(all(type(r[k]) is int and r[k] > 0 for k in ("ns", "encode_ns")), "invalid timing")
            times = [r["ns"] for r in selected]
            metrics[route] = dict(median_us=median(times)/1000, worst_us=max(times)/1000,
                                  encode_us=median(r["encode_ns"] for r in selected)/1000,
                                  bytes=length, responses=len(expected))
        # 跨进程只忽略会话 UID。其余字段、顺序、类型都要一致。
        stable = json.loads(encode(data))
        for owner in stable[2]["objects"]["items"]:
            del owner["uid"]
        results[str(count)] = dict(routes=metrics, data_bytes=len(encode(data)), digest=digest(data),
                                   semantic=digest(stable))
    return results
