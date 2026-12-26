"""接收动作的局部求值平台。分开核实键数、原中点、复核点和目标时钟。"""

from copy import deepcopy
import unittest
from unittest.mock import patch

from BlenderTools import _source_neighbors as neighbors, _source_handoff as handoff
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError
from BlenderTools._keyframe_values import _single
from BlenderTools._plans import digest
from BlenderTools._source_window import boundary, schedule
from blender_hint_fixture import edge_audit, window_audit
from test_source_edge import _plateau
from test_source_neighbors import _records, _LEFT, _KEYS, _LIMITS, _motion


class WindowTests(unittest.TestCase):
    @patch("test_source_neighbors._motion", _plateau)
    def test_aligned_clock_no_new_keys_for_long_plateau(self):
        rows, _ = _records(modes=("WINDOW", "EDGE"), rate=30., scale=2.)
        a, b = (rows[m]["adaptive"] for m in ("EDGE", "WINDOW"))
        info = b["stats"]["neighbors"]
        self.assertEqual(a["samples"], b["samples"])
        self.assertEqual(len(b["samples"]), info["limit"])
        self.assertEqual(info["windows"], [[_LEFT, 2.], [_KEYS[0], -2.], [_KEYS[0], 2.], [_KEYS[1], -2.]])
        self.assertLess(info["peak"]["skin_m"], a["stats"]["neighbors"]["peak"]["skin_m"])
        self.assertEqual(info["guard"]["after"], a["stats"]["neighbors"]["guard"]["after"])
        self.assertEqual(b["stats"]["independent"], a["stats"]["independent"])

    def test_fallback_and_complete_comparison(self):
        single, seen = _records(modes=("WINDOW",), rate=60.)
        full, shared = _records(modes=neighbors.MODES, rate=60.)
        old, prior = _records(modes=neighbors.MODES[:6], rate=60.)
        self.assertEqual(shared, prior)
        self.assertEqual(seen, prior)
        self.assertEqual(full, old | single)
        profiles = {k: dict(_LIMITS, neighbors=k) for k in neighbors.MODES}
        self.assertEqual(handoff.profiles(profiles, 8), profiles)
        b = single["WINDOW"]["adaptive"]
        self.assertLess(len(b["samples"]), len(old["EDGE"]["adaptive"]["samples"]))
        self.assertTrue(set(_KEYS) <= {r["frame"] for r in b["samples"]})
        self.assertTrue(b["stats"]["neighbors"]["windows"])
        self.assertTrue(b["stats"]["neighbors"]["guard"]["after"]["within"])
        same = _records(modes=("WINDOW",), rate=30.)[0]["WINDOW"]["adaptive"]
        self.assertEqual(same["stats"]["neighbors"]["windows"], [])
        with self.assertRaises(QueryError) as e:
            _records(len(seen)-1, ("WINDOW",), rate=60.)
        self.assertEqual(e.exception.code, "SOURCE_SAMPLE_LIMIT")

    def test_directed_boundary_and_unseen_samples(self):
        for center in (4., 14., 14.+7/4096):
            for width in (-2., -1., -.5, .5, 1., 2.):
                x = boundary(center, width, 1.)
                sign = 1 if width > 0 else -1
                self.assertLessEqual(abs(x-center), abs(width)*.0001)
                self.assertGreater(abs(x+sign/1048576-center), abs(width)*.0001)
                spans = schedule(dict(windows=[[center, width]]), 30., 60.)
                self.assertEqual(spans[0][2], _single(center*2))
        for start in (1, 11):
            unseen = window_audit(start)
            self.assertEqual(len(unseen), 288)
            self.assertTrue(unseen.isdisjoint(edge_audit(start)))
            self.assertTrue(all(t*1048576 % 2 == 1 and _single(t) == t for t in unseen))

    def test_independent_side_cannot_select_a_window(self):
        def tamper(t):
            return dict(_motion(t+7/4096 if t == _LEFT+3/32768 else t), frame=t)

        original = _records(modes=("WINDOW",), rate=60.)[0]["WINDOW"]["adaptive"]
        with patch("test_source_neighbors._motion", tamper):
            changed = _records(modes=("WINDOW",), rate=60.)[0]["WINDOW"]["adaptive"]
        self.assertEqual(original["samples"], changed["samples"])
        a, b = (x["stats"]["neighbors"] for x in (original, changed))
        self.assertEqual(a["windows"], b["windows"])
        self.assertNotEqual(a["guard"]["holdout"], b["guard"]["holdout"])

    def test_rehashed_arbitrary_window_rejected(self):
        original = _records(modes=("WINDOW",), rate=60.)[0]["WINDOW"]
        for windows in ([[11., 1.]], [[_LEFT, 3.]], [[_LEFT, -1.]], [[_LEFT, 1.]]*2,
                        [[_LEFT, .5]], [[_LEFT, True]], [[_LEFT+3/32768, 1.]], None):
            meta = deepcopy(original)
            meta["adaptive"]["stats"]["neighbors"]["windows"] = windows
            with self.subTest(windows=windows), self.assertRaises(QueryError) as e:
                _metadata(dict(meta=meta, digest=digest(meta)))
            self.assertEqual(e.exception.code, "INVALID_HANDOFF")
