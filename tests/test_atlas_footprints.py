"""离线复核动态方向、变焦与过滤足迹，使用独立小标定表。"""

from math import cos, log2, radians, sin
import unittest

from BlenderTools._atlas_address import _line_taps
from BlenderTools._atlas_footprint import Footprint, Line
from BlenderTools._atlas_receiver import movement
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError


def table():
    rows = [[a, r, q, q-log2(r)+a/1000] for a in (0, 45, 90, 135)
            for r in (2, 4) for q in (3, 4, 5)]
    return dict(device="gpu", max_anisotropy=4, samples=rows)


def profile(af=4, **kw):
    return dict(method="FOOTPRINT", max_anisotropy=af, **kw)


def query(row, **kw):
    opts = dict(pattern="SURFACE", budget=0, receiver_points={"gpu": [[.5, .5]]},
                receiver_lod={"gpu": row})
    return validate_edges(opts | kw, 2)["receiver_lod"]["gpu"]


def target(angle, width=16, height=2):
    c, s = cos(radians(angle)), sin(radians(angle))
    return ((0, 0, 0, 1, 0, 0), (1, 0, 0, 0, c*width/128, s*width/64),
            (0, 1, 0, 0, -s*height/128, c*height/64))


class FootprintTests(unittest.TestCase):
    def test_rotation(self):
        info = {}
        predict = query(profile()).predictor((128, 64), 7, info)
        for a in (0, 36, 90, 178, 201):
            lod, line = predict(target(a), 0, 0, (.1, .2))
            self.assertAlmostEqual(lod, 2)
            self.assertEqual(line.count, 4)
            self.assertAlmostEqual(abs(line.step[0]*128), abs(4*cos(radians(a))))
            self.assertAlmostEqual(abs(line.step[1]*64), abs(4*sin(radians(a))))
        self.assertEqual((info["fallback"], info["line_samples"]), (5, 20))

    def test_zero_and_magnification(self):
        predict = query(profile(16)).predictor((128, 64), 7, {})
        for w in (0, .9, 1):
            lod, line = predict(target(0, w, 0), 1, 2, (.3, .7))
            self.assertEqual((lod, list(line.points())), (0, [(.3, .7)]))

    def test_circular_correction(self):
        f = query(profile(calibration=table()))
        self.assertIsInstance(f, Footprint)
        self.assertAlmostEqual(f.correction(157.5, 3, 4), .0675)
        self.assertAlmostEqual(f.correction(180, 3, 4), 0)
        self.assertIsNone(f.correction(12, 8, 4))
        self.assertIsNone(f.correction(12, 3, 3))

    def test_alignment(self):
        cal = table()
        for sample in cal["samples"]:
            _, r, q, _ = sample
            width = q-log2(r)
            sample[-1] = width+.1*(width-2)
        f = query(profile(calibration=cal))
        self.assertAlmostEqual(f.correction(0, 3, 4), .1*(2-log2(3)))

    def test_taps(self):
        line = Line((.98, .2), (.1, -.08), 6)
        for mode in ("REPEAT", "CLIP", "EXTEND", "MIRROR"):
            taps = list(_line_taps(line, (64, 32), 1.25, mode))
            self.assertAlmostEqual(sum(t[3] for t in taps), 1.)
            self.assertEqual(any(t[1] is None for t in taps), mode == "CLIP")

    def test_perspective(self):
        a, gx, gy = target(0)
        gx = (*gx[:3], .25, *gx[4:])
        predict = query(profile()).predictor((128, 64), 7, {})
        first, _ = predict((a, gx, gy), 0, 0, (0, 0))
        other, _ = predict((a, gx, gy), 4, 0, (.25, 0))
        self.assertGreater(first, other)

    def test_mismatch(self):
        for row in (profile(1), profile(3), profile(True), profile(8, calibration=table()),
                    profile(calibration=dict(table(), device="other")), profile(unknown=0)):
            with self.assertRaises(QueryError):
                query(row)
        with self.assertRaises(QueryError):
            query(profile(), receiver_kernel={"gpu": "FIXED8_XY"})
        with self.assertRaises(QueryError):
            query(profile(), receiver_baseline={"gpu": dict(device="gpu", pairs=[[1, 1]]*4)})

    def test_bad_samples(self):
        rows = table()["samples"]
        for samples in ([], rows[:-1], rows+[rows[0]], rows[6:], [[0, 0, 1, 1]], [[0, 1, 1, float("nan")]],
                        [[0, 2, 4, 7]], [[0, 1, 2]], [[-1, 2, 4, 3]]):
            with self.assertRaises(QueryError):
                query(profile(calibration=dict(table(), samples=samples)))

    def test_zoom(self):
        pose = [0, 0, 2, 1, 0, 0, 0]
        opts = dict(distance=1, degrees=10, previous=pose, previous_scale=2, zoom_ratio=1.25)
        for scale, direction in ((1.9, "OUT"), (2, "HOLD"), (2.1, "IN")):
            row = movement(opts, pose, scale)
            self.assertEqual((row["motion_status"], row["zoom_direction"]), ("TRACK", direction))
            self.assertAlmostEqual(row["zoom_lod_delta"], log2(2/scale))
        self.assertEqual(movement(opts, pose, 2.5)["motion_causes"], ["ZOOM"])
