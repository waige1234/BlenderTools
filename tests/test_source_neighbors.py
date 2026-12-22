"""固定求值预算、初选键、近键平台与独立复核保护。"""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _source_handoff as handoff, _source_neighbors as neighbors
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError, time_budget
from BlenderTools._plans import digest
from BlenderTools._source_conform import _times
from test_hint_handoff import _mapping
from test_source_handoff import fixture, options
from test_source_refine import reference, sample


_WIDTH = 7/4096
_LEFT = 11.25
_KEYS = [_LEFT+n*_WIDTH for n in (1, 2)]
_LIMITS = options(angle_rad=.0002, position_m=.0002, skin_m=.0002, shape=.0002, max_keys=16)


def _motion(t):
    # 以已知平台的线性形态脉冲模拟近键取值。其余网格保持平坦。
    t0 = next((k for k in (_LEFT, *_KEYS) if abs(t-k) <= .0001), t)
    weight = max(0., 1-abs(t0-_LEFT-_WIDTH)/_WIDTH)
    return sample((t-11)*128, shape=weight)


def _records(limit=1000, modes=("AUDIT", "PRUNE", "CORRECT"), strict=False, risks=None, rate=60., scale=1.):
    plan, native = fixture()
    native["Test"]["meta"]["fps_base"] = 1.
    plan.update(local_depth=3, key_depth=3, sample_limit=limit, require_independent=strict,
                adaptive={mode: dict(_LIMITS, neighbors=mode) for mode in modes}, blockers=[])
    clip, = plan["clips"]
    clip["scale"] = scale
    clip["timing_risk"] = dict(source_rate=30., target_rate=rate)
    seen = {11+i/128 for i in range(129)}
    coarse = [_motion(t) for t in sorted(seen)]

    def extra(bpy, scene, layer, rig, mesh, clip, frames, ref, prior_count, *, irregular=False):
        if (prior_count != len(seen) or not seen.isdisjoint(frames)
                or frames != sorted(set(frames)) or not irregular):
            raise AssertionError("重复求值或费用异常")
        seen.update(frames)
        return [_motion(t) for t in frames]

    with _mapping(_KEYS), patch.object(handoff, "capture", return_value=(reference(), coarse)) as first, \
            patch.object(handoff, "capture_extra", side_effect=extra) as second:
        handoff.review_budget(None, None, plan)
        records = handoff.collect(None, None, None, None, None, plan, platform_risks=risks)
        first.assert_called_once()
        if second.call_count != 2:
            raise AssertionError("各档未共用旧网格和邻点")
    output = json.loads(json.dumps(handoff.attach(native, records), allow_nan=False))
    return {k: _metadata(r["Test"]) for k, r in output.items()}, seen


