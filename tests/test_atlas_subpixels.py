"""回归细轮廓候选、独立样点、预算与归属。"""

import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._atlas_address import OffsetReview
from BlenderTools._atlas_camera import _summary
from BlenderTools._atlas_subpixels import _compare, _crossings, validate_edges
from BlenderTools._core import QueryError
from tools.review_atlas_subpixels import _expected, review
import test_atlas_address as fixtures


def _read(target, *, blockers=(), side=1, grid=2, grid_size=8, checker=None, **options):
    return _summary(target, (side, side), (4, 4), 1, [(0, 0)], uids=[17], blockers=blockers,
                    checker=checker, joint_grid=grid, edge_sampling=validate_edges(dict(options, grid=grid_size), grid))["joint"]


class Subpixels(unittest.TestCase):
    def test_parameters(self):
        args = bt.help("atlas_projection")["example"]["args"]
        for bad in ([], {}, dict(budget=True), dict(budget=-1), dict(budget=2**24+1), dict(budget=0, grid=2),
                    dict(budget=0, review_grid=1), dict(budget=1, x=1), dict(budget=1, band=float("nan"))):
            result = bt.atlas_projection(**args, joint_grid=2, edge_sampling=bad)
            self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(bt.atlas_projection(**args, edge_sampling={"budget": 1})["error"]["code"],
                         "INVALID_ARGUMENT")

    def test_unseen_thin_face(self):
        def view(budget):
            return _read(fixtures._panel(0, left=-.96, right=-.72), budget=budget)
        a, b = view(63), view(64)
        self.assertFalse(b["samples"][0]["hit"])
        first, second = (q.pop("edge_sampling") for q in (a, b))
        self.assertEqual(a, b)
        self.assertEqual(first["used"], 0)
        self.assertEqual(first["review"], second["review"])
        self.assertEqual(second["thin_targets"], 2)
        self.assertEqual(second["recovered_geometry"], 1)
        self.assertEqual(second["refined"]["effective_pixels"], .125)
        self.assertEqual(second["extra_visits"], 8)

    def test_review_only_miss_outside_selection(self):
        data = _read(fixtures._panel(0, left=-.78, right=-.74), budget=0)["edge_sampling"]
        self.assertEqual(data["comparison"]["review_only_hits"], 1)
        self.assertEqual(data["comparison"]["unrefined_changes"], 1)
        self.assertEqual(data["review"]["effective_pixels"], .25)
        self.assertEqual(data["refined"]["effective_pixels"], 0.)

    def test_partial_blocker(self):
        row = _read(fixtures._panel(0), blockers=fixtures._panel(-2, -.5, -.96, -.72),
                    budget=65, review_grid=0)["edge_sampling"]
        self.assertNotIn("review", row)
        self.assertEqual(row["thin_others"], 2)
        self.assertEqual(row["used"], 64)
        self.assertEqual(row["refined"]["effective_pixels"], .875)

    def test_aligned_diagonal(self):
        q = _read(fixtures._panel(0), side=8, budget=1024)["edge_sampling"]
        self.assertEqual(q["candidates"], 0)
        self.assertEqual(q["refined"]["effective_pixels"], 64.)
        self.assertEqual(q["review"]["effective_pixels"], 64.)

    def test_roundoff_near_grid_line(self):
        q = _read(fixtures._panel(0, left=-.999999), side=8, budget=4096)["edge_sampling"]
        self.assertEqual(q["used"], 0)
        self.assertEqual(q["refined"]["geometry_pixels"], 64)

    def test_interior_crossings(self):
        self.assertEqual(list(_crossings((0, 0), (4, 0), (4, 4))), [])
        for a, b in (((0, 0), (3, 3)), ((3, 3), (0, 0))):
            self.assertEqual(list(_crossings(a, b, (3, 3))), [(0, 0), (1, 1), (2, 2)])
        self.assertEqual(list(_crossings((.5, 1.5), (1.5, 1.5), (2, 2))), [(0, 1), (1, 1)])

    def test_budget_and_review_isolation(self):
        def run(budget, review_grid):
            return _read(fixtures._panel(0, left=-.94, right=-.91), side=8, grid=4,
                         grid_size=16, budget=budget, review_grid=review_grid)["edge_sampling"]
        a, b, c = run(512, 0), run(512, 4), run(2048, 4)
        self.assertEqual(a["refined"], b["refined"])
        self.assertEqual(b["review"], c["review"])
        self.assertEqual(b["refined_pixels"], 2)
        self.assertEqual(c["refined_pixels"], 8)

    def test_raw_bleed(self):
        maps = fixtures.ScreenMaps()
        maps.setUp()
        self.addCleanup(maps.doCleanups)
        base = _read(fixtures._panel(0, left=-.9), side=4, budget=512,
                     checker=OffsetReview(maps.checker("REPEAT"), [.25]))
        self.assertIn("offset_review", base["bleed"])
        study = base["edge_sampling"]
        for k in ("refined", "review"):
            r = study[k]
            self.assertNotIn("offset_review", r["bleed"])
            self.assertEqual(r["covered_pixels"], r["bleed"]["checked_pixels"]+r["bleed"]["no_reference_pixels"])

    def test_missing_reference(self):
        row = {(0, 0): (1., .5, dict(status="NO_REFERENCE"))}
        other = {(0, 0): (1., .25, dict(status="FAIL")), (1, 0): (1., .75, dict(status="FAIL"))}
        r = _compare(row, other, {(1, 0)})
        self.assertEqual(r["review_only_failures"], 1)
        self.assertEqual(r["no_reference_pixels"], 1)
        self.assertEqual(r["unrefined_changes"], 1)

    def test_overflow(self):
        with patch("BlenderTools._atlas_subpixels._MAX", 3), self.assertRaises(QueryError) as exc:
            _read(fixtures._panel(0), side=2, budget=0)
        self.assertEqual(exc.exception.code, "LIMIT_EXCEEDED")

    def test_fixture(self):
        self.assertEqual(_expected(64, 24, 2)[0], 0.)
        self.assertEqual(_expected(64, 24, 8)[0], .25)
        with self.assertRaises(RuntimeError):
            review(None, dict(restored=False))
