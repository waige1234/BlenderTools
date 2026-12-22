"""源键提示、独立中点、单段求值预算和接收端时钟的离线往返。"""

from copy import deepcopy
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _clip_exchange as exchange, _source_handoff as handoff
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError
from BlenderTools._keyframe_values import _single
from BlenderTools._plans import digest
from BlenderTools._source_conform import _times
from test_local_handoff import _curve
from test_source_handoff import fixture
from test_source_refine import reference, sample


# 三个键挤在同一粗格前 1/8 内。即便测了旧的独立中点，也看不到这个峰。
_LEFT = 11+24/128
_KEYS = [_LEFT+i/4096 for i in (2, 3, 4)]


def _pulse(i):
    return sample(i, shape=max(0., 1-abs((i-24)*32-3)))


def _mapping(keys):
    return patch.object(handoff._source_hints, "mapping", return_value=(
        keys, dict(count=len(keys), pose=0, shape=len(keys), examples=[])))


def _run(depth, *, keys=_KEYS, motion=_pulse, limit=32769, strict=True):
    plan, native = fixture()
    plan.update(local_depth=3, key_depth=depth, sample_limit=limit, require_independent=strict, blockers=[])
    coarse = [motion(i) for i in range(129)]

    def extra(bpy, scene, layer, rig, mesh, clip, frames, ref, prior_count, *, irregular=False):
        if (frames != sorted(set(frames)) or any(t*128 % 1 == 0 for t in frames)
                or prior_count != 129 or len(frames)+prior_count > limit):
            raise AssertionError("补读时刻重复或超过预算")
        if any(t*2048 % 1 for t in frames) and not irregular:
            raise AssertionError("非规则时刻未启用精确读数")
        return [motion((t-11)*128) for t in frames]

    with _mapping(keys), patch.object(handoff, "capture", return_value=(reference(), coarse)) as first, \
            patch.object(handoff, "capture_extra", side_effect=extra) as second:
        handoff.review_budget(None, None, plan)
        if plan["blockers"]:
            raise AssertionError(plan["blockers"])
        data = handoff.collect(None, None, None, None, None, plan)
        first.assert_called_once()
        second.assert_called_once()
    records = json.loads(json.dumps(handoff.attach(native, data), allow_nan=False))
    return _metadata(records["fine"]["Test"])


