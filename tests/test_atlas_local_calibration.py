"""局部选层校准。保留中心判定，独立检查透视下的留出位置。"""

import unittest

from BlenderTools._atlas_calibration import LocalProfile, select_device
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_device_readings import validate_devices
from BlenderTools._core import QueryError
import test_atlas_address as fixture


def tilted():
    """共面倾斜片。屏幕位置的倒数深度、UV/W 都是线性函数。"""
    for index, clip, uv, _ in fixture._panel(0):
        vertices, coords, pos = [], [], []
        for (x, y, z, w), (u, v) in zip(clip, uv):
            q = 1.2-.2*x
            vertices.append((x/q, y/q, z/q, w/q))
            coords.append((2*u/q, 2*v/q))
            pos.append((x/q, y/q, -1./q))
        yield index, vertices, coords, pos


class LocalTests(unittest.TestCase):
    def test_options(self):
        groups = (("Probe", ()),)
        self.assertEqual(select_device("Probe", groups, True), groups[0])
        opts = dict(device="Probe")
        self.assertEqual(select_device(opts, groups, True), ("Probe", (), 16., .5))
        for item in ({}, dict(name="Probe"), dict(opts, device="Other"), dict(opts, unknown=True),
                     dict(opts, radius=True), dict(opts, radius=0), dict(opts, radius=65537),
                     dict(opts, lod_radius=0), dict(opts, lod_radius=False), dict(opts, lod_radius=float("nan")),
                     dict(opts, lod_radius=1.1), dict(opts, radius=float("inf"))):
            with self.assertRaises(QueryError):
                select_device(item, groups, True)
        with self.assertRaises(QueryError):
            select_device(opts, groups, None)

    def test_sparse_and_gap(self):
        pairs = [((x, 0), 2., 2.1) for x in range(3)]
        profile = LocalProfile(pairs, 4, .5)
        for x, lod in ((9, 2.), (0, 2.2), (0, 2.6)):
            self.assertIsNone(profile.offset_at(x, 0, lod))
        s = profile.summary()
        self.assertEqual((s["sparse_layers"], s["outside_lod_layers"]), (2, 1))
        self.assertIsNone(s["bias_range"])

    def test_spatial_weights_and_cache(self):
        pairs = [((x, y), 2., 2.+x/100) for x in (-4, 4) for y in (-1, 0, 1)]
        profile = LocalProfile(pairs, 9, .5)
        self.assertLess(profile.offset_at(-3, 1, 2.), 0)
        self.assertGreater(profile.offset_at(3, 1, 2.), 0)
        self.assertAlmostEqual(profile.offset_at(0, 1, 2.), 0.)
        self.assertIsNone(profile.offset_at(0, 1, 3.))
        self.assertEqual(profile.summary()["flat_layers"], 3)
        other = profile.fresh()
        self.assertIsNone(other.summary()["support_range"])
        self.assertAlmostEqual(other.offset_at(.25, 1, 2.), -profile.offset_at(-.25, 1, 2.))
        self.assertEqual((other.supported, profile.supported), (1, 4))

    def test_outlier(self):
        pairs = [((x, 1), 2., 2.1) for x in (0, 1, 2)]
        pairs.extend([((3, 1), 2., 2.98), ((4, 1), 2., .8)])
        profile = LocalProfile(pairs, 10, .5)
        self.assertAlmostEqual(profile.offset_at(3, 1, 2.), .1)
        self.assertEqual(profile.summary()["support_range"], [3, 3])
        self.assertEqual(profile.summary()["trimmed_layers"], 1)
        self.assertIsNone(LocalProfile(pairs[1:], 10, .5).offset_at(3, 1, 2.))

    def test_local_slope_and_bounds(self):
        pairs = [((i, 0), level, .8*level+.4) for i, level in enumerate((1.8, 1.9, 2.1, 2.2))]
        profile = LocalProfile(pairs, 8, .5)
        self.assertAlmostEqual(profile.offset_at(.25, -.25, 2.05), -.01)
        self.assertAlmostEqual(profile.offset_at(0, 0, 2.25), -.04)
        self.assertAlmostEqual(profile.offset_at(0, 0, 1.76), .04)
        self.assertEqual(profile.summary()["flat_layers"], 0)

    def test_tilted_plane(self):
        maps = fixture.ScreenMaps()
        maps.setUp()
        self.addCleanup(maps.doCleanups)
        pixels = [(x, y) for y in range(4) for x in range(4)]
        keep = [(x, y) for x, y in pixels if x in (0, 3) or y == 0]
        args = (list(tilted()), (4, 4), (4, 4), 1, pixels)
        nominal = _summary(*args, checker=maps.checker("REPEAT"))
        self.assertGreater(nominal["lod_range"][1]-nominal["lod_range"][0], .5)
        rows = [dict(pixel=p["pixel"], weight=1., lod=p["lod"]*1.08)
                for p in nominal["samples"] if tuple(p["pixel"]) in keep]
        opts = dict(device="Reader", radius=8., lod_radius=1.)

        def run():
            groups = validate_devices([dict(name="Reader", samples=rows)], keep, (4, 4), True)
            return _summary(*args, checker=maps.checker("REPEAT"),
                            calibration=select_device(opts, groups, True))

        result = run()
        for sample in result["samples"]:
            adaptive = sample["bleed"]["composite"]["adaptive"]
            self.assertAlmostEqual(adaptive["offsets"][0], .08*sample["lod"])
        summary = result["bleed"]["composite"]
        self.assertEqual(summary["failed_pixels"], nominal["bleed"]["composite"]["failed_pixels"])
        self.assertEqual(summary["adaptive_review"]["local"]["supported_layers"], 16)
        for sample in rows:
            sample["failed"] = True
        self.assertEqual(run(), result)
        rows[0]["weight"] = 0.
        max(rows[1:], key=lambda item: item["lod"])["lod"] = 0.
        stats = run()["bleed"]["composite"]["adaptive_review"]
        self.assertEqual((stats["unmatched_probes"], stats["outlier_probes"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
