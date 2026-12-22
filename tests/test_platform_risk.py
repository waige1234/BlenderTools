"""近键平台预警的方向、几何边界、普通修正对照及留出点。"""

import unittest
from unittest.mock import patch

from BlenderTools import _platform_risk as risk
from BlenderTools._core import QueryError, time_budget
from test_source_neighbors import _LEFT, _motion, _records
from test_source_refine import sample


def _clip(scale=2., fps=60):
    return dict(start=11, end=19, scale=scale, timing_risk=dict(source_rate=30., target_rate=fps))


def _lookup(step=7, scale=2., fps=60, owner="pose", side=1):
    t = 14.
    hints = [t+2*step*side/32768]
    keys = {(owner, t, side): dict(path="channel", index=0, action_frame=3., slot_handle=5)}
    return risk.preflight(_clip(scale, fps), hints, keys)


class RiskTests(unittest.TestCase):
    def test_reverse_edges_and_independent_shape(self):
        for direction in (-1, 1):
            item, = _lookup(side=direction)["examples"]
            self.assertEqual(item["midpoint"], 14+direction*7/32768)
            self.assertEqual(item["side"], "LEFT" if direction < 0 else "RIGHT")
            self.assertEqual(item["reason"], "EDGE_OVERLAP")
            self.assertAlmostEqual(item["clearance"], 7/32768-.00025)
            self.assertEqual(item["target_range"], [2*t for t in item["scene_range"]])
            self.assertEqual(_lookup(owner="shape", side=direction)["count"], 0)
        for scale, fps in ((2., 240), (1., 60), (.5, 30)):
            self.assertEqual(_lookup(scale=scale, fps=fps)["warnings"], [])

    def test_radius_order_and_clipped_grid(self):
        self.assertEqual(_lookup(4)["examples"][0]["reason"], "SOURCE_HOLD")
        self.assertEqual(_lookup(2, scale=.5, fps=30)["examples"][0]["reason"], "TARGET_HOLD")
        self.assertEqual(_lookup(1)["count"], 0)
        self.assertEqual(risk.preflight(_clip(), [], {("pose", 11., -1): {}})["count"], 0)
        # 下一格不是另一个提示点。先到粗格边界，不能跨过去。
        t = 14+1/128-14/32768
        report = risk.preflight(_clip(), [t, 15.], {("pose", t, 1): {}})
        self.assertEqual(report["examples"][0]["scene_range"], [t, 14+1/128])

    def test_unique_midpoints_and_bounded_output(self):
        points = [11+i/128 for i in range(20)]
        hints = [t+14/32768 for t in points]
        anchors = {("pose", t, sign): {} for p, q in zip(points, hints) for t, sign in ((p, 1), (q, -1))}
        report = risk.preflight(_clip(), hints, anchors)
        self.assertEqual((report["count"], len(report["examples"]), report["truncated"]), (20, 16, True))
        with self.assertRaises(QueryError):
            with time_budget(-1):
                risk.preflight(_clip(), hints, anchors)

    def test_compare_single_profile_and_order(self):
        reports = []
        for modes in (("PROTECT",), ("PROTECT", "CORRECT"), ("CORRECT", "PROTECT")):
            risks = {}
            data, seen = _records(modes=modes, risks=risks)
            guard = data["PROTECT"]
            self.assertEqual(guard, _records(modes=("PROTECT",))[0]["PROTECT"])
            self.assertEqual(guard["adaptive"]["stats"]["neighbors"]["total"], len(seen))
            reports.append(risks["Test"])
        self.assertEqual(reports, [reports[0]]*3)
        report = reports[0]
        self.assertEqual(report["warnings"], ["CORRECTION_MIDPOINT_RISK"])
        self.assertTrue(report["count"] and report["snap_count"])
        for row in report["examples"]:
            self.assertGreater(row["corrected"], row["limit"])
            self.assertLessEqual(row["protected"], row["limit"])
            self.assertAlmostEqual(row["midpoint"], sum(row["scene_range"])/2)

    def test_strict_abort_retains_diagnosis(self):
        def changed(t):
            if t == _LEFT+3/32768:
                return sample((t-11)*128, shape=.9)
            return _motion(t)

        with patch("test_source_neighbors._motion", changed), self.assertRaises(QueryError) as failure:
            _records(modes=("PROTECT",), strict=True, risks={})
        self.assertEqual(failure.exception.code, "SOURCE_RESIDUAL")
        self.assertIn("platform_risk", failure.exception.details)
