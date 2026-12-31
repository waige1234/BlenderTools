"""用矩形精确覆盖复核推荐间距、实际位置和缩小后的逐岛读数。"""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import BlenderTools as bt
from BlenderTools._atlas_edges import inspect_stage
from BlenderTools._atlas_islands import _encode
from test_atlas_edges import png
from tools.review_atlas_spacing import CASES, _layout, _owner, reference


class AtlasSpacing(unittest.TestCase):
    def test_recommended_settings(self):
        for level, pixels in ((1.5, 5), (2.5, 11)):
            reply = bt.atlas_spacing(image_size=[128, 64], levels=[level], filters=["TRILINEAR"])
            self.assertTrue(reply["ok"], reply)
            data = reply["data"]
            self.assertTrue(data["feasible"])
            self.assertEqual((data["margin_px"], data["gap_px"]), (pixels, 2*pixels))
            self.assertEqual(data["pack_args"], dict(image_size=[128, 64], margin_px=pixels))
            self.assertEqual(data["bake_args"], dict(margin_px=pixels))

    def measure(self, gap_per_side, shift, padding):
        boxes = _layout(gap_per_side, shift)
        cells = [(x, y) for y in range(64) for x in range(128)]
        labels = bytes(_owner(boxes, x, y, 0) for x, y in cells)
        owners = bytes([0, 1, 1, 2][i] for i in labels)
        colors = bytes(255 if _owner(boxes, x, y, padding) == i else 0
                       for x, y in cells for i in (1, 2, 3))
        opts = dict(levels=[2.5], filters=["TRILINEAR"])
        with TemporaryDirectory() as folder:
            path = Path(folder).resolve()/"sample.png"
            path.write_bytes(png(128, 64, colors))
            base = inspect_stage(path, owners, 128, 64, padding)["profile"]
            opts["profile"] = _encode(base, labels, [[1, 0], [1, 1], [2, 0]])
            result = bt.atlas_spacing(image_size=[128, 64], **opts)
            self.assertTrue(result["ok"], result)
            read = bt.atlas_mipmaps(path=str(path), points=[[end-1, 24] for _, _, end, _ in boxes], **opts)
            self.assertTrue(read["ok"], read)
            return result["data"]["fixed"], read["data"]["results"][0]

    def test_phase(self):
        for name, p, shift in CASES:
            with self.subTest(name=name):
                fixed, row = self.measure(p, shift, p)
                counts, rgb = reference(p, shift)
                self.assertEqual({k: row[k] for k in counts}, counts)
                self.assertEqual([item["actual"] for item in row["samples"]], rgb)
                if name == "short":
                    self.assertEqual((fixed["status"], fixed["minimum_margin_px"]), ("REPACK", None))
                    self.assertEqual((row["same_object_pixels"], row["foreign_pixels"],
                                      row["background_pixels"]), (32, 32, 4))
                    self.assertEqual(rgb[:2], [[254, 1, 0], [0, 254, 1]])
                else:
                    self.assertEqual((fixed["status"], fixed["minimum_margin_px"]), ("COVERED", p))
                    self.assertEqual((row["risk_pixels"], row["status"]), (0, "PASS"))

    def test_ready_for_wider_padding(self):
        # 与 short 保持相同的 10 像素外扩，但已按 11 像素预留位置。
        fixed, row = self.measure(11, 0, 10)
        self.assertEqual((fixed["status"], fixed["minimum_margin_px"]), ("EXPAND", 11))
        self.assertGreater(row["background_pixels"], 0)
        self.assertEqual((row["same_object_pixels"], row["foreign_pixels"]), (0, 0))
