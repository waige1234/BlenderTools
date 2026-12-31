"""设备对照的几何、错误分母和采样矩阵。无需启动设备。"""

from importlib.util import find_spec
from math import hypot
import unittest

from tools import probe_atlas_devices as probe


class DeviceCases(unittest.TestCase):
    def test_coords_and_matrices(self):
        for matrix, expected in ((probe._MASK, (1.25, .75)), (probe._ATLAS, (4.625, .875))):
            for axis, scale in enumerate(expected):
                self.assertAlmostEqual(hypot(*(row[axis] for row in matrix)), scale)
        self.assertEqual(probe._coords(((1, 0, 0), (0, 1, 0)), 64, 0, 63), (.5/64, 63.5/64))

    def test_combinations(self):
        self.assertEqual(len(probe._SIDES)*len(probe._MODES)*len(probe._LAYERS), 48)
        self.assertEqual(probe._DEVICES, ("HARDWARE", "WARP"))

    @unittest.skipUnless(find_spec("numpy"), "optional device probe")
    def test_scope_and_weights(self):
        import numpy as np
        first, second = np.array([True, True, False, False]), np.array([True, False, True, False])
        self.assertEqual(probe._classify(np, first, second, first | second),
                         dict(count=3, actual=2, predicted=2, missed=1, false_positives=1))
        self.assertEqual(probe._classify(np, first, second, first)["false_positives"], 0)
        self.assertEqual(probe._opacity(np, np.array([.5, .51]), 1., .5).tolist(), [0., 1.])
        self.assertEqual(probe._opacity(np, np.array([.5, .51]), 1., None).tolist(), [.5, .51])

    @unittest.skipUnless(find_spec("numpy"), "optional device probe")
    def test_mask_ladder(self):
        import numpy as np
        levels = probe._masks(np)
        self.assertEqual([m.shape[0] for m in levels], [128, 64, 32, 16, 8, 4, 2, 1])
        self.assertEqual(levels[-1][0, 0].tolist(), [7., 0., 0., .5])
        self.assertEqual([m[0, 0, 3] for m in levels[:4]], [.0625, .1875, .1875, .1875])
        with self.assertRaises(ValueError):
            probe._read({"x": levels[-1]}, "x", 2)
        with self.assertRaises(ValueError):
            probe._read({"x": np.full((2, 2, 4), np.nan, dtype="float32")}, "x", 2)


if __name__ == "__main__":
    unittest.main()
