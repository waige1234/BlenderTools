"""同一子位置的几何、遮罩透光和局部图集风险。"""

import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._atlas_address import OffsetReview
from BlenderTools._atlas_calibration import select_device
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_device_readings import validate_devices
from BlenderTools._atlas_joint_coverage import JointCoverage
from BlenderTools._core import QueryError
import test_atlas_address as fixture
from test_atlas_cutouts import _cut, _rect
from test_mask_sampling import _bind


def _screen(target, blockers=(), grid=4, **kwargs):
    return _summary(target, (1, 1), (4, 4), 1, [(0, 0)], blockers=blockers, uids=[10, 11],
                    joint_grid=grid, **kwargs)


def _mask(index, depth, cut, mirror=False):
    for i, clip, uv, pos, rule in _rect(index, depth, cut, True):
        if mirror:
            pos = [(x, y, z, 1-u, v) for x, y, z, u, v in pos]
        yield i, clip, uv, pos, rule


class Coverage(unittest.TestCase):
    def test_invalid(self):
        args = bt.help("atlas_projection")["example"]["args"]
        for grid in (0, False, 2., 3, 16, {}, None):
            self.assertEqual(bt.atlas_projection(**args, joint_grid=grid)["error"]["code"], "INVALID_ARGUMENT")
        rule = dict(uid=args["uid"], slot=0, opacity=.7, coverage_grid=2)
        result = bt.atlas_projection(**args, joint_grid=2, cutouts=[rule])
        self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        self.assertNotIn("joint", _screen(fixture._panel(0), grid=1))

    def test_silhouette_without_center(self):
        stats = _screen(fixture._panel(0, left=-1, right=-.5))
        self.assertFalse(stats["samples"][0]["hit"])
        row = stats["joint"]
        self.assertEqual((row["edge_pixels"], row["geometry_pixels"], row["partial_pixels"]), (1, 1, 1))
        self.assertEqual(row["effective_pixels"], .25)
        self.assertEqual(row["samples"][0], dict(pixel=[0, 0], hit=True, weight=.25, geometry=.25))

    def test_depth_crossing_and_shared_diagonal(self):
        blockers = list(fixture._panel(-2))
        for _, clip, _, _ in blockers:
            clip[:] = [(x, y, x*.75, w) for x, y, z, w in clip]
        for grid in (2, 4, 8):
            row = _screen(fixture._panel(0), blockers, grid)["joint"]
            self.assertEqual(row["geometry_effective_pixels"], 1.)
            self.assertEqual(row["effective_pixels"], .5)
            self.assertEqual(row["raster_visits"], 2*grid**2)

    def test_aligned_shifted_and_cache(self):
        def view(shift, optimize):
            cache = {}
            cuts = [_bind(cache, filter="BASE", mode="CLIP") for _ in range(2)]
            blockers = list(_mask(-2, -.25, cuts[0]))+list(_mask(-3, -.5, cuts[1], shift))
            with patch("BlenderTools._atlas_camera.JointCoverage",
                       side_effect=lambda *a: JointCoverage(*a, optimize=optimize)):
                result = _screen(fixture._panel(0), blockers)
            self.assertEqual([c.record["tap_count"] for c in cuts], [1, 1])
            return result["joint"]
        optimized, raw = view(False, True), view(False, False)
        self.assertEqual(optimized["samples"], raw["samples"])
        self.assertEqual(optimized["effective_pixels"], .25)
        self.assertEqual(optimized["tap_count"], 16)
        self.assertEqual(optimized["reused_samples"], 4)
        self.assertEqual(raw["tap_count"], 32)
        self.assertEqual(view(True, True)["effective_pixels"], 0.)

    def test_distinct_transforms_avoid_cache(self):
        cache = {}
        left, right = [_bind(cache, filter="BASE", mode="BLEND") for _ in range(2)]
        right.trace = dict(right.trace, matrix=[[1, 0, .25], [0, 1, 0]])
        blockers = list(_mask(-2, -.25, left))+list(_mask(-3, -.5, right, True))
        with patch.object(left.__class__, "_alpha", autospec=True, side_effect=left.__class__._alpha) as read:
            data = _screen(fixture._panel(0), blockers, blend=True)["joint"]
        self.assertEqual(data["reused_samples"], 0)
        self.assertTrue(all(c.args[-1] is None for c in read.call_args_list if len(c.args) == 5))

    def test_mixed_and_reverse(self):
        blockers = list(_mask(-2, -.3, _bind(filter="BASE", mode="CLIP")))
        blockers += list(_rect(-3, -.5, _cut(.5, None)))
        first = _screen(fixture._panel(0), blockers, blend=True)
        other = _screen(fixture._panel(0), blockers[::-1], blend=True)
        self.assertEqual(first["joint"], other["joint"])
        self.assertEqual(first["joint"]["effective_pixels"], .125)

    def test_overflow(self):
        with patch("BlenderTools._atlas_joint_coverage._VISITS", 15), self.assertRaises(QueryError) as ctx:
            _screen(fixture._panel(0))
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")
        with self.assertRaises(QueryError) as ctx:
            _screen(fixture._panel(0), list(fixture._panel(-2))*64)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

    def test_subpixel_atlas_and_unavailable(self):
        maps = fixture.ScreenMaps()
        maps.setUp()
        self.addCleanup(maps.doCleanups)
        pixels = [(0, 0), (2, 0), (0, 2), (2, 2)]
        samples = [dict(pixel=p, lod=.25, weight=1.) for p in pixels]
        devices = validate_devices([dict(name="A", samples=samples)], pixels, (4, 4), True)

        def read(radius):
            select = select_device(dict(device="A", radius=radius), devices, True)
            return _summary(fixture._panel(0), (4, 4), (4, 4), 1, pixels, joint_grid=2,
                            checker=OffsetReview(maps.checker("REPEAT"), [.25]), calibration=select)
        view = read(12)
        result = view["joint"]["bleed"]
        self.assertEqual(result["checked_pixels"], 16)
        self.assertEqual(result["lookups"], 16*4*3)
        local = result["adaptive_review"]
        self.assertEqual(local["local"]["supported_layers"], 64)
        self.assertEqual(local["failed_pixels"], result["offset_review"]["samples"][0]["failed_pixels"])
        self.assertEqual(view["bleed"]["composite"]["adaptive_review"]["local"]["supported_layers"], 16)
        sparse = read(1)["joint"]["bleed"]["adaptive_review"]
        self.assertEqual((sparse["status"], sparse["uncalibrated_pixels"]), ("NO_SAMPLES", 16))


if __name__ == "__main__":
    unittest.main()
