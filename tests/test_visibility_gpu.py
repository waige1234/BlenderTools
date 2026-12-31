"""离屏可见性对照的几何和寻址检查。无需 OpenGL、NumPy 或宿主。"""

import unittest

from tools.probe_visibility_gpu import (
    _CASES, _PANELS, _RECTS, _address, _cases, _mapping, _regions, _uv, _vertices,
)


class VisibilityGPU(unittest.TestCase):
    def test_cutout_instances(self):
        counts = {}
        for case in _cases(True):
            seen, front = set(), {}
            for key in sorted((*case["occluders"], "target"), key=lambda k: _PANELS[k][-1]):
                panel = {(x, y) for a, b, c, d in _regions(key, case) for y in range(b, d) for x in range(a, c)}
                front[key] = len(panel-seen)
                seen.update(panel)
            counts[case["name"]] = front
        self.assertEqual(len(counts), 13)
        self.assertEqual([counts[k]["target"] for k in ("clear", "faint", "half", "single", "spread")],
                         [4096, 4096, 3712, 3328, 2560])
        self.assertEqual(counts["overlap"], dict(target=2656, A=672, C=768, back=0))
        self.assertEqual(counts["reverse"], counts["overlap"])
        self.assertEqual(counts["full"], dict(target=0, full=4096))
        self.assertEqual(counts["target"], dict(target=2048))

    def test_cutout_threshold(self):
        # alpha=0.625 的格子在不透明度 0.8 时正好等于阈值，必须剔除。
        regions = list(_regions("A", dict(opacity=.8)))
        self.assertEqual(regions, [(56, 32, 64, 44), (48, 44, 56, 56), (40, 56, 48, 68), (32, 68, 40, 80)])
        self.assertEqual(len(list(_regions("A", dict(opacity=.81)))), 8)
        self.assertEqual(list(_regions("A", dict(opacity=.5))), [])

    def test_cutout_mapping(self):
        cases = {case["name"]: case for case in _cases(True)}
        self.assertEqual(cases["start"]["mapping"], ((1, 1), 0, (0, 0)))
        self.assertEqual(cases["turn"]["mapping"], _mapping("clear"))
        self.assertEqual(cases["subframe"]["mapping"], ((4.625, .875), 15, (.5478515625, -.109375)))
        self.assertEqual(cases["overlap"]["mapping"], _mapping("coarse"))
        self.assertEqual(cases["return"]["mapping"], cases["start"]["mapping"])
        self.assertEqual(cases["reverse"]["occluders"], cases["overlap"]["occluders"][::-1])
        self.assertEqual([c["name"] for c in _cases(False)], [name for name, _, _ in _CASES])

    def test_projection(self):
        self.assertEqual(len(set(case[0] for case in _CASES)), len(_CASES))
        for name, (a, b, c, d, depth) in _RECTS.items():
            verts = _vertices([name], _mapping("clear"))
            self.assertEqual(len(verts), 6)
            for x, y, z, w, _, _, label in verts:
                self.assertEqual(w, depth)
                self.assertLess(abs(z), w)
                self.assertEqual(tuple(_RECTS)[label-1], name)
                self.assertIn((x/w+1)*64, (a, c))
                self.assertIn((y/w+1)*64, (b, d))

    def test_unwrapped_derivatives(self):
        m = _mapping("clear")
        u0, v0 = _uv(m, 0, 0)
        self.assertEqual((u0, v0), (.125, -.25))
        self.assertAlmostEqual(_uv(m, 1, 0)[1]-v0, .625)
        self.assertAlmostEqual(_uv(m, 0, 1)[0]-u0, -.375)
        for name in ("coarse", "coarse_local", "coarse_extend", "coarse_mirror"):
            a = _uv(_mapping(name), .5/64, 32.5/64)
            b = _uv(_mapping(name), 1.5/64, 32.5/64)
            self.assertEqual((b[0]-a[0])*128, 16)
            self.assertEqual((a[0] % 1)*128, 4.25)
            self.assertEqual(a[1], .5390625)

    def test_edges(self):
        for mode, expected in (("REPEAT", [127, 0, 127, 0, 1]),
                               ("MIRROR", [0, 0, 127, 127, 126]),
                               ("EXTEND", [0, 0, 127, 127, 127]),
                               ("CLIP", [-1, 0, 127, -1, -1])):
            self.assertEqual([_address(i, mode) for i in (-1, 0, 127, 128, 129)], expected)
        self.assertEqual(_address(-129, "MIRROR"), 127)
        self.assertEqual(_address(-129, "REPEAT"), 127)
