"""定点权重、历史隔离与共享投影的离线回归。"""

import unittest
from types import SimpleNamespace

from BlenderTools._atlas_address import _fixed_taps
from BlenderTools._atlas_receiver import guard
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._atlas_surface_coverage import Surface
from BlenderTools._core import QueryError


class OpticsTests(unittest.TestCase):
    pose = [0., 0., 1., 1., 0., 0., 0.]
    points = [[.25, .25], [.75, .75]]

    def options(self, **extra):
        base = dict(pattern="STACK", budget=0, receiver_points={"a": self.points})
        return validate_edges(base | extra, 2)

    def test_conservation(self):
        for mode in ("CLIP", "REPEAT", "EXTEND", "MIRROR"):
            for uv in ((-.15, 1.1), (0., 1.), (.21, .46)):
                for lod in (0., .9999, 1.25, 2.777, 5.):
                    taps = list(_fixed_taps(uv, (32, 16), lod, mode))
                    self.assertEqual(sum(w for _, _, _, w, _ in taps), 1.)
                    for level, x, y, w, _ in taps:
                        self.assertTrue(w > 0 and (256*w).is_integer())
                        for i, n in ((x, 32), (y, 16)):
                            self.assertTrue(i is None and mode == "CLIP" or 0 <= i < max(1, n >> level))

    def test_phase(self):
        taps = _fixed_taps((.39041277, .37754647), (128, 128), 5.34375, "REPEAT")
        self.assertEqual([int(v*256) for _, _, _, v, _ in taps], [155, 2, 11, 47, 16, 19, 6])

    def test_kernel_validation(self):
        for kernel in ({}, {"b": "FIXED8_XY"}, {"a": "AF4"}, True):
            with self.assertRaises(QueryError):
                self.options(receiver_kernel=kernel)

    def test_changed_kernel_resets_history(self):
        _, first = guard(self.options(), "shot")
        row = dict(method="HISTORY", points=self.points, pairs=[[1, 1]]*4, device="a",
                   previous_frame=2, context=first["history_context"])
        opts = self.options(receiver_kernel={"a": "FIXED8_XY"}, receiver_lod={"a": row})
        effective, info = guard(opts, "shot")
        self.assertEqual(info["history_states"]["a"], "RESET")
        self.assertEqual(effective["receiver_lod"]["a"], "QUAD")

    def test_zoom(self):
        rule = dict(distance=1, degrees=20, zoom_ratio=1.25, previous=self.pose, previous_scale=1.)
        opts = self.options(history_motion=rule)
        for scale in (.8, 1.25, .95):
            _, info = guard(opts, "shot", self.pose, scale)
            self.assertEqual(info["motion_causes"], [] if scale == .95 else ["ZOOM"])
        _, info = guard(opts, "shot", [0, 1, 1, 0, 1, 0, 0], .5)
        self.assertEqual(info["motion_causes"], ["TRANSLATION", "ROTATION", "ZOOM"])

    def test_bands(self):
        bands = {"a": {"HISTORY": .003}}
        with self.assertRaises(QueryError):
            self.options(receiver_bands=bands)
        for row in ({"a": {}}, {"b": {"HISTORY": .1}}, {"a": {"BASELINE": True}},
                    {"a": {"HISTORY": -1}}, {"a": {"OTHER": .1}}):
            with self.assertRaises(QueryError):
                self.options(receiver_bands=row, receiver_margin=.02)
        options = self.options(receiver_bands=bands, receiver_margin=.02)
        bands["a"]["HISTORY"] = .5
        self.assertEqual(options["receiver_bands"]["a"]["HISTORY"], .003)

    def test_bad_zoom(self):
        for change in (dict(previous_scale=1), dict(zoom_ratio=1), dict(zoom_ratio=2, previous=self.pose),
                       dict(zoom_ratio=2, previous=self.pose, previous_scale=float("nan"))):
            with self.assertRaises(QueryError):
                self.options(history_motion=dict(distance=1, degrees=20, **change))

    def test_shared_projection(self):
        visits = []
        obj = SimpleNamespace(bounds=(0, 2, 0, 3), _inside=lambda x, y: not visits.append((x, y)),
                              _visible=lambda x, y: .5)
        groups = {"a": self.points, "b": self.points[::-1], "c": self.points}
        rows = list(Surface.receivers(obj, groups, None))
        self.assertEqual(len(visits), 24)
        self.assertEqual(rows[0][1:], rows[2][1:])