class NeighborTests(unittest.TestCase):
    def test_protect_uses_actual_midpoint_gap_and_shared_budget(self):
        modes = tuple(m for m in neighbors.MODES if m != "SELECT")
        records, seen = _records(modes=modes)
        protected = records.pop("PROTECT")
        legacy, prior = _records()
        self.assertEqual(legacy, records)
        self.assertEqual(seen-prior, {_LEFT+n/32768 for n in (5.25, 50.75, 61.25, 106.75)})
        self.assertEqual(protected, _records(modes=("PROTECT",))[0]["PROTECT"])
        alone, _ = _records(len(seen), ("PROTECT",))
        self.assertEqual(alone["PROTECT"], _records(len(seen), tuple(reversed(modes)))[0]["PROTECT"])
        stats = protected["adaptive"]["stats"]
        info = stats["neighbors"]
        self.assertEqual(info["total"], len(seen))
        self.assertEqual(info["guard"]["before"], info["guard"]["after"])
        self.assertTrue(stats["independent"]["within"] and info["guard"]["after"]["within"])
        self.assertIn(_LEFT+5.25/32768, info["added"])
        self.assertNotIn(_LEFT+7/32768, info["added"])
        with self.assertRaises(QueryError) as err:
            _records(len(seen)-1, ("PROTECT",))
        self.assertEqual(err.exception.code, "SOURCE_SAMPLE_LIMIT")

    def test_protected_holdout_changes_review_only(self):
        original, _ = _records(modes=("PROTECT",))
        at = _LEFT+3/32768
        motion = _motion
        def changed(t):
            return sample((t-11)*128, shape=.9) if t == at else motion(t)
        with patch(__name__+"._motion", changed):
            altered, _ = _records(modes=("PROTECT",))
            with self.assertRaises(QueryError) as err:
                _records(modes=("PROTECT",), strict=True)
        self.assertEqual(err.exception.code, "SOURCE_RESIDUAL")
        before, after = (v["PROTECT"]["adaptive"] for v in (original, altered))
        self.assertEqual(before["samples"], after["samples"])
        self.assertEqual(before["stats"]["independent"], after["stats"]["independent"])
        self.assertNotIn(at, after["stats"]["neighbors"]["added"])
        guard = after["stats"]["neighbors"]["guard"]
        self.assertTrue(guard["after"]["within"])
        self.assertFalse(guard["holdout"]["within"])
        self.assertGreater(guard["holdout"]["peak"]["shape"], .8)

    def test_rehashed_protection_report_and_reserved_sample(self):
        meta = _records(modes=("PROTECT",))[0]["PROTECT"]
        for field in ("count", "after", "missing", "reserved"):
            bad = deepcopy(meta)
            r = bad["adaptive"]["stats"]["neighbors"]
            if field == "count":
                r["guard"]["holdout"]["count"] += 1
            elif field == "after":
                r["guard"]["after"]["peak"]["shape"] = .5
                r["guard"]["after"]["within"] = False
            elif field == "missing":
                del r["guard"]
            else:
                t = r["added"][0]
                i = next(p for p in bad["adaptive"]["samples"] if p["frame"] == t)
                i["frame"] = r["added"][0] = _LEFT+3/32768
            with self.subTest(field=field), self.assertRaises(QueryError) as err:
                _metadata(dict(meta=bad, digest=digest(bad)))
            self.assertEqual(err.exception.code, "INVALID_HANDOFF")

    def test_common_pool_and_exact_cost(self):
        _, seen = _records()
        data, _ = _records(len(seen))
        self.assertEqual(data, _records(len(seen), modes=tuple(reversed(data)))[0])
        self.assertEqual(data["CORRECT"], _records(len(seen), modes=("CORRECT",))[0]["CORRECT"])
        review = {k: v["adaptive"]["stats"]["neighbors"] for k, v in data.items()}
        self.assertEqual({r["total"] for r in review.values()}, {len(seen)})
        self.assertTrue(all(r["seed"] == _KEYS for r in review.values()))
        self.assertTrue(set(review["CORRECT"]["added"]) <= seen)
        self.assertLess(review["CORRECT"]["rms"]["skin_m"], review["AUDIT"]["rms"]["skin_m"])
        self.assertTrue(all(t*65536 % 2 != 1 for t in seen))
        with self.assertRaises(QueryError) as err:
            _records(len(seen)-1)
        self.assertEqual(err.exception.code, "SOURCE_SAMPLE_LIMIT")

    def test_prune_changes_only_unprotected_supplements(self):
        probes = [sample(i, x=i/16) for i in range(17)]
        sides = [sample(.5, x=.5/16)]
        original = deepcopy((probes, sides))
        seed = [r["frame"] for r in probes[2:6]]
        selected, info, _, triggers = neighbors.select(reference(), probes, sides, dict(keys=seed[:1]),
                                                        seed, 30., 60., dict(_LIMITS, neighbors="PRUNE"))
        self.assertEqual([r["frame"] for r in selected], seed[:1])
        self.assertEqual(info["removed"], 3)
        self.assertEqual(sum(triggers.values()), 1)
        self.assertEqual((probes, sides), original)

    def test_overlapping_ranges_require_a_flat_segment(self):
        probes = [sample(0), sample(16)]
        for weight, ok in ((.00001, True), (.5, False)):
            sides = [sample(1.75/256, shape=weight)]
            fit = neighbors._Fit(reference(), probes, sides, 30., 60., _LIMITS)
            self.assertEqual(fit.segment(0, 1) is not None, ok)
        with self.assertRaises(QueryError):
            with time_budget(-1):
                neighbors.select(reference(), probes, sides, dict(keys=[]), [], 30., 60.,
                                 dict(_LIMITS, neighbors="CORRECT"))

    def test_rehashed_invalid_records_and_clock_change(self):
        meta = _records()[0]["CORRECT"]
        for field, value in (("count", False), ("total", 0), ("seed", [11.]), ("added", []),
                             ("removed", 1), ("target_rate", -1), ("mode", "PRUNE"),
                             ("peak", {}), ("rms", dict.fromkeys(("position_m", "skin_m", "angle_rad", "shape"), 3.))):
            bad = deepcopy(meta)
            bad["adaptive"]["stats"]["neighbors"][field] = value
            with self.subTest(field=field), self.assertRaises(QueryError) as err:
                _metadata(dict(meta=bad, digest=digest(bad)))
            self.assertEqual(err.exception.code, "INVALID_HANDOFF")
        grid = dict(target_range=[22., 24.], target_step=.25, target_rate=60.)
        rows = meta["adaptive"]["samples"]
        self.assertEqual(len(_times(meta, grid, rows)), len(rows))
        with self.assertRaises(QueryError) as err:
            _times(meta, dict(grid, target_rate=59.), rows)
        self.assertEqual(err.exception.code, "FRAME_PRECISION")

    def test_preflight_requires_clock_hints_and_equal_limits(self):
        args = dict(format="GLB", clips=fixture()[0]["clips"], subdivisions=8, receiver_fps=60,
                    local_depth=3, key_depth=3, adaptive=dict(a=dict(_LIMITS, neighbors="CORRECT")))
        for changes in (dict(receiver_fps=None), dict(key_depth=0),
                        dict(adaptive=dict(a=dict(_LIMITS, neighbors=True))),
                        dict(adaptive=dict(args["adaptive"], b=_LIMITS)),
                        dict(adaptive=dict(args["adaptive"], b=dict(_LIMITS, neighbors="AUDIT", max_keys=15)))):
            reply = bt.batch([dict(tool="scene"), dict(tool="plan_clip_exchange", args=dict(args, **changes))])
            self.assertEqual((reply["completed"], reply["phase"], reply["error"]["code"]),
                             (0, "preflight", "INVALID_ARGUMENT"))
