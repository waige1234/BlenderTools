"""比较 exchange_fixture.read 的值快照。按源世界位置关联顶点，时间配对由调用方确定。"""

from math import dist, isfinite


def _stats(rows, tolerance, timed=False):
    result = dict(max=None, index=None, count=0, violations=0)
    if timed:
        result.update(frame=None, received_frame=None)
    for index, error, *frames in rows:
        if not isfinite(error):
            raise ValueError("non-finite exchange error")
        result["count"] += 1
        result["violations"] += error > tolerance
        if result["max"] is None or error > result["max"]:
            result.update(index=index, max=error)
            if timed:
                result["frame"], result["received_frame"] = frames
    return result


def _map(source, received, tolerance, issues):
    # 只用静止几何。不能为降低动画误差在运动过程中重配顶点。
    mapping = []
    if any(dist(a, b) <= tolerance for i, a in enumerate(source) for b in source[:i]):
        issues.append("AMBIGUOUS_SOURCE")
    for p in received:
        indices = [i for i, q in enumerate(source) if dist(p, q) <= tolerance]
        mapping.append(indices[0] if len(indices) == 1 else None)
        if not indices:
            issues.append("UNMAPPED_VERTEX")
        elif len(indices) > 1:
            issues.append("AMBIGUOUS_VERTEX")
    if not set(range(len(source))) <= set(mapping):
        issues.append("MISSING_VERTEX")
    return mapping


def _faces(sample, mapping):
    # 同一有向多边形允许循环换起点，反转绕序视为拓扑变化。UV 随面角一起转动。
    rows = []
    uvs = sample["uv"]
    has_uv = len(uvs) == len(sample["faces"])
    for j, face in enumerate(sample["faces"]):
        if len(face) < 3 or any(not 0 <= i < len(mapping) for i in face):
            return None
        mapped = [mapping[i] for i in face]
        if len(set(mapped)) != len(face):
            return None
        k = mapped.index(min(mapped))
        corners = uvs[j] if has_uv and len(uvs[j]) == len(face) else []
        rows.append((mapped[k:]+mapped[:k], corners[k:]+corners[:k]))
    return sorted(rows)


def _geometry(a, b, out, tolerance):
    mapping = out["mapping"]
    src = _faces(a, range(len(a["vertices"]))) if out["matched"] else None
    dst = _faces(b, mapping) if out["matched"] else None
    topology = bool(src and dst and [f for f, _ in src] == [f for f, _ in dst])
    if topology and out["split"]:
        # 不把新增的孤立重合点当作面角拆点。
        used = {i for face in b["faces"] for i in face}
        topology = all(i in used or mapping.count(j) == 1 for i, j in enumerate(mapping))
    errors = []
    if topology and all(uv for _, uv in src+dst):
        for (face, before), (_, after) in zip(src, dst, strict=True):
            errors.extend((i, dist(u, v)) for i, u, v in zip(face, before, after, strict=True))
    result = _stats(errors, tolerance)
    out["rest"]["uv"] = result
    out.update(topology=topology, uv=bool(errors) and not result["violations"])


def _skeleton(a, b, out, tolerance):
    src, dst = a["bones"], b["bones"]
    names = [row["name"] for row in src]
    by_name = {row["name"]: row for row in dst}
    common = set(names) & by_name.keys()
    aliases = {name: name for name in common}
    # read 已按根和末段识别角色。只对这两节允许改名，优先保留原有名称匹配。
    for left, right in zip(src[:2], dst[:2]):
        if left["name"] not in common and right["name"] not in common:
            aliases[right["name"]] = left["name"]
    roles = {before: by_name[after] for after, before in aliases.items()}
    pairs = [(i, row, roles[row["name"]]) for i, row in enumerate(src) if row["name"] in roles]
    out["names"] = len(common) == len(src) == len(dst)
    parents = {**aliases, None: None}
    out["hierarchy"] = (bool(pairs) and len(roles) == len(pairs) == len(src) == len(dst)
                        and all(y["parent"] in parents and x["parent"] == parents[y["parent"]]
                                for _, x, y in pairs))
    out["binding"] = bool(a["bound"] and b["bound"])
    for key in ("head", "tail"):
        out["rest"][key] = _stats(((i, dist(x[key], y[key])) for i, x, y in pairs), tolerance)
    out["rest"]["length"] = _stats(((i, abs(dist(x["head"], x["tail"])-dist(y["head"], y["tail"])))
                                    for i, x, y in pairs), tolerance)

    errors = []
    if out["matched"] and len(a["weights"]) == len(a["vertices"]) and len(b["weights"]) == len(b["vertices"]):
        for j, i in enumerate(out["mapping"]):
            source = a["weights"][i]
            actual = {aliases.get(k, k): w for k, w in b["weights"][j].items()}
            difference = max((abs(source.get(k, 0)-actual.get(k, 0)) for k in source.keys() | actual.keys()),
                             default=0.)
            errors.append((i, difference))
    result = _stats(errors, tolerance)
    out["rest"]["weights"] = result
    out["weights"] = bool(errors) and not result["violations"]


def _measure(pairs, mapping, tolerance):
    results = dict(frames=len(pairs))
    for key in ("root", "head", "tail"):
        rows = ((None, dist(x[key], y[key]), x["frame"], y["frame"]) for x, y in pairs)
        results[key] = _stats(rows, tolerance, timed=True)
    vertices = ((i, dist(x["vertices"][i], y["vertices"][j]), x["frame"], y["frame"])
                for x, y in pairs for j, i in enumerate(mapping))
    results["vertices"] = _stats(vertices, tolerance, timed=True)
    return results


def compare(source, received, *, tolerance=2e-5):
    """最大误差按世界距离、UV 距离或单个权重绝对差统计。无可比数据时 max 为 None。

    mapping 按接收顶点列出源索引。按源帧分组，保留接收帧标签。骨长与末端分别量化，
    不假定导入器保留了叶骨长度。格式特定的通过标准在验收调用方判定。
    """
    if type(tolerance) not in (int, float) or not isfinite(tolerance) or tolerance < 0:
        raise ValueError("expected non-negative finite tolerance")
    pairs = list(zip(source["samples"], received["samples"], strict=True))
    if not pairs:
        raise ValueError("expected paired samples")
    issues = []
    a, b = source["vertices"], received["vertices"]
    mapping = _map(a, b, tolerance, issues)
    matched = bool(a) and not issues
    order = list(dict.fromkeys(mapping))
    out = dict(tolerance=tolerance, matched=matched, mapping=mapping, rest={},
               split=matched and len(order) < len(mapping), reordered=matched and order != list(range(len(a))))
    out["rest"]["vertices"] = _stats(((i, dist(a[i], b[j])) for j, i in enumerate(mapping) if i is not None),
                                     tolerance)
    _geometry(source, received, out, tolerance)
    _skeleton(source, received, out, tolerance)
    for field in ("topology", "uv", "weights", "binding", "names", "hierarchy"):
        if not out[field]:
            issues.append(field.upper())
    if any(len(x["vertices"]) != len(a) or len(y["vertices"]) != len(b) for x, y in pairs):
        issues.append("SAMPLE_VERTEX_COUNT")
        matched = False
    groups = dict(all=pairs, integer=[], subframe=[])
    for x, y in pairs:
        group = "integer" if float(x["frame"]).is_integer() else "subframe"
        groups[group].append((x, y))
    for label, rows in groups.items():
        out[label] = _measure(rows, mapping if matched else [], tolerance)
    out.update(issues=list(dict.fromkeys(issues)), sampled_frames=[[x["frame"], y["frame"]] for x, y in pairs])
    return out
