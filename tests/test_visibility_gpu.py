"""离屏可见性对照的几何和寻址检查。无需 OpenGL、NumPy 或宿主。"""

import unittest

from tools.probe_visibility_gpu import _CASES, _RECTS, _address, _mapping, _uv, _vertices


class VisibilityGPU(unittest.TestCase):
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
