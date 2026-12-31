"""层级校准、实际复核范围及原判定保护。"""

from importlib.util import find_spec
import unittest

import BlenderTools as bt
from BlenderTools._atlas_address import OffsetReview
from BlenderTools._atlas_calibration import BiasProfile, select_device
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_device_readings import validate_devices
from tools import _coverage_analysis as audit
import test_atlas_address as fixture


class Calibration(unittest.TestCase):
    def setUp(self):
        maps = fixture.ScreenMaps()
        maps.setUp()
        self.addCleanup(maps.doCleanups)
        self.maps = maps.maps
        self.checker = maps.checker
        self.pixels = [(1, 1), (2, 2), (0, 3), (3, 1)]

    def device(self, levels, failed=False):
        samples = [dict(pixel=p, lod=v, weight=float(v is not None), failed=failed)
                   for p, v in zip(self.pixels, levels, strict=True)]
        rows = validate_devices([dict(name="A", samples=samples)], self.pixels, (4, 4), True)
        return select_device("A", rows, True)

    def view(self, levels, *, failed=False, outer=False, shift=0., combined=False):
        checker = self.checker("CLIP")
        if combined:
            checker = OffsetReview(checker, [.25, -.125])
        blockers = list(fixture._panel(-2, -.1)) if outer else ()
        return _summary(fixture._panel(0, shift=shift), (4, 4), (4, 4), 1, self.pixels,
                        blockers=blockers, uids=[2], blend=True, checker=checker,
                        calibration=self.device(levels, failed))["bleed"]["composite"]

    def test_invalid(self):
        args = bt.help("atlas_projection")["example"]["args"]
        for name in ("", "other", False, [], 1):
            res = bt.atlas_projection(**args, maps=self.maps, adaptive_lod=name)
            self.assertEqual(res["error"]["code"], "INVALID_ARGUMENT")
        res = bt.atlas_projection(**dict(args, probes=[[0, 0]]), adaptive_lod="A",
                                  device_samples=[dict(name="A", samples=[dict(pixel=[0, 0], lod=1, weight=1)])])
        self.assertEqual(res["error"]["code"], "INVALID_ARGUMENT")

    def test_interpolation_and_local_support(self):
        profile = BiasProfile([(1, 1.1), (1, 1.7), (1.01, 1.11)] + [(1.25, 1.15)]*3
                              + [(2, 2.2)]*3 + [(3, 3.4)]*2)
        self.assertEqual(len(profile.knots), 3)
        self.assertAlmostEqual(profile.offset(.95), .1)
        self.assertAlmostEqual(profile.offset(1.125), 0.)
        self.assertAlmostEqual(profile.offset(1.25), -.1)
        for lod in (.8, 1.4, 1.9, 2.1, 3):
            self.assertIsNone(profile.offset(lod))

    def test_positive_bias_preserves_primary(self):
        result = self.view([.25]*4, combined=True)
        self.assertEqual(result["failed_pixels"], 0)
        review = result["adaptive_review"]
        self.assertEqual(review["failed_pixels"], result["offset_review"]["any_failed_pixels"])
        self.assertGreater(review["extra_failed_pixels"], 0)
        self.assertEqual(review["extra_failed_pixels"], review["any_failed_pixels"])
        self.assertEqual(review["resampled_layers"], 16)
        self.assertEqual(result, self.view([.25]*4, combined=True, failed=True))

    def test_missing_and_outliers(self):
        review = self.view([.25, .25, None, 1.25])["adaptive_review"]
        self.assertEqual((review["eligible_probes"], review["unmatched_probes"], review["outlier_probes"]),
                         (2, 1, 1))
        self.assertEqual(review["status"], "NO_SAMPLES")
        self.assertEqual(review["uncalibrated_pixels"], 16)
        self.assertEqual(self.view([.25]*4, outer=True)["adaptive_review"]["unmatched_probes"], 4)
        self.assertEqual(self.view([.25]*4, shift=3.)["adaptive_review"]["original_no_reference_pixels"], 16)

    def test_nominal_is_reused(self):
        review = self.view([0.]*4)["adaptive_review"]
        self.assertEqual((review["reused_layers"], review["resampled_layers"]), (16, 0))

    def test_layer_without_support(self):
        from test_atlas_blend import _surface
        triangles = _surface(0, -.1, .5)+_surface(2, .1, .5)
        for tri in triangles[2:]:
            tri[2][:] = [(u*2, v*2) for u, v in tri[2]]
        result = _summary(triangles, (4, 4), (4, 4), 1, self.pixels, blend=True,
                          checker=self.checker("REPEAT"), calibration=self.device([.25]*4))
        self.assertEqual(result["bleed"]["composite"]["adaptive_review"]["uncalibrated_pixels"], 16)
        for row in result["samples"]:
            self.assertEqual(row["bleed"]["composite"]["adaptive"]["status"], "NO_CALIBRATION")


@unittest.skipUnless(find_spec("numpy"), "optional device probe")
class DeviceAudit(unittest.TestCase):
    def test_holdout(self):
        import numpy as np
        labels = np.ones((7, 7))
        plane = np.full_like(labels, 2.25)
        bias, count, holdout = audit._calibrate(np, labels, 2., plane, labels > 0)
        self.assertEqual((bias, count, holdout.sum()), (.25, 16, 33))
        plane[holdout] = 3.
        self.assertEqual(audit._calibrate(np, labels, 2., plane, labels > 0)[0], .25)
        with self.assertRaises(RuntimeError):
            audit._calibrate(np, labels, 2., plane, holdout)

    def test_coverage(self):
        import numpy as np
        plane = np.zeros((1, 2, 4))
        plane[..., 3] = [.5, 1.]
        edge = audit._edge(np, plane, np.array([[0, 1]]), plane[..., 3])
        self.assertEqual((edge["partial"], edge["center_mae"], edge["grid_mae"]), (1, .25, 0.))
        plane[..., 3] = [.57, 0.]
        with self.assertRaises(RuntimeError):
            audit._edge(np, plane, 0., plane[..., 3])


if __name__ == "__main__":
    unittest.main()
