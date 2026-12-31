"""不启动 D3D11，检查覆盖率采集参数、记录名称与退出路径。"""

from math import hypot
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import _coverage_capture as capture
from tools._d3d_sampler import Sampler, _FILTERS


class _Device:
    def __init__(self, kind):
        self.info = dict(driver=kind, software=kind == "WARP")
        self.closed = True

    def __enter__(self):
        self.closed = False
        return self

    def __exit__(self, *args):
        self.closed = True

    def sample(self, images, side, transform, mode="TRILINEAR"):
        return transform, mode

    def blend(self, raw, side, transform, masks, mask_transform, opacity, **opts):
        return (transform, mask_transform, opacity, opts["threshold"], opts["mask_mode"],
                opts["shade"], opts.get("coverage_grid", 1))


class CoverageCapture(unittest.TestCase):
    def test_transform_and_states(self):
        u, v = capture._MASK
        self.assertAlmostEqual(u[0]*u[1]+v[0]*v[1], 0)
        self.assertNotEqual(u[1], 0)
        self.assertAlmostEqual(128*hypot(u[0], v[0]), 224.)
        self.assertAlmostEqual(128*hypot(u[1], v[1]), 64.)
        for ratio in (2, 4, 8, 16):
            self.assertEqual(_FILTERS[f"AF{ratio}"], (0x55, ratio, 15))

    def test_grid_requires_threshold(self):
        device = Sampler("HARDWARE")
        for grid, cutoff in ((True, .5), (4., .5), (-1, .5), (8, .5), (4, None)):
            with self.subTest(grid=grid, cutoff=cutoff), self.assertRaises(ValueError):
                device.blend([], 32, [], [], [], .7, threshold=cutoff, coverage_grid=grid)
        with self.assertRaises(RuntimeError):  # 合法组合才进入设备检查。
            device.blend([], 32, [], [], [], .7, threshold=0., coverage_grid=4)

    def _run(self, devices):
        mip = dict(raw=0, member1=1, member2=2, weights=3)
        backend = SimpleNamespace(concatenate=lambda rows, axis: rows)
        with patch.object(capture, "Sampler", side_effect=devices), \
                patch.object(capture.reference.atlas, "_mips", return_value=[mip]):
            return capture._capture(backend, None, None, [])

    def test_capture_contract(self):
        devices = [_Device(kind) for kind in capture._DEVICES]
        arrays, report = self._run(devices)
        self.assertTrue(all(d.closed for d in devices))
        self.assertTrue(all(d["released"] for d in report.values()))
        self.assertEqual(len(arrays), 222)
        for driver in ("HARDWARE", "WARP"):
            for side in (64, 48, 32):
                base = f"{driver}_{side}"
                self.assertEqual(arrays[base], [(capture._ATLAS, "TRILINEAR")]*4)
                for mode in ("BASE", "NEAREST_MIP", "TRILINEAR", "AF2", "AF4", "AF8"):
                    key = f"{base}_{mode}"
                    self.assertEqual(arrays[key], (capture._MASK, mode))
                    for name, grid in (("clip", 1), ("grid4", 4)):
                        self.assertEqual(arrays[key+"_"+name],
                                         (capture._ATLAS, capture._MASK, .7, .5, mode, True, grid))

    def test_release_after_failure(self):
        device = _Device("HARDWARE")
        with patch.object(device, "blend", side_effect=RuntimeError("readback")):
            with self.assertRaisesRegex(RuntimeError, "readback"):
                self._run([device])
        self.assertTrue(device.closed)


if __name__ == "__main__":
    unittest.main()
