"""独立检查交换样本的固定坐标映射、单位转换、形态目标和时序。"""

from copy import deepcopy
import json
import unittest

from exchange_scaled import compare_scaled
from test_exchange_compare import fixture, split


def sample(factory=fixture, scale=.01, rotated=False, mirror=False, factor=1.):
    # 非零 Z 可区分反射。同一平面上还能验证面角拆点和重排。
    def convert(v):
        x, y, z = v
        if rotated:
            y, z = z, -y
        return [factor*(-x if mirror else x), factor*y, factor*z]

    s = factory()
    s["scale"] = scale
    for bone in s["bones"]:
        for k in ("head", "tail"):
            bone[k] = convert(bone[k])
    s["morph"] = [convert((x, y, .5+x)) for x, y, _ in s["vertices"]]
    s["vertices"] = [convert((x, y, .5)) for x, y, _ in s["vertices"]]
    for row, value in zip(s["samples"], (0., .75, 0.), strict=True):
        row["shape"] = value
        for k in ("head", "tail", "root"):
            row[k] = convert(row[k])
        row["vertices"] = [convert((x, y, .5+x*value)) for x, y, _ in row["vertices"]]
    return s


class ScaledExchange(unittest.TestCase):
    def test_centimeters_to_meters(self):
        a, b = sample(), sample(scale=1., factor=.01)
        before = deepcopy((a, b))
        r = compare_scaled(a, b)
        fit = r["alignment"]
        self.assertEqual(fit["axes"], ["X", "Y", "Z"])
        self.assertAlmostEqual(fit["physical_ratio"], 1.)
        self.assertAlmostEqual(fit["observed_scale"], .01)
        self.assertAlmostEqual(r["raw"]["all"]["root"]["max"], .99)
        self.assertGreater(r["raw"]["rest"]["vertices"]["max"], 2.)
        for mode in ("physical", "aligned"):
            out = r[mode]
            self.assertFalse(out["issues"])
            for group in ("rest", "all", "integer", "subframe"):
                for name, metric in out[group].items():
                    if name != "frames":
                        self.assertTrue(metric["count"])
                        self.assertAlmostEqual(metric["max"], 0.)
        self.assertEqual((a, b), before)
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)

    def test_unit_loss_does_not_hide_behind_alignment(self):
        r = compare_scaled(sample(), sample(scale=1.))
        self.assertEqual(r["alignment"]["physical_ratio"], 100.)
        self.assertEqual(r["raw"]["all"]["root"]["max"], 0.)
        self.assertEqual(r["physical"]["all"]["root"]["max"], .99)
        self.assertEqual(r["aligned"]["all"]["root"]["max"], 0.)
        self.assertGreater(r["physical"]["rest"]["morph"]["max"], 2.)

    def test_fixed_rotation_and_split(self):
        r = compare_scaled(sample(), sample(split, 1., rotated=True, factor=.01))
        self.assertEqual(r["alignment"]["axes"], ["X", "-Z", "Y"])
        self.assertFalse(r["alignment"]["reflected"])
        for mode in ("raw", "physical", "aligned"):
            out = r[mode]
            self.assertEqual(out["mapping"], [2, 0, 1, 2, 3])
            self.assertEqual(out["rest"]["morph"]["count"], 5)
            self.assertEqual(out["all"]["vertices"]["count"], 15)
            self.assertTrue(out["uv"] and out["weights"] and out["split"] and out["reordered"])
        self.assertGreater(r["physical"]["all"]["tail"]["max"], .02)
        self.assertGreater(r["physical"]["all"]["vertices"]["max"], .02)
        self.assertAlmostEqual(r["aligned"]["all"]["vertices"]["max"], 0.)
        self.assertAlmostEqual(r["aligned"]["rest"]["morph"]["max"], 0.)

    def test_reflection_reported_separately(self):
        r = compare_scaled(sample(), sample(mirror=True))
        self.assertEqual(r["alignment"]["axes"], ["-X", "Y", "Z"])
        self.assertTrue(r["alignment"]["reflected"])
        self.assertEqual(r["raw"]["all"]["root"]["max"], 2.)
        self.assertEqual(r["aligned"]["all"]["root"]["max"], 0.)

    def test_motion_shape_and_weights_never_influence_fit(self):
        a, b = sample(), sample(split, 1., rotated=True, factor=.01)
        fit = compare_scaled(a, b)["alignment"]
        b["morph"][3][1] += .003
        b["weights"][3]["Tip"] = .25
        b["uv"][1][1][0] += .25
        s = b["samples"][1]
        s["shape"] = .25
        s["frame"] = 5.5
        s["root"][0] += .003
        s["vertices"][3][1] += .002
        r = compare_scaled(a, b)
        self.assertEqual(r["alignment"], fit)
        out = r["aligned"]
        self.assertEqual(out["issues"], ["UV", "WEIGHTS"])
        self.assertAlmostEqual(out["rest"]["morph"]["max"], .3)
        self.assertAlmostEqual(out["all"]["vertices"]["max"], .2)
        self.assertEqual(out["all"]["vertices"]["index"], 2)
        self.assertAlmostEqual(out["all"]["root"]["max"], .3)
        self.assertEqual(out["integer"]["shape"]["violations"], 0)
        self.assertEqual(out["subframe"]["shape"], dict(max=.5, index=None, count=1, violations=1,
                                                        frame=4.5, received_frame=5.5))

    def test_absent_shape_not_zero(self):
        a, b = sample(), sample()
        b["morph"] = None
        for s in b["samples"]:
            s["shape"] = None
        out = compare_scaled(a, b)["aligned"]
        self.assertEqual(out["issues"], ["MISSING_MORPH", "MISSING_SHAPE"])
        self.assertIsNone(out["rest"]["morph"]["max"])
        self.assertIsNone(out["all"]["shape"]["max"])
        self.assertEqual(out["all"]["root"]["count"], 3)

    def test_incomplete_morph_and_partial_shape(self):
        b = sample()
        b["morph"].pop()
        b["samples"][1]["shape"] = None
        out = compare_scaled(sample(), b)["aligned"]
        self.assertEqual(out["issues"], ["MORPH_VERTEX_COUNT", "MISSING_SHAPE"])
        self.assertEqual(out["all"]["shape"]["count"], 2)
        self.assertEqual(out["rest"]["morph"]["count"], 0)

    def test_ambiguous_axes_do_not_use_motion_to_disambiguate(self):
        a = sample()
        for v in a["vertices"]:
            v[2] = 0.
        r = compare_scaled(a, a)
        self.assertEqual(r["alignment"]["candidates"], 2)
        self.assertIsNone(r["aligned"])
        self.assertTrue(r["raw"]["topology"])

    def test_nonuniform_change_is_not_axis_conversion(self):
        b = sample()
        b["vertices"][1][1] += .1
        r = compare_scaled(sample(), b)
        self.assertEqual(r["alignment"]["candidates"], 0)
        self.assertIsNone(r["aligned"])
        self.assertIn("UNMAPPED_VERTEX", r["raw"]["issues"])
        self.assertEqual(r["raw"]["all"]["vertices"]["count"], 0)

    def test_reject_bad_units_points_and_time(self):
        for x in (0, False, -1., float("inf"), float("nan")):
            with self.subTest(scale=x), self.assertRaises(ValueError):
                compare_scaled(sample(), sample(scale=x))
        for change in (lambda b: b["morph"][1].pop(),
                       lambda b: b["samples"][0].update(shape=float("nan")),
                       lambda b: b["samples"][0].update(frame=float("inf")),
                       lambda b: b["vertices"][2].append(1)):
            b = sample()
            change(b)
            with self.assertRaises(ValueError):
                compare_scaled(sample(), b)
