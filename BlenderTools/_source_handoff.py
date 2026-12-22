"""源姿势补采的选档、预算和单片段交接。交接不携带网格或整条探测轨迹。"""

from math import hypot, isfinite, pi

from ._core import QueryError, checked
from ._exchange_bundle import valid_name
from ._plans import digest
from ._queries import _invalid
from ._source_refine import refine
from ._source_samples import capture

_STRIDE = 16
_LIMITS = dict(angle_rad=pi, position_m=1e6, skin_m=1e6, shape=10.)


def _number(value):
    return type(value) in (int, float) and -1e30 <= value <= 1e30 and isfinite(value)


def _options(row):
    return (type(row) is dict and row.keys() == _LIMITS.keys() | {"max_keys"}
            and type(row["max_keys"]) is int and 0 <= row["max_keys"] <= 256
            and all(_number(row[k]) and 1e-6 <= row[k] <= limit for k, limit in _LIMITS.items()))


def profiles(value, subdivisions):
    if (subdivisions != 8 or type(value) is not dict or not 1 <= len(value) <= 4
            or not all(valid_name(name) and _options(row) for name, row in value.items())
            or len({name.lower() for name in value}) != len(value)):
        _invalid("adaptive", "须配合 subdivisions=8 提供 1 至 4 档，逐档指定 angle_rad、position_m、"
                 "skin_m、shape 的正容限及 0 至 256 的整数 max_keys")
    return {name: row.copy() for name, row in value.items()}


def collect(bpy, scene, layer, rig, mesh, plan):
    """在场景原时钟上逐段求值。同段的所有容限使用完全相同的源读数。"""
    outputs = {label: {} for label in plan["adaptive"]}
    count = 0
    for clip in checked(plan["clips"]):
        ref, samples = capture(bpy, scene, layer, rig, mesh, clip, _STRIDE)
        root = ref["root"]
        shape = plan["reference"]["shape_animated"]
        if not shape and any(row["shape"] for row in checked(samples)):
            raise QueryError("UNSUPPORTED_SOURCE", "非零形态须具备已绑定的动画通道")
        for label, options in checked(plan["adaptive"].items()):
            indices, stats = refine(ref, samples, _STRIDE, options)
            count += len(indices)*(3+4*(len(ref["bones"])-1)+int(shape))
            if count > 32768:
                raise QueryError("SOURCE_BUDGET", "本次交接补采标量键合计超过 32768")
            selected = []
            for i in checked(indices):
                row = samples[i]
                rotations = {k: v for k, v in row["rotations"].items() if k != root}
                selected.append(dict(frame=row["frame"], root=row["root"], rotations=rotations, shape=row["shape"]))
            outputs[label][clip["name"]] = dict(root=root, shape=shape, stride=_STRIDE, options=options,
                                                 stats=stats, samples=selected)
        del samples
    return outputs


def attach(handoffs, outputs):
    result = {}
    for label, clips in checked(outputs.items()):
        result[label] = {}
        for name, data in checked(clips.items()):
            meta = dict(handoffs[name]["meta"], adaptive=data)
            if not valid(meta):
                raise QueryError("UNSUPPORTED_SOURCE", "补采结果与源片段不符")
            result[label][name] = dict(meta=meta, digest=digest(meta))
    return result


def _stats(stats, base, count, options):
    if (type(stats) is not dict or stats.keys() != {"inserted", "baseline", "probes", "triggers",
                                                   "before", "after", "model"}):
        return False
    for key, target in (("inserted", count), ("baseline", base), ("probes", (base-1)*_STRIDE+1)):
        if type(stats[key]) is not int or stats[key] != target:
            return False
    for key in ("before", "after", "model", "triggers"):
        values = stats[key]
        if (type(values) is not dict or values.keys() != _LIMITS.keys()
                or any(not _number(x) or x < 0 for x in values.values())):
            return False
    triggers = stats["triggers"]
    return (all(type(n) is int for n in triggers.values()) and sum(triggers.values()) == count
            and all(stats["after"][k] <= options[k] for k in _LIMITS))


def _vector(v, size):
    return type(v) is list and len(v) == size and all(map(_number, v))


def valid(meta):
    """调用者统一捕获字段缺失等异常。只接受 1/128 源帧上的严格递增新增时刻。"""
    data = meta["adaptive"]
    if (meta["subdivisions"] != 8 or type(data) is not dict
            or data.keys() != {"root", "shape", "stride", "options", "stats", "samples"}
            or type(data["stride"]) is not int or data["stride"] != _STRIDE
            or data["shape"] is not meta["shape_animated"] or not _options(data["options"])):
        return False
    rows, root = data["samples"], data["root"]
    leaves = meta["tails"].keys()
    base = (meta["end"]-meta["start"])*8+1
    if (type(root) is not str or not root or root in leaves
            or meta["parents"] != {root: None, **dict.fromkeys(leaves, root)}
            or type(rows) is not list or len(rows) > data["options"]["max_keys"]
            or base > 2049 or len(rows)*(3+4*len(leaves)+int(data["shape"])) > 32768
            or not _stats(data["stats"], base, len(rows), data["options"])):
        return False
    previous = meta["start"]
    for item in checked(rows):
        if type(item) is not dict or item.keys() != {"frame", "root", "shape", "rotations"}:
            return False
        t, rotations = item["frame"], item["rotations"]
        if (not _number(t) or not previous < t < meta["end"] or t*8 % 1 == 0 or t*8*_STRIDE % 1
                or not _vector(item["root"], 3) or not _number(item["shape"])
                or (not data["shape"] and item["shape"] != 0)
                or type(rotations) is not dict or rotations.keys() != leaves
                or any(not _vector(q, 4) or abs(hypot(*q)-1) > 1e-6 for q in rotations.values())):
            return False
        previous = t
    return True
