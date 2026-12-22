"""新增键与接收时钟之间的预警。预警独立于接收写入硬限制。"""

import unittest

from BlenderTools import _handoff_timing as timing
from BlenderTools._core import QueryError
from BlenderTools._source_conform import _times


class HandoffTiming(unittest.TestCase):
    def test_no_insertions_or_sparse(self):
        for times in ([], [1.0625, 1.1875]):
            report = timing.review(1, 24., 24., [dict(frame=t) for t in times])
            self.assertEqual(report["inserted"], len(times))
            self.assertEqual(report["warnings"], [])
            self.assertTrue(all(e["gap"] == .0625 for e in report["examples"]))

    def test_both_sides_of_insert_and_original(self):
        frames = [1.0625, 1.0625+1/4096, 1.125-1/2048, 1.125+1/1024]
        rows = [dict(frame=t) for t in frames]
        same = timing.review(1, 30., 30., rows)
        self.assertEqual([e["gap"] for e in same["examples"]], [1/4096, 1/4096, 1/2048, 1/1024])
        self.assertEqual(same["narrow"], 4)
        self.assertEqual(same["rounding"], 3)
        self.assertEqual(same["precision"], 0)
        self.assertIn("INSERT_NEIGHBORHOOD", same["warnings"])
        self.assertIn("INSERT_ROUNDING_RISK", same["warnings"])
        self.assertEqual(timing.review(1, 30., 60., rows)["examples"][0]["gap"], 2/4096)

    def test_compressed_and_late_keys(self):
        for start, rate in ((1, 5.), (8192, 30.)):
            t = start+1/4096
            rows = [dict(frame=t)]
            result = timing.review(start, 30., rate, rows)
            self.assertEqual(result["precision"], 1)
            self.assertIn("INSERT_PRECISION_RISK", result["warnings"])
            meta = dict(fps=30, fps_base=1., start=start, end=start+1, subdivisions=8,
                        adaptive=dict(stats=dict(hints=dict(frames=[t]))))
            grid = dict(target_rate=rate, target_step=rate/240, target_range=[start/30*rate])
            with self.assertRaises(QueryError) as cm:
                _times(meta, grid, rows)
            self.assertEqual(cm.exception.code, "FRAME_PRECISION")

    def test_unrepresentable_and_bounded(self):
        rows = [dict(frame=14+i/4096) for i in range(1, 20)]
        result = timing.review(14, 30/1.001, 60., rows)
        self.assertEqual(result["inserted"], 19)
        self.assertEqual(len(result["examples"]), 4)
        self.assertGreater(result["examples"][0]["rounding"], 0)
        self.assertEqual(result["precision"], 0)
