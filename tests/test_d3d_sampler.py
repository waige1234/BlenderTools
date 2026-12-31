"""离线检查采样器约定，不加载运行库，不接触实际显卡。"""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import unittest

from tools._d3d_sampler import Sampler, _check, _layers, _matrix


class SamplerContract(unittest.TestCase):
    def test_device_lifetime(self):
        with self.assertRaises(ValueError):
            Sampler("AUTO")
        dev = Sampler("WARP")
        self.assertTrue(dev.closed)
        with self.assertRaises(RuntimeError):
            dev.sample([], 64, [])
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.assertRaisesRegex(RuntimeError, "线程"):
                pool.submit(dev.__enter__).result()
        self.assertTrue(dev.closed)
        with self.assertRaisesRegex(RuntimeError, "0x80070057"):
            _check(-2147024809, "Map")

    def test_mask_parameters(self):
        dev = Sampler("HARDWARE")
        for change in (dict(threshold=-1), dict(threshold=1.1), dict(opacity=float("nan")),
                       dict(color=(1., 1.)), dict(color=(0., -1., 0.)), dict(mask_levels=None)):
            args = dict(levels=[], size=64, matrix=[], mask_levels=[], mask_matrix=[], opacity=.5)
            with self.assertRaises(ValueError):
                dev.blend(**(args | change))

    def test_rows(self):
        self.assertEqual(_matrix([[1, 2, 3], [4, 5, 6]]), [1, 2, 3, 0, 4, 5, 6, 0])
        for bad in ([], [[1, 2], [1, 2]], [[1, 2, 3], [1, 2, 65537]],
                    [[1, 2, 3], [4, float("inf"), 6]]):
            with self.assertRaises(ValueError):
                _matrix(bad)

    def test_mip_dimensions_and_format(self):
        class Image:
            def __init__(self, h, w, channels=4, dtype="f", finite=True):
                self.shape = (h, w, channels)
                self.dtype, self.ndim, self.finite = dtype, 3, finite

        backend = SimpleNamespace(ndarray=Image, float32="f", ascontiguousarray=lambda x: x,
                                  isfinite=lambda x: SimpleNamespace(all=lambda: x.finite))
        valid = [Image(3, 8), Image(1, 4), Image(1, 2), Image(1, 1)]
        self.assertEqual(_layers(backend, valid), valid)
        for bad in ([], valid+[Image(1, 1)], valid[::2], [Image(0, 1)], [Image(4097, 1)],
                    [Image(3, 8, 3)], [Image(3, 8, dtype="d")], [Image(1, 1, finite=False)]):
            with self.assertRaises(ValueError):
                _layers(backend, bad)


if __name__ == "__main__":
    unittest.main()
