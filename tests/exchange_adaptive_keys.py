"""独立复核三骨样本的校时原键、十二通道同步补采和世界姿势读数。"""

from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import json
from math import atan2, dist, floor, hypot, isfinite
from pathlib import Path


_spec = spec_from_file_location("exchange_rotation_keys", Path(__file__).with_name("exchange_rotation_keys.py"))
_keys = module_from_spec(_spec)
_spec.loader.exec_module(_keys)
_check, _single = _keys._check, _keys._single

# 与独立样本中的骨名、通道及交接计划的排序相符。非目标曲线只允许校时。
_ROOT = tuple(("rig", 'pose.bones["Root"].location', i) for i in range(3))
_SIDE = tuple(("rig", 'pose.bones["Side"].rotation_quaternion', i) for i in range(4))
_SHAPE = ("shape", 'key_blocks["Rise"].value', 0)
_TARGETS = (*_ROOT, *_SIDE, *_keys._TIP, _SHAPE)


def _digest(data):
    return sha256(json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()).hexdigest()


def _plan(base, run, handoff):
    meta = handoff["meta"]
    adaptive = meta["adaptive"]
    plain = {k: v for k, v in meta.items() if k != "adaptive"}
    _check(handoff == dict(meta=meta, digest=_digest(meta)) and
           base["request"]["handoff"] == dict(meta=plain, digest=_digest(plain)),
           "交接摘要错误或两档不属于同一片段")
    _check(base["policy"] == "CONFORM_CLIP" and base["background"] is True
           and "rotation" not in base["timing"] and "adaptive" not in base["timing"]
           and meta["parents"] in ({"Root": None, "Tip": "Root", "Side": "Root"},
                                    {"Root": None, "Tip": "Root", "Side": "Tip"})
           and adaptive["root"] == "Root" and adaptive["shape"] is meta["shape_animated"] is True,
           "基准计划、骨架或形态动画不符")
    timing = base["timing"]
    stats = run["timing"]["adaptive"]
    request = dict(base["request"], handoff=handoff)
    owned = stats.get("clock", {}).get("envelope")
    if owned:
        request.update(source_corners=run["request"]["source_corners"], integer_preview=False)
    elif "clock" in stats:
        request.update(pulse_centers=[meta["start"]+5.125], integer_preview=False)
    if "corner_modifiers" in stats.get("clock", {}):
        holds, linear = ([4.25], [4.125]) if meta["start"] == 1 else ([14.75, 15.], [14.875])
        request["corner_frames"] = [dict(bone=b, holds=holds, linear=linear) for b in ("Root", "Tip", None)]
    if "ramp" in stats and not owned:
        request["ramp_scale"] = run["request"]["ramp_scale"]
    _check(_digest(run) == _digest(dict(base, request=request, timing=dict(timing, adaptive=stats))),
           "补采计划额外修改了校时、文件、绑定或其他设置")
    start, end = meta["start"], meta["end"]
    source = meta["fps"]/meta["fps_base"]
    rate = request["fps"]/request["fps_base"]
    _check(meta["subdivisions"] == 8 and end-start == 8 and timing["source_range"] == [start, end]
           and timing["seconds"] == [start/source, end/source] and timing["target_rate"] == rate
           and timing["target_step"] == rate/(source*8)
           and timing["target_range"] == [t*rate for t in timing["seconds"]], "目标时钟或片段范围异常")
    return stats


def _frames(meta, timing):
    adaptive = meta["adaptive"]
    stride, samples = adaptive["stride"], adaptive["samples"]
    stats, options = adaptive["stats"], adaptive["options"]
    local = stats.get("local", dict(depth=0, regions=[]))
    dense = set(local["regions"])
    hints = set(stats.get("hints", {}).get("frames", ()))
    _check(type(stride) is int and stride == 16 << local["depth"] and stats["baseline"] == timing["count"]
           and stats["probes"] == (timing["count"]-1)*16+1+len(dense)*(stride-16)+len(hints),
           "源端探测间隔或数量无效")
    if "neighbors" in stats:
        sides = stats["neighbors"]
        _check(sides["target_rate"] == timing["target_rate"], "邻键时钟不符")
        hints.update(sides["added"])
    _check(stats["inserted"] == len(samples) == sum(stats["triggers"].values()) <= options["max_keys"]
           and all(0 <= stats["after"][key] <= options[key]
                   for key in ("angle_rad", "position_m", "skin_m", "shape")), "源端补采数量、预算或余量不符")
    frames = []
    for point in samples:
        source = point["frame"]
        _check(type(source) in (float, int) and meta["start"] < source < meta["end"]
               and source*8 % 1 and (source in hints or source*128 % 1 == 0 or
                   (source*8*stride % 1 == 0 and int((source-meta["start"])*8) in dense)),
               "补采点未落在原键间的探测网格")
        frame = _single(source/(meta["fps"]/meta["fps_base"])*timing["target_rate"])
        _check(not frames or frame > frames[-1], "补采时刻重复或倒序")
        frames.append(frame)
    return frames


