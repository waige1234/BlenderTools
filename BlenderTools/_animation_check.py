"""场景动画及交换采样规则。动作槽按归属 ID 和实际引用核对，仅读取当前状态。"""

from collections import Counter, defaultdict
from math import isfinite

from ._animation import _owner_ref, validate_owner
from ._animation_sampling import scan
from ._clip_timing import grid_safe, valid_clock
from ._core import QueryError, checked
from ._exchange_clips import _links
from ._exchange_formats import inspect_format, profile, sampling
from ._materials import paging
from ._plans import _validate_uid, digest
from ._queries import _host, _invalid, _ordered, _page, _ref, _target, _uid
from ._shape_drivers import _slot


DEFAULTS = {
    "ownership": dict(min_bindings=1, max_actions=None, max_multi_slot_actions=None,
                      max_shared_slots=None, max_unassigned=0, max_slot_mismatch=0,
                      max_empty_slots=0, max_drivers=None, max_tweak=0),
    "curves": dict(min_curves=1, max_curves=None, max_keys=None, max_invalid_curves=0, max_empty_curves=0,
                   max_muted_curves=None, max_modified_curves=None, max_sampled_curves=None,
                   max_unordered_keys=0, max_nonlinear_keys=None),
    "nla": dict(max_strips=None, max_disabled=None, max_reverse=None, max_scaled=None, max_repeated=None,
                max_animated_influence=None, max_unknown_mapping=0, max_complex_owners=0),
    "sampling": dict(min_in_range=1, max_off_grid=0, max_outside=None, max_unreached_keys=None,
                     max_receiver_off_grid=None, max_receiver_collisions=None),
    "exchange": dict(max_format_blockers=0, min_sample_hz=None, max_samples=None, max_end_off_grid=0,
                     max_receiver_grid_risk=None, max_frame_precision_risk=None),
}


def _policy(rules):
    policy = {k: v for group in DEFAULTS.values() for k, v in group.items()}
    if rules is not None:
        if type(rules) is not dict:
            _invalid("rules", "规则须为扁平字典")
        for key, value in rules.items():
            if type(key) is not str or key not in policy:
                _invalid("rules", "未知动画规则，见 help")
            if value is not None:
                if key == "min_sample_hz":
                    valid = type(value) in (int, float) and 0 < value <= 2**53-1
                else:
                    valid = type(value) is int and 0 <= value <= 2**53-1
                if not valid:
                    _invalid("rules", f"{key} 需要非负整数，最低采样频率需要正数")
            policy[key] = value
    if all(x is None for x in policy.values()):
        _invalid("rules", "至少启用一项检查")
    lo, hi = policy["min_curves"], policy["max_curves"]
    if lo is not None and hi is not None and lo > hi:
        _invalid("rules", "曲线下限不能超过上限")
    return policy


def _judge(metrics, policy, empty):
    failures = []
    violations = dict.fromkeys(DEFAULTS, 0)
    for group, names in DEFAULTS.items():
        for name in names:
            bound = policy[name]
            if bound is None or empty and group != "exchange":
                continue
            actual = metrics[name[4:]]
            failed = actual < bound if name.startswith("min_") else actual > bound
            if failed:
                failures.append(dict(group=group, rule=name, limit=bound, actual=actual))
                violations[group] += 1
    status = "FAIL" if failures else "EMPTY" if empty else "PASS"
    return dict(status=status, passed=None if status == "EMPTY" else status == "PASS",
                violations=violations, failures=failures)


def _owners(objects, owner):
    blocks = {}
    for obj in checked(objects):
        for kind, block in (("OBJECT", obj), ("DATA", obj.data), ("SHAPE_KEYS", getattr(obj.data, "shape_keys", None))):
            if owner is not None and kind != owner:
                continue
            ad = getattr(block, "animation_data", None)
            if ad is None or not (ad.action or ad.nla_tracks or ad.drivers or ad.use_tweak_mode):
                continue
            row = blocks.setdefault(_uid(block), (kind, block, ad, []))
            row[3].append(_uid(obj))
    return blocks.values()


