"""独立标定、临界复核和相机运动边界。"""

import math
import unittest

from BlenderTools._atlas_receiver import Calibration, History, check_frame, guard, movement
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError


class CaptureTests(unittest.TestCase):
    pose = [0., 0., 2., 1., 0., 0., 0.]
    points = [[.25, .75]]
    calibration = {"device": "a", "pairs": [[2., 2.125]]*4}

    def options(self, history="QUAD", **extra):
        opts = dict(pattern="STACK", budget=0, receiver_points={"a": self.points, "b": self.points},
                    receiver_lod={"a": history, "b": "QUAD"}, receiver_baseline={"a": self.calibration},
                    history_motion=dict(distance=.5, degrees=45, previous=self.pose))
        return validate_edges(opts | extra, 2)

    def history(self):
        _, info = guard(self.options(), "one", self.pose)
        return dict(method="HISTORY", previous_frame=1, points=self.points, device="a",
                    pairs=[[2., 1.875]]*4, context=info["history_context"])

    def test_baseline_is_independent(self):
        opts, _ = guard(self.options(), "one", self.pose)
        sample = opts["receiver_lod"]["a"]
        self.assertIs(type(sample), Calibration)
        self.assertEqual(sample.predict(2., 7), (2.125, True))
        self.assertEqual(sample.predict(3., 7), (3., False))
        self.assertEqual(opts["receiver_lod"]["b"], "QUAD")
        self.assertNotIn("receiver_baseline", opts)

    def test_switch(self):
        query = self.options(self.history())
        for camera, x, expected in (("one", .49, "MATCHED"), ("one", .5, "RESET"), ("two", 0., "RESET")):
            opts, info = guard(query, camera, [x, *self.pose[1:]])
            self.assertEqual(info["history_states"]["a"], expected)
            profile = opts["receiver_lod"]["a"]
            self.assertEqual(profile.predict(2., 7)[0], 1.875 if expected == "MATCHED" else 2.125)
        self.assertIsInstance(query["receiver_lod"]["a"], History)
        with self.assertRaises(QueryError):
            check_frame(query, 3, 0.)

    def test_rotation(self):
        rule = dict(distance=1., degrees=45, previous=self.pose)
        for angle, expected in ((0, "TRACK"), (44, "TRACK"), (46, "JUMP"), (180, "JUMP"), (360, "TRACK")):
            a = math.radians(angle/2)
            current = [*self.pose[:3], math.cos(a), 0., 0., math.sin(a)]
            self.assertEqual(movement(rule, current)["motion_status"], expected)

    def test_missing(self):
        query = self.options(self.history(), history_motion=dict(distance=.5, degrees=45), receiver_baseline={"a": self.calibration})
        _, info = guard(query, "one", self.pose)
        self.assertEqual(info["motion_status"], "NO_PREVIOUS")
        self.assertEqual(info["history_states"]["a"], "RESET")
        no_table = self.options(self.history())
        del no_table["receiver_baseline"]
        effective, _ = guard(no_table, "two", self.pose)
        self.assertEqual(effective["receiver_lod"]["a"], "QUAD")

    def test_bad_motion(self):
        for previous in (None, [0.]*7, self.pose[:-1], [float("inf"), *self.pose[1:]]):
            with self.assertRaises(QueryError):
                self.options(history_motion=dict(distance=1., degrees=10, previous=previous))
        for distance, angle in ((False, 2), (0., 5), (2., 181), (float("nan"), 30)):
            with self.assertRaises(QueryError):
                self.options(history_motion=dict(distance=distance, degrees=angle))

    def test_bad_calibration(self):
        for table in ({"b": self.calibration}, {"a": dict(self.calibration, pairs=[])},
                      {"a": dict(self.calibration, pairs=[[1., float("inf")]])}, {"c": self.calibration}):
            with self.assertRaises(QueryError):
                self.options(receiver_baseline=table)

    def test_margin(self):
        for width in (0., 1., True, float("nan")):
            with self.assertRaises(QueryError):
                self.options(receiver_margin=width)
        self.assertEqual(self.options(receiver_margin=.025)["receiver_margin"], .025)