def _schedule(base, current, frames, timing):
    rig, shape = timing["owners"]
    handles = {"rig": rig["slot_handle"], "shape": shape["slot_handle"]}
    _check(base.keys() == current.keys() and set(_TARGETS) <= base.keys(), "活动槽通道不符")
    extras = set(frames)
    for key, rows in base.items():
        _check(rows.items() <= current[key].items(), "补采改动了校时后的原键")
        _check(current[key].keys()-rows.keys() == (extras if key in _TARGETS else set()),
               "补采时刻不符或改动了非目标通道")
    for channels in (_SIDE, _keys._TIP):
        previous = None
        for frame in current[channels[0]]:
            q = [current[k][frame] for k in channels]
            _check(abs(hypot(*q)-1) <= 1e-5 and
                   (previous is None or sum(x*y for x, y in zip(previous, q)) > 1e-7),
                   "叶骨四元数未归一化或相邻符号不连续")
            previous = q
    # 从实际活动槽键值重算计划的摘要，逐分量覆盖根位移、两个叶骨 WXYZ 和形态值。
    return [(handles[owner], path, index, [(t, current[owner, path, index][t]) for t in frames])
            for owner, path, index in _TARGETS if frames]


def _vector(values, size):
    _check(len(values) == size and all(type(x) in (float, int) and isfinite(x) for x in values),
           "缺少有效坐标或四元数")
    return values


def _unit(q):
    norm = hypot(*_vector(q, 4))
    _check(abs(norm-1) <= 1e-5, "世界姿势四元数未归一化")
    return [x/norm for x in q]


def _measured(snapshot, current, adaptive, frames, *, source_rate=None):
    # 复读写键位置上的世界姿势。邻点取值来自哪里由源端另核，接收端始终按键的位置检查。
    rows = {row["frame"]: row for row in snapshot["samples"]}
    _check(len(rows) == len(snapshot["samples"]), "复读时刻重复")
    if source_rate is not None:
        target = snapshot["fps"]/snapshot["fps_base"]
        _check(target == adaptive["stats"]["neighbors"]["target_rate"], "复读帧率与补采目标时钟不符")
        ratio = target/source_rate
    for sample, frame in zip(adaptive["samples"], frames, strict=True):
        actual = rows[sample["frame"]]
        if source_rate is not None:
            # 区分按秒发起的请求、宿主取整后的帧与实际存键。取值不得错移到邻点。
            request = sample["frame"]*ratio
            whole = floor(request)
            evaluated = _single(whole+_single(request-whole))
            _check(actual["received_frame"] == request and actual["evaluated_frame"] == evaluated
                   and abs(evaluated-frame) <= .0001, "补采键的复读时钟或实际求值时刻不符")
        root = [v*snapshot["scale"] for v in _vector(actual["root"], 3)]
        _check(dist(root, _vector(sample["root"], 3)) <= 1e-6, "补采时刻世界根位置不符")
        _check(current[_SHAPE][frame] == _single(sample["shape"])
               and abs(actual["shape"]-sample["shape"]) <= 1e-5, "补采形态值不符")
        _check(sample["rotations"].keys() == {"Tip", "Side"}, "补采叶骨缺失或多余")
        for name, q in sample["rotations"].items():
            a, b = _unit(q), _unit(actual["pose"][name]["rotation"])
            d, s = dist(a, b), hypot(*(x+y for x, y in zip(a, b)))
            _check(4*atan2(min(d, s), max(d, s)) <= 1e-5, "补采时刻世界旋转不符")


def verify(original, base, run, handoff):
    """以同一导入的未改键、仅校时对照和一档补采结果核验计划及写入。"""
    try:
        stats = _plan(base["plan"], run["plan"], handoff)
        timing = base["plan"]["timing"]
        prior = _keys._curves(base["keys"])
        total = _keys._verify(_keys._curves(original), prior, prior, timing)["original"]
        current = _keys._curves(run["keys"])
        frames = _frames(handoff["meta"], timing)
        schedule = _schedule(prior, current, frames, timing)
        added = sum(map(len, current.values()))-total
        _check(type(stats["inserted"]) is type(stats["scalar_keys"]) is int and
               stats["inserted"] == len(frames) and stats["scalar_keys"] == added == 12*len(frames)
               and stats["digest"] == _digest(schedule), "新增时刻、标量键数或实际键值摘要与计划不符")
        meta = handoff["meta"]
        edge = meta["adaptive"]["options"].get("neighbors") in ("EDGE", "WINDOW")
        _measured(run["corrected"]["snapshot"], current, meta["adaptive"], frames,
                  source_rate=meta["fps"]/meta["fps_base"] if edge else None)
        return dict(original=total, inserted=len(frames), scalar_keys=added)
    except (KeyError, TypeError, AttributeError, IndexError, ArithmeticError) as exc:
        raise ValueError("补采交接、计划或通道读数缺失、无效") from exc