def _report(objects, config, offset, limit):
    counts = Counter()
    actions, multi, slots = set(), set(), defaultdict(set)
    rows, hashes, warnings = {}, [], set()
    samples = config["sample_limit"]
    for kind, block, ad, users in _owners(objects, config["owner"]):
        counts["owners"] += 1
        counts["drivers"] += len(ad.drivers)
        counts["tweak"] += ad.use_tweak_mode
        owner = dict(owner_kind=kind, owner=_owner_ref(block), object_uids=users[:samples], object_total=len(users))
        notes = set()
        unsupported = "TIME_REMAP" if "TIME_REMAP" in config["blockers"] else None
        if ad.use_tweak_mode:
            unsupported = "NLA_TWEAK_MODE"
        for link, binding in _links(ad, notes):
            action = link.action
            slot = _slot(link)
            actions.add(_uid(action))
            if len(action.slots) > 1:
                multi.add(_uid(action))
            if slot is None:
                counts["unassigned"] += 1
            else:
                slots[_uid(action), slot["handle"]].add(_uid(block))
                counts["slot_mismatch"] += slot["target_id_type"] != block.id_type
            if binding["kind"] == "NLA":
                counts.update(dict(strips=1, reverse=int(link.use_reverse), scaled=int(link.scale != 1),
                                   repeated=int(link.repeat != 1), disabled=int(binding["disabled"]),
                                   animated_influence=int(link.use_animated_influence)))
            stats = scan(block, link, binding, slot, config["grid"], config["receiver_hz"], samples, unsupported)
            counts.update(stats["counts"])
            row = dict(owner, **binding, action=_ref(action), slot=slot, action_slots=len(action.slots), **stats)
            i = counts["bindings"]
            if offset <= i < offset+limit:
                rows[i] = row
            counts["bindings"] += 1
            hashes.append(digest(row))
        warnings.update(notes)
        counts["complex_owners"] += bool(notes & {"COMPLEX_NLA", "EMPTY_NLA_STRIP", "CHECK_NLA_TRACK"})
        hashes.append(digest([owner, users, ad.use_tweak_mode, ad.use_nla, len(ad.drivers), sorted(notes)]))
    grid = config["grid"]
    span = grid["end"] - grid["start"]
    safe = grid_safe(span, grid["fps_effective"], config["receiver_hz"], 1/grid["step"])
    coarse = grid["count"] > 1 and grid["step"] < max(abs(grid["start"]), abs(grid["end"]))*2**-23
    counts.update(receiver_grid_risk=int(not safe), frame_precision_risk=int(coarse))
    counts.update(actions=len(actions), multi_slot_actions=len(multi), slots=len(slots),
                  shared_slots=sum(len(ids) > 1 for ids in slots.values()),
                  format_blockers=len(config["blockers"]), sample_hz=config["grid"]["sample_hz"],
                  samples=config["grid"]["count"], end_off_grid=int(not config["grid"]["end_on_grid"]))
    for group in DEFAULTS.values():
        for name in group:
            counts.setdefault(name[4:], 0)
    for key in ("events", "owners", "skipped_keys"):
        counts.setdefault(key, 0)
    empty = config["uid"] is None and not counts["owners"]
    verdict = _judge(counts, config["rules"], empty)
    page = _page(range(counts["bindings"]), offset, limit, rows.__getitem__)
    return dict(page, **config, **verdict, metrics=dict(counts), warnings=sorted(warnings),
                report_digest=digest([config, counts, hashes]))


def animation_check(*, uid=None, owner=None, format="FBX", sample_step=1, receiver_fps=None, receiver_fps_base=1.0,
                    axis_forward=None, axis_up=None, rules=None, sample_limit=5, offset=0, limit=20):
    """检查当前场景或指定对象的动作归属、实际槽、曲线、NLA 及交换采样。不会切帧或导出。

    owner 可选 OBJECT、DATA、SHAPE_KEYS。按实际绑定分页。无 UID 且没有动画为 EMPTY，
    显式指定对象则检查最少绑定数。规则违规 FAIL 仍为 ok。rules 按名称覆盖，None 停用。
    format 为 FBX、GLTF、GLB 或 USD。sample_step 以场景帧计。receiver_fps / receiver_fps_base 默认源有效帧率，
    以场景起点为零时刻估算整数帧取整风险。普通顶层条带按实际缩放、重复和反向反算。
    静音或不可反算的键不计入采样事件。实际混合、导出器补键和最终接收效果须另验。
    """
    if uid is not None:
        _validate_uid("uid", uid)
    if owner is not None:
        validate_owner(None, uid, owner)
    paging(offset, limit)
    if type(sample_limit) is not int or not 1 <= sample_limit <= 100:
        _invalid("sample_limit", "样本数须为 1 至 100 的整数")
    if receiver_fps is None:
        if type(receiver_fps_base) not in (int, float) or receiver_fps_base != 1:
            _invalid("receiver_fps_base", "自定义接收基数须指定接收帧率")
    elif not valid_clock(receiver_fps, receiver_fps_base):
        _invalid("receiver_fps", "接收帧率和基数须符合交换时钟范围")
    policy = _policy(rules)
    settings = profile(format, True, sample_step, axis_forward, axis_up)

    def read():
        bpy, scene, layer = _host()
        objects = [_target(scene, layer, None, uid, expected=None)] if uid is not None else _ordered(scene.objects)
        render = scene.render
        if not (render.fps > 0 and isfinite(render.fps_base) and render.fps_base > 0):
            raise QueryError("INVALID_RESULT", "场景帧率无效")
        grid = sampling(scene.frame_start, scene.frame_end, sample_step, render.fps, render.fps_base, True)
        info = inspect_format(bpy, settings)
        if render.frame_map_old != render.frame_map_new:
            info["blockers"].append("TIME_REMAP")
        if bpy.context.mode != "OBJECT":
            info["blockers"].append("OBJECT_MODE_REQUIRED")
        config = dict(scene=_ref(scene), uid=uid, owner=owner, format=format, rules=policy, sample_limit=sample_limit,
                      forward=settings["forward"], up=settings["up"], grid=grid, blockers=info["blockers"],
                      receiver_fps=receiver_fps, receiver_fps_base=receiver_fps_base,
                      receiver_hz=receiver_fps / receiver_fps_base if receiver_fps else grid["fps_effective"])
        return _report(objects, config, offset, limit)
    return read
