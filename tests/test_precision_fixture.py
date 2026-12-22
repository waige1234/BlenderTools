"""在普通 Python 验证精度对照的变量隔离与完整姿势。"""

from math import atan2, cos, dist, hypot, radians, sin, sqrt
import unittest

from blender_precision import _motion, _orientation, _rotate, validate_source
from test_interval_axes import _rotate as rodrigues, sample


class PrecisionFixtureTests(unittest.TestCase):
    def test_same_export_samples_different_interior(self):
        for plain, eased in (("CONTROL", "EASE"), ("MULTI", "BOTH")):
            for i in range(18*8+1):
                t = 1+i/8
                self.assertEqual(_motion(plain, t), _motion(eased, t))
            for start in (6, 16):
                self.assertEqual(_motion(plain, start+1/16), _motion(eased, start+1/16))
                f, shape, angles = _motion(eased, start+1/32)
                a, b = (_motion(plain, start+t) for t in (0, .125))
                u = (2-sqrt(2))/4
                self.assertAlmostEqual(f, a[0]+(b[0]-a[0])*u)
                self.assertAlmostEqual(shape, a[1]+(b[1]-a[1])*u)
                self.assertAlmostEqual(angles["Tip"][2], radians(60*f))
                self.assertEqual(angles["Side"], _motion(plain, start+1/32)[2]["Side"])
                self.assertEqual(_motion(plain, start+.14), _motion(eased, start+.14))

    def test_multi_axis_order_and_complete_orientation(self):
        axes = ((1., 0., 0.), (0., 12/13, 5/13), (0., -5/13, 12/13))
        for case in ("MULTI", "BOTH"):
            for t in (4.25, 6.03125, 16.03125, 16.125):
                factor, shape, angles = _motion(case, t)
                self.assertEqual((factor, shape), _motion("CONTROL" if case == "MULTI" else "EASE", t)[:2])
                x, y, z = angles["Tip"]
                self.assertEqual((x, y), (.45*z, -.32*z))
                w, *v = _orientation(angles["Tip"])
                axis = [k/hypot(*v) for k in v]
                for original in axes:
                    expected = original
                    for normal, angle in zip(axes, (x, y, z)):
                        expected = rodrigues(expected, normal, angle)
                    self.assertLess(dist(expected, _rotate("TILTED", "Tip", original, angles["Tip"])), 1e-12)
                    self.assertLess(dist(expected, rodrigues(original, axis, 2*atan2(hypot(*v), w))), 1e-12)

    def test_actual_readings_required_and_roll_guard(self):
        snap = sample("TILTED", ticks=256)
        for row in snap["samples"]:
            angle = _motion("CONTROL", row["frame"])[2]["Tip"][2]/2
            row["pose"]["Tip"]["rotation"] = [-cos(angle), 0., 5/13*sin(angle), -12/13*sin(angle)]
        result = validate_source("CONTROL", snap)
        self.assertEqual(result["count"], 4609)
        self.assertLess(result["max_rad"], 1e-12)
        for case in ("MULTI", "EASE", "BOTH", "UNKNOWN"):
            with self.assertRaises(AssertionError):
                validate_source(case, snap)
        # 首帧沿静止 Tip 自转。世界骨尾不变，完整姿势应能发现。
        snap["samples"][0]["pose"]["Tip"]["rotation"] = [cos(.1), 0., 12/13*sin(.1), 5/13*sin(.1)]
        with self.assertRaisesRegex(AssertionError, "source Tip rotation"):
            validate_source("CONTROL", snap)
        snap["samples"][0]["pose"]["Tip"]["rotation"] = [float("nan"), 0., 0., 0.]
        with self.assertRaisesRegex(AssertionError, "invalid Tip quaternion"):
            validate_source("CONTROL", snap)
