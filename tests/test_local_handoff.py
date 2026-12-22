"""局部补采公开参数、选区与独立复核记录的往返及拒绝。"""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _source_handoff as handoff
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError
from BlenderTools._plans import digest
from test_source_handoff import fixture
from test_source_refine import reference, sample


def _run(motion, depth=3, strict=True):
    plan, native = fixture()
    plan.update(local_depth=depth, require_independent=strict)
    coarse = [motion(i) for i in range(129)]

    def extra(bpy, scene, layer, rig, mesh, clip, frames, ref, prior_count):
        if (sorted(set(frames)) != frames or any(t*128 % 1 == 0 for t in frames)
                or ref != reference() or prior_count != len(coarse)):
            raise AssertionError("incorrect extra probes")
        return [motion((t-11)*128) for t in frames]

    with patch.object(handoff, "capture", return_value=(reference(), coarse)) as first, \
            patch.object(handoff, "capture_extra", side_effect=extra) as second:
        data = handoff.collect(None, None, None, None, None, plan)
        first.assert_called_once()
        second.assert_called_once()
    return json.loads(json.dumps(handoff.attach(native, data)))


def _curve(t):
    return sample(t, x=max(0., 1-abs(t-8.25)/4))


class LocalHandoffTests(unittest.TestCase):
    def test_invalid_flags_stop_before_host(self):
        plan, _ = fixture()
        args = dict(format="GLB", clips=plan["clips"], subdivisions=8, adaptive=plan["adaptive"])
        for settings in [dict(local_depth=depth) for depth in (-1, 4, True, None, 2.)]+[
                dict(local_depth=2, adaptive=None), dict(require_independent=True),
                dict(local_depth=1, require_independent=0)]:
            reply = bt.batch([dict(tool="scene"), dict(tool="plan_clip_exchange", args=dict(args, **settings))])
            self.assertEqual(reply["completed"], 0)
            self.assertEqual(reply["phase"], "preflight")
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_counts_and_grid_union(self):
        for depth in (1, 2, 3):
            result = _run(_curve, depth)
            for label in ("loose", "fine"):
                adaptive = _metadata(result[label]["Test"])["adaptive"]
                stats = adaptive["stats"]
                self.assertEqual(stats["local"], dict(depth=depth, regions=[0]))
                self.assertEqual(stats["probes"], 113+(16 << depth))
                self.assertEqual(stats["independent"]["count"], stats["probes"]-1)
                self.assertTrue(stats["independent"]["within"])
            self.assertEqual(result["loose"]["Test"]["meta"]["adaptive"]["samples"], [])

    def test_spike_at_unseen_midpoint_is_not_a_key(self):
        def spike(t):
            return sample(t, shape=float(t == 31.5))

        result = _run(spike, strict=False)
        adaptive = _metadata(result["fine"]["Test"])["adaptive"]
        review = adaptive["stats"]["independent"]
        self.assertEqual(adaptive["samples"], [])
        self.assertEqual(adaptive["stats"]["local"]["regions"], [])
        self.assertEqual(review["frames"]["shape"], 11+31.5/128)
        self.assertFalse(review["within"])
        with self.assertRaises(QueryError) as error:
            _run(spike)
        self.assertEqual(error.exception.code, "SOURCE_RESIDUAL")
        self.assertEqual(error.exception.details["stats"]["independent"], review)

    def test_rejects_rehashed_grid_or_peak_changes(self):
        original = _run(_curve)["fine"]["Test"]["meta"]
        for path, new in (
            (("stride",), 16), (("stats", "probes"), 129),
            (("stats", "local", "depth"), True), (("stats", "local", "regions"), [1]),
            (("stats", "local", "regions"), [0, 0]), (("stats", "local", "regions"), [8]),
            (("stats", "independent", "count"), 240.),
            (("stats", "independent", "peak", "angle_rad"), -1),
            (("stats", "independent", "frames", "skin_m"), 11+1/1024),
            (("stats", "independent", "within"), False),
            (("samples", 0, "frame"), 11+1/2048),
            (("samples", -1, "frame"), 11.5+1/1024),
        ):
            meta = deepcopy(original)
            row = meta["adaptive"]
            for key in path[:-1]:
                row = row[key]
            row[path[-1]] = new
            with self.subTest(path=path), self.assertRaises(QueryError) as error:
                _metadata(dict(meta=meta, digest=digest(meta)))
            self.assertEqual(error.exception.code, "INVALID_HANDOFF")
