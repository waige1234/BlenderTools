"""遮挡次序、连续坐标导数及逐抽头寻址的离线对照。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_address import OffsetReview, address, prepare_maps, ScreenCheck
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_edges import inspect_stage
from BlenderTools._core import QueryError
from test_atlas_edges import png


def _panel(index, z=0., left=-1., right=1., shift=0.):
    corners = [(left, -1, z, 1), (right, -1, z, 1), (right, 1, z, 1), (left, 1, z, 1)]
    uv = [(shift, 0), (shift+1, 0), (shift+1, 1), (shift, 1)]
    for j, face in enumerate(((0, 1, 2), (2, 3, 0))):
        yield index+j if index >= 0 else index, [corners[k] for k in face], [uv[k] for k in face], [(0, 0, -2)]*3


class Occlusion(unittest.TestCase):
    def test_validation(self):
        params = bt.help("atlas_projection")["example"]["args"]
        for bad in (dict(occluder_uids=[1]), dict(occluder_uids=[2, 2]), dict(occluder_uids=[False]),
                    dict(occluder_uids=list(range(2, 35))), dict(extension="CLAMP"), dict(maps={}),
                    dict(maps={"ao": {"path": "file.png", "profile": {}}}), dict(tolerance=True),
                    dict(normal_tolerance_degrees=float("nan")), dict(maps={"ao": {}}, anisotropy=4)):
            self.assertEqual(bt.atlas_projection(**params, **bad)["error"]["code"], "INVALID_ARGUMENT")

    def test_depth_ownership(self):
        a = list(_panel(-2, -.3, right=.5))
        b = list(_panel(-3, -.5, left=0))
        rear = list(_panel(-4, .7))
        for blockers in (a+b+rear, rear+b+a):
            data = _summary(_panel(0), [8, 4], [16, 8], 1, [(0, 0), (4, 0)],
                            blockers=blockers, uids=[51, 52, 53])
            self.assertEqual([row["pixels"] for row in data["occluders"]], [16, 16, 0])
            self.assertEqual((data["covered_pixels"], data["target_pixels"], data["occluded_pixels"]), (0, 32, 32))
            self.assertEqual([p["occluder_uid"] for p in data["samples"]], [51, 52])
            self.assertIsNone(data["lod_range"])
            self.assertIsNone(data["maximum"])

    def test_other_slot_occludes_before_external_mesh(self):
        triangles = list(_panel(0))+list(_panel(-1, -.5, right=0))
        data = _summary(triangles, [8, 4], [16, 8], 1, [(0, 0), (7, 2)],
                        blockers=_panel(-2, -.8, right=.5), uids=[7])
        self.assertEqual((data["target_pixels"], data["covered_pixels"], data["occluded_pixels"]), (16, 8, 8))
        self.assertEqual(data["samples"][0], {"pixel": [0, 0], "hit": False})
        self.assertEqual(data["coverage"], .25)
        self.assertEqual(data["lod_floor_pixels"], [0, 8, 0, 0, 0])

    def test_unwrapped_derivatives_and_tie(self):
        for mode in ("REPEAT", "MIRROR", "EXTEND", "CLIP"):
            data = _summary(_panel(0, shift=.5), [8, 4], [32, 8], 1, [(3, 0), (4, 0)],
                            blockers=_panel(-2), uids=[5], extension=mode)
            self.assertEqual(data["covered_pixels"], 32)
            self.assertEqual(data["lod_range"], [2, 2])
            a, b = data["samples"]
            self.assertEqual(a["dx"], b["dx"])
            self.assertEqual(b["uv"][0], 1.0625)
            self.assertEqual(b["addressed_uv"], address(b["uv"], mode))

    def test_negative_and_integer_tiles(self):
        self.assertEqual(address([-.2, 2.5], "REPEAT"), [.8, .5])
        self.assertEqual(address([-1, 2.25], "MIRROR"), [1, .25])
        self.assertEqual(address([0, 1], "EXTEND"), [0, 1])
        self.assertIsNone(address([-1, .25], "CLIP"))


class ScreenMaps(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.core = bytes([1, 1, 2, 2])*4
        self.maps = dict(ao=self.image("ao", [(255,)*3]*2+[(0,)*3]*2),
                         normal=self.image("normal", [(255, 128, 128)]*2+[(128, 255, 128)]*2))

    def image(self, name, row):
        path = self.folder/(name+".png")
        path.write_bytes(png(4, 4, b"".join(map(bytes, row))*4))
        profile = inspect_stage(path, self.core, 4, 4, 0)["profile"]
        return dict(path=str(path), profile=profile)

    def checker(self, mode, tolerance=0, degrees=1.):
        args = prepare_maps(self.maps, [4, 4], 1, tolerance, degrees)
        return ScreenCheck(args, (4, 4), mode, tolerance, degrees)

    def test_offset_validation(self):
        args = bt.help("atlas_projection")["example"]["args"]
        for offsets in ([False], [.1, .1], [0], [float("nan")], [1.01], [-2], [.1, .2, .3, .4, .5], None):
            reply = bt.atlas_projection(**args, maps=self.maps, bleed_offsets=offsets)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        reply = bt.atlas_projection(**args, bleed_offsets=[.125])
        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_discrete_offsets_count_union_once(self):
        review = OffsetReview(self.checker("REPEAT"), [-1., .25, 1.])
        first = review.measure(0, 0, [.125, .5], 0.)
        self.assertEqual(first["status"], "PASS")
        self.assertEqual(first["failed_offsets"], [.25, 1.])
        self.assertEqual(review.result()["status"], "PASS")
        second = review.measure(1, 0, [.125, .5], 2.)
        self.assertEqual(second["status"], "FAIL")
        result = review.result()
        self.assertEqual(result["failed_pixels"], 1)
        extra = result["offset_review"]
        self.assertEqual(extra["any_failed_pixels"], 2)
        self.assertEqual(extra["extra_failed_pixels"], 1)
        self.assertEqual([r["failed_pixels"] for r in extra["samples"]], [1, 2, 2])

    def test_offset_clipped(self):
        review = OffsetReview(self.checker("CLIP"), [.125])
        self.assertEqual(review.measure(0, 0, [-1., 0.], .5), dict(status="CLIPPED"))
        row = review.result()["offset_review"]["samples"][0]
        self.assertEqual((row["status"], row["clipped_pixels"]), ("NO_SAMPLES", 1))

    def test_offset_non_core(self):
        base = self.checker("REPEAT")
        base.tags = bytes(16)
        review = OffsetReview(base, [-.125, .125])
        self.assertEqual(review.measure(0, 0, [.5, .5], .5), dict(status="NON_CORE"))
        for row in review.result()["offset_review"]["samples"]:
            self.assertEqual((row["status"], row["non_core_pixels"]), ("NO_SAMPLES", 1))

    def test_composite_offsets_preserve_model_and_no_reference(self):
        from BlenderTools._atlas_blend import Composite

        offsets = OffsetReview(self.checker("REPEAT"), [-.25, .25])
        combined = Composite(offsets)
        first = offsets.measure(0, 0, [.125, .5], 0.)
        row = combined.review(0, 0, [(.5, first)], [])
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["failed_offsets"], [.25])
        summary = combined.summary()
        self.assertEqual(summary["offset_review"]["extra_failed_pixels"], 1)
        self.assertEqual(summary["offset_review"]["any_failed_pixels"], 1)
        self.assertEqual(summary["offset_review"]["samples"][0]["failed_pixels"], 0)

    def test_front_and_composite_exposure_differ(self):
        from BlenderTools._atlas_blend import Composite

        offsets = OffsetReview(self.checker("REPEAT", 100, 90), [-.5, .5])
        combined = Composite(offsets)
        first = offsets.measure(0, 0, [0., .5], 0.)
        row = combined.review(0, 0, [(.25, first)], [])
        self.assertEqual(first["status"], "FAIL")
        self.assertEqual(row["status"], "PASS")
        self.assertEqual(row["ao"], 127.5*.25)
        self.assertEqual(row["failed_offsets"], [])
        self.assertEqual(combined.summary()["offset_review"]["any_failed_pixels"], 0)

    def test_repeat_across_edge(self):
        c = self.checker("REPEAT")
        self.assertEqual(c.result()["status"], "NO_SAMPLES")
        for u in (0., 1., -2.):
            r = c.measure(1, 2, [u, .5], 0)
            self.assertEqual(r["seam_foreign"], .5)
            self.assertEqual(r["ao"]["error"], 127.5)
            self.assertAlmostEqual(r["normal"]["error"], 44.775, places=2)
        self.assertEqual(c.result()["failed_pixels"], 3)
        self.assertEqual(c.result()["seam_foreign_pixels"], 3)
        self.assertEqual(self.checker("REPEAT", 128, 45).measure(1, 1, [0., .5], 0)["status"], "PASS")

    def test_fractional_lod_per_tap_and_internal_boundary(self):
        c = self.checker("REPEAT")
        # 基础层首个纹素中心的外来权重 0，第一层为 1/4，两层各占一半。
        r = c.measure(0, 0, [.125, .5], .5)
        self.assertEqual(r["foreign"], .125)
        self.assertEqual(r["ao"]["error"], 255/8)
        r = c.measure(1, 1, [.5, .5], 0)
        self.assertEqual((r["foreign"], r["seam_foreign"]), (.5, 0))
        self.assertEqual(c.result()["seam_peaks"]["ao"]["pixel"], [0, 0])
        self.assertEqual(c.result()["peaks"]["ao"]["pixel"], [1, 1])

    def test_clamp_mirror_and_clip(self):
        for mode in ("EXTEND", "MIRROR"):
            r = self.checker(mode).measure(0, 0, [0., .5], 0)
            self.assertEqual((r["foreign"], r["ao"]["error"], r["border"]), (0, 0, 0))
        c = self.checker("CLIP")
        self.assertEqual(c.measure(1, 1, [-.1, .5], 0)["status"], "CLIPPED")
        self.assertEqual(c.result()["status"], "NO_SAMPLES")
        r = c.measure(2, 1, [0., .5], 0)
        self.assertEqual((r["foreign"], r["border"], r["ao"]["error"]), (0, .5, 127.5))

    def test_reject_changed_file_and_wrong_size(self):
        self.maps["ao"]["path"] = self.maps["normal"]["path"]
        with self.assertRaises(QueryError) as error:
            self.checker("REPEAT")
        self.assertEqual(error.exception.code, "ATLAS_CHANGED")
        with self.assertRaises(QueryError):
            prepare_maps(self.maps, (8, 4), 1, 0, 1.)

    def test_uniform_visibility_shift_invariance(self):
        def sample(shift):
            c = self.checker("REPEAT")
            return _summary(_panel(0, shift=shift), [4, 4], [4, 4], 1, [(1, 2)],
                            extension="REPEAT", checker=c, blockers=_panel(-2, -.3, right=0), uids=[7])
        a, b = sample(.125), sample(-1.875)
        self.assertEqual(a["bleed"]["checked_pixels"], 8)
        self.assertEqual(a["bleed"]["peaks"]["ao"]["error"], b["bleed"]["peaks"]["ao"]["error"])
        self.assertEqual(a["samples"][0]["occluder_uid"], 7)
