"""双层设备采集的纯数值与调用约定。离线不创建图形设备。"""

from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from tools import _joint_capture as capture
from tools._d3d_sampler import Sampler


class JointCapture(unittest.TestCase):
    def test_projection_derivatives(self):
        side, eps = 48, 1e-4
        for matrix in (capture._ATLAS, capture._MASK):
            for i, j in capture._OFFSETS:
                x, y = 17+i, 9+j
                uv, dx, dy = capture._project(matrix, side, x, y)
                for sx, sy, expected in ((eps, 0, dx), (0, eps, dy)):
                    hi = capture._project(matrix, side, x+sx, y+sy)[0]
                    lo = capture._project(matrix, side, x-sx, y-sy)[0]
                    for a, b, v in zip(hi, lo, expected, strict=True):
                        self.assertAlmostEqual((a-b)/(2*eps), v, places=10)
                other = capture._shifted(matrix, capture._SHIFT)
                shifted, d1, d2 = capture._project(other, side, x, y)
                self.assertEqual((dx, dy), (d1, d2))
                for a, b, c in zip(uv, capture._SHIFT, shifted, strict=True):
                    self.assertAlmostEqual(a+b, c)

    def test_boundaries(self):
        matrix = ((1., 0., 0.), (0., 1., 0.))
        self.assertEqual(capture._project(matrix, 32, -.5, -.5)[0], (0., 0.))
        self.assertEqual(capture._project(matrix, 32, 31.5, 31.5)[0], (1/1.45, 1/1.45))
        self.assertEqual(capture._OFFSETS[0], (0., 0.))
        self.assertEqual(set(capture._OFFSETS[1:]), {(x, y) for x in (-.25, .25) for y in (-.25, .25)})

    def test_sampler_validation(self):
        device = Sampler("HARDWARE")
        for kwargs in (dict(offset=(.1,)), dict(offset=(True, 0)), dict(offset=(-.51, .4)),
                       dict(perspective=float("nan")), dict(perspective=-1.), dict(perspective=2)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                device.sample([], 64, capture._ATLAS, **kwargs)
        with self.assertRaises(ValueError):
            device.blend([], 32, [], [], [], .7, threshold=.5, second_matrix=capture._MASK, coverage_grid=4)

    def test_capture_contract(self):
        def device(kind):
            mock = MagicMock()
            mock.__enter__.return_value = mock
            mock.info = dict(driver=kind, software=kind == "WARP")
            mock.closed = True
            mock.sample.side_effect = lambda chain, side, matrix, *args, **opts: (matrix, opts)
            mock.blend.side_effect = lambda *args, **opts: opts
            return mock

        backend = SimpleNamespace(concatenate=lambda rows, axis: rows)
        layers = [dict(raw=0, member1=1, member2=2, weights=3)]
        with patch.object(capture, "Sampler", side_effect=device), \
                patch.object(capture.reference.atlas, "_mips", return_value=layers):
            arrays, info = capture._capture(backend, None, None, [])
        self.assertEqual(len(arrays), 330)
        for driver in capture._DEVICES:
            self.assertTrue(info[driver]["released"])
            for side in capture._SIDES:
                for n, offset in enumerate(capture._OFFSETS):
                    prefix = f"{driver}_{side}_{n}"
                    view = dict(offset=offset, perspective=capture._WARP)
                    self.assertEqual(arrays[prefix], [(capture._ATLAS, view)]*4)
                    for mode in capture._MODES:
                        key = prefix+"_"+mode
                        first, second = arrays[key], arrays[key+"_second"]
                        self.assertEqual(first, (capture._MASK, view))
                        self.assertEqual(second, (capture._shifted(capture._MASK, capture._SHIFT), view))
                        for label, _, threshold, shift in capture._LAYERS:
                            transform = capture._shifted(capture._MASK, shift)
                            self.assertEqual(arrays[key+"_"+label], dict(
                                view, threshold=threshold, second_matrix=transform, mask_mode=mode, shade=True))


if __name__ == "__main__":
    unittest.main()