class HintHandoffTests(unittest.TestCase):
    def test_invalid_controls_stop_batch_before_read(self):
        plan, _ = fixture()
        args = dict(format="GLB", clips=plan["clips"], subdivisions=8, adaptive=plan["adaptive"], local_depth=1)
        invalid = [dict(key_depth=d) for d in (-1, 4, None, 2., True)]
        invalid += [dict(sample_limit=n) for n in (-1, 0, 32770, None, 257., True)]
        invalid += [dict(local_depth=0, key_depth=1), dict(local_depth=0, sample_limit=257)]
        for settings in invalid:
            with self.subTest(settings=settings):
                result = bt.batch([dict(tool="scene"),
                                   dict(tool="plan_clip_exchange", args=dict(args, **settings))])
                self.assertEqual((result["phase"], result["completed"], result["error"]["code"]),
                                 ("preflight", 0, "INVALID_ARGUMENT"))

    def test_public_preflight_counts_midpoints_before_capture(self):
        host = NS(app=NS(background=True))
        receiver = dict(registered=True, missing=[], incompatible=[])
        for depth, minimum in ((0, 257), (1, 263), (2, 271), (3, 287)):
            plan, _ = fixture()
            args = dict(format="GLB", clips=deepcopy(plan["clips"]), subdivisions=8, adaptive=plan["adaptive"],
                        local_depth=1, key_depth=depth, sample_limit=minimum-1)
            plan["clips"][0]["scene_range"] = [11, 12]
            plan.update(blockers=[], review=dict(fps_effective=30.))
            with _mapping(_KEYS) as mapped, patch.multiple(
                    exchange, _plan=lambda **kw: lambda: plan, _host=lambda: (host, None, None),
                    _receiver=lambda *a: receiver, dense_blockers=lambda *a: [], _objects=lambda *a: (None, None),
                    _review=lambda *a: None, _reference=lambda *a: {}), patch.object(handoff, "capture") as read:
                result = bt.plan_clip_exchange(**args)
                self.assertTrue(result["ok"], result)
                data = result["data"]
                self.assertEqual(data["clips"][0]["key_hints"]["minimum_samples"], minimum)
                self.assertEqual(data["request"]["key_depth"], depth)
                self.assertEqual(data["request"]["sample_limit"], minimum-1)
                self.assertEqual(data["blockers"], ["SOURCE_SAMPLE_LIMIT"])
                self.assertEqual((data["status"], data["guard"]), ("BLOCKED", None))
                self.assertEqual(mapped.call_count, int(depth > 0))
                read.assert_not_called()

    def test_unseen_pulse_and_exact_key_neighbours(self):
        missed = _run(0)["adaptive"]
        self.assertFalse(missed["samples"])
        self.assertTrue(missed["stats"]["independent"]["within"])
        for depth, count in ((1, 3), (2, 7), (3, 15)):
            data = _run(depth, limit=257+2*count)["adaptive"]
            stats = data["stats"]
            self.assertEqual(stats["local"]["regions"], [])
            self.assertEqual(stats["hints"]["keys"], _KEYS)
            self.assertEqual((stats["probes"], stats["independent"]["count"]), (129+count, 128+count))
            self.assertEqual([(s["frame"], s["shape"]) for s in data["samples"]], list(zip(_KEYS, [0., 1., 0.])))
            self.assertTrue(stats["independent"]["within"])
            self.assertEqual(stats["independent"]["peak"]["shape"], 0.)
            if depth == 2:
                self.assertEqual(stats["hints"]["frames"], [_LEFT+i/4096 for i in (1, 2, 2.5, 3, 3.5, 4, 18)])

    def test_curvature_overlap_and_actual_budget(self):
        # 前三个键及二分时刻全部已在曲率网格上，第二个区间只增加三个候选。
        keys = [11+i/128 for i in (8.25, 8.5, 8.75, 24.25)]
        stats = _run(2, keys=keys, motion=_curve, limit=487)["adaptive"]["stats"]
        self.assertEqual(stats["local"]["regions"], [0])
        self.assertEqual(stats["hints"]["frames"], [11+i/128 for i in (24.125, 24.25, 24.625)])
        self.assertEqual((stats["probes"], stats["independent"]["count"]), (244, 243))
        with self.assertRaises(QueryError) as error:
            _run(2, keys=keys, motion=_curve, limit=486)
        self.assertEqual(error.exception.code, "SOURCE_SAMPLE_LIMIT")
        self.assertEqual(error.exception.details, dict(clip="Test", samples=487, limit=486))

    def test_independent_midpoint_rejects_without_adding_key(self):
        def motion(i):
            return sample(i, shape=float(i == 24+2.5/32))

        data = _run(1, motion=motion, strict=False)["adaptive"]
        self.assertFalse(data["samples"])
        review = data["stats"]["independent"]
        self.assertEqual(review["frames"]["shape"], _LEFT+2.5/4096)
        self.assertEqual(review["peak"]["shape"], 1.)
        self.assertFalse(review["within"])
        with self.assertRaises(QueryError) as error:
            _run(1, motion=motion)
        self.assertEqual(error.exception.code, "SOURCE_RESIDUAL")
        self.assertEqual(error.exception.details["stats"]["independent"], review)

    def test_rehashed_metadata_rejects_wrong_timeline(self):
        original = _run(1)
        for path, value in (
            (("hints", "depth"), True), (("hints", "depth"), 2), (("hints", "limit"), 262),
            (("hints", "limit"), 32770), (("hints", "keys"), _KEYS[::-1]),
            (("hints", "keys"), [_LEFT, *_KEYS]), (("hints", "frames"), _KEYS[:-1]),
            (("hints", "frames", 1), _LEFT+2.5/4096), (("independent", "frames", "shape"), _KEYS[1]),
            (("independent", "frames", "shape"), _LEFT+1/256), (("samples", 1, "frame"), _LEFT+2.5/4096),
        ):
            meta = deepcopy(original)
            row = meta["adaptive"]
            if path[0] != "samples":
                row = row["stats"]
            for step in path[:-1]:
                row = row[step]
            row[path[-1]] = value
            with self.subTest(path=path, value=value), self.assertRaises(QueryError) as error:
                _metadata(dict(meta=meta, digest=digest(meta)))
            self.assertEqual(error.exception.code, "INVALID_HANDOFF")

    def test_receiver_uses_exact_hints_but_protects_original_times(self):
        meta = _run(1)
        grid = dict(target_range=[11*2.002, 12*2.002], target_step=2.002/8, target_rate=60.)
        data = meta["adaptive"]
        self.assertEqual(_times(meta, grid, data["samples"]), [(_single(t*2.002), 1) for t in _KEYS])
        with self.assertRaises(QueryError) as error:
            _times(meta, grid, [dict(frame=_LEFT+2.5/4096)])
        self.assertEqual(error.exception.code, "FRAME_PRECISION")
        # 源时间能精确表示，校时后却过于靠近片首已有键。
        close = 11+1/32768
        data["stats"]["hints"]["frames"] = [close]
        with self.assertRaises(QueryError) as error:
            _times(meta, grid, [dict(frame=close)])
        self.assertEqual(error.exception.code, "FRAME_PRECISION")
