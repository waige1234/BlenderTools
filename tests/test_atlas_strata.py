"""分层子点、投影归属、独立错位、预算与快速路径等价性。"""

from unittest.mock import patch
import unittest

import BlenderTools as bt
from BlenderTools._atlas_address import ScreenCheck
from BlenderTools._atlas_joint_coverage import JointCoverage
from BlenderTools._atlas_strata import _PATTERNS, _pattern, allocate, crosses
from BlenderTools._atlas_subpixels import validate_edges
from BlenderTools._core import QueryError
from tools.review_atlas_strata import review
import test_atlas_address as fixture
from test_atlas_joint_coverage import _mask, _screen
from test_mask_sampling import _bind, _planes


def _view(target, blockers=(), budget=64, **kwargs):
    options = validate_edges(dict(budget=budget, pattern="STRATIFIED"), 2)
    return _screen(target, blockers, grid=2, edge_sampling=options, **kwargs)['joint']


class Strata(unittest.TestCase):
    def test_invalid(self):
        args = bt.help("atlas_projection")["example"]["args"]
        for grid, changes in [(2, dict(pattern=v)) for v in ("x", [], 1, None)]+[(4, {}), (2, dict(grid=4))]:
            opts = dict(budget=16, pattern="STRATIFIED") | changes
            self.assertEqual(bt.atlas_projection(**args, joint_grid=grid, edge_sampling=opts)["error"]["code"],
                             "INVALID_ARGUMENT")
        self.assertEqual(validate_edges(dict(budget=16, pattern="GRID"), 2),
                         validate_edges(dict(budget=16), 2))
        with self.assertRaises(RuntimeError):
            review(None, dict(restored=False))

    def test_distribution(self):
        offsets = {(.38, .36), (.88, .36), (.12, .64), (.62, .64)}
        for n, patterns in _PATTERNS.items():
            for points in patterns:
                self.assertEqual(sorted(i for i, *_ in points), list(range(n)))
                self.assertEqual(sorted(j for _, j, *_ in points), list(range(n)))
                self.assertFalse(offsets.intersection((x, y) for _, _, x, y in points))
                for start in range(0, n, 16):
                    cells = {(int(x*4), int(y*4)) for _, _, x, y in points[start:start+16]}
                    self.assertEqual(len(cells), 16)
                self.assertAlmostEqual(sum(x for _, _, x, _ in points), n/2)

    def test_budget(self):
        self.assertEqual(allocate([], 65536), {})
        for k in range(600):
            plan = allocate(list(range(7)), k)
            self.assertEqual(sum(plan.values()), min(448, k//16*16))
            self.assertTrue(all(v in (16, 32, 48, 64) for v in plan.values()))
            self.assertEqual(list(plan.values()), sorted(plan.values(), reverse=True))

    def test_single_slit(self):
        for n in (16, 32, 48, 64):
            q = _view(fixture._panel(0, left=-.04, right=.18), budget=n+9)
            data = q["edge_sampling"]
            count = sum(.48 <= x < .59 for _, _, x, _ in _pattern(0, 0, n))
            self.assertEqual(data["used"], n)
            self.assertEqual(data["refined"]["effective_pixels"], count/n)
            self.assertEqual(data["refined"]["samples"][0]["points"], n)
            self.assertEqual(data["extra_visits"], count)

    def test_sloping_polygon(self):
        # 细三角形的两条斜边穿过同一像素，任意子点均只归属一次。
        vertices = [(-1., -1., 0., 1.), (1., .8, 0., 1.), (1., 1., 0., 1.)]
        for n in (16, 32, 48, 64):
            tri = (0, vertices, [(0., 0.), (1., 0.), (1., 1.)], [(0, 0, -1)]*3)
            q = _view([tri], budget=n)["edge_sampling"]
            count = sum(.9*x <= y <= x for _, _, x, y in _pattern(0, 0, n))
            self.assertEqual(q["refined"]["effective_pixels"], count/n)

    def test_hidden_subpixel(self):
        cut = _bind(mode="CLIP", filter="BASE", threshold=.24)
        cut.mode, cut.linear = "REPEAT", True
        self.assertTrue(crosses(cut, _planes(width=4), 0, 0))
        target = fixture._panel(0)
        blockers = list(_mask(-2, -.5, cut))
        q = _view(target, blockers)["edge_sampling"]
        self.assertEqual(q["footprint_candidates"], 1)
        self.assertAlmostEqual(q["refined"]["effective_pixels"], 8/64)
        self.assertEqual(q["review"]["grid"], 2)

    def test_review_invariance(self):
        def view(n):
            q = _view(fixture._panel(0, left=-.95), budget=n)
            return q["edge_sampling"]
        a = view(0)
        for n in (16, 33, 48, 64):
            self.assertEqual(a["review"], view(n)["review"])

    def test_raster_limit(self):
        with patch("BlenderTools._atlas_strata._VISITS", 0), self.assertRaises(QueryError) as exc:
            _view(fixture._panel(0, left=-.94))
        self.assertEqual(exc.exception.code, "LIMIT_EXCEEDED")

    def test_same_readings(self):
        maps = fixture.ScreenMaps()
        maps.setUp()
        self.addCleanup(maps.doCleanups)
        for extension in ("REPEAT", "MIRROR", "EXTEND", "CLIP"):
            checker = maps.checker(extension)
            for x in (-.07, .2, .48, .99, 1.025):
                for lod in (0., .7, 1.125, 2.):
                    quick = checker.contribution(0, 0, (x, .25), lod)
                    slow = checker.measure(0, 0, (x, .25), lod)
                    if slow["status"] in ("PASS", "FAIL") and any(
                            slow[k]["error"] is None for k in ("normal", "ao")):
                        self.assertEqual(quick["status"], slow["status"])
                        self.assertTrue(any(quick[k]["error"] is None for k in ("normal", "ao")))
                        continue
                    self.assertEqual(quick["status"], slow["status"])
                    if "normal" in slow:
                        self.assertEqual(quick["normal"]["error"], slow["normal"]["error"])
                        for k in ("actual", "isolated"):
                            self.assertEqual(quick["ao"][k][0], slow["ao"][k][0])

    def test_pair(self):
        maps = fixture.ScreenMaps()
        maps.setUp()
        self.addCleanup(maps.doCleanups)

        def query():
            cut = _bind(mode="CLIP", filter="BASE", threshold=.4)
            cut.linear = True
            return _view(fixture._panel(0), list(_mask(-2, -.3, cut)), checker=maps.checker("REPEAT"))

        result = query()
        with patch.object(JointCoverage, "_pair", return_value=None), \
                patch.object(ScreenCheck, "contribution", ScreenCheck.measure):
            self.assertEqual(query(), result)
