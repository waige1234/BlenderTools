"""不需要图形设备或第三方模块的可选离屏验证回执检查。"""

from pathlib import Path
from math import log2
from tempfile import TemporaryDirectory
import unittest

from tools.probe_atlas_gpu import _cases, _model, _verify, probe
from tools.probe_camera_gpu import _vertices
from tools.review_atlas_camera import SETUPS


def _fixture():
    rows = [dict(case, valid_pixels=12544, actual_anisotropy=[case["anisotropy"]],
                 lod_range=[3, 3], foreign_pixels=896) for case in _cases()]
    rows[0].update(lod_range=[0, 0], foreign_pixels=0)
    blocks = {}
    for name, fmt, stride in (("ao_bc", "0x83f0", 8), ("normal_bc", "0x83f3", 16)):
        blocks[name] = [dict(compressed=True, format=fmt, level=i, size=128 >> i,
                             bytes=max(1, 32 >> i)**2*stride) for i in range(8)]
    return dict(rows=rows, blocks=blocks)


class AtlasGPU(unittest.TestCase):
    def test_gradients(self):
        rows = list(_cases())
        footprint = _model()
        combinations = {(r["distance"], r["aspect"], r["anisotropy"]) for r in rows}
        self.assertEqual(len(rows), 30)
        self.assertEqual(len(combinations), 30)
        for r in rows:
            self.assertEqual(r["dx"], [r["distance"]*r["aspect"]/128, 0])
            self.assertEqual(r["dy"], [0, r["distance"]/128])
            expected = log2(r["distance"]*max(1, r["aspect"]/r["anisotropy"]))
            self.assertAlmostEqual(footprint(r["dx"], r["dy"], [128, 128], r["anisotropy"])["lod"], expected)

    def test_camera_clip_and_uv(self):
        for setup in SETUPS:
            name, kind, depth, tilt, shift = setup
            vertices = _vertices(setup, 160 if tilt else 128, 96 if tilt else 128)
            self.assertEqual(vertices[:1]+vertices[2:3], vertices[3:5])
            self.assertEqual(vertices[0][-2:], (.125, .1875))
            self.assertEqual(vertices[2][-2:], (.9375, .625))
            self.assertTrue(all(-w < z < w for _, _, z, w, _, _ in vertices))
            if not tilt:
                scale = 4 if kind == "ORTHO" else depth
                self.assertAlmostEqual(vertices[0][0]/vertices[0][3], 2*(shift-1)/scale)
                self.assertAlmostEqual(vertices[2][1]/vertices[2][3], 2/scale)
                self.assertEqual(vertices[0][0] < -vertices[0][3], name == "cropped")
            else:
                self.assertLess(vertices[0][3], vertices[2][3])

    def test_compression_and_projection_evidence(self):
        _verify(_fixture(), 12544)
        for damage in (lambda r: r["blocks"]["normal_bc"][0].update(compressed=False),
                       lambda r: r["blocks"]["ao_bc"][-1].update(bytes=1),
                       lambda r: r["blocks"]["ao_bc"].pop(),
                       lambda r: r["rows"][2].update(actual_anisotropy=[1]),
                       lambda r: r["rows"][1].update(valid_pixels=0),
                       lambda r: r["rows"][3].update(lod_range=[2, 1]),
                       lambda r: r["rows"].pop()):
            record = _fixture()
            damage(record)
            with self.assertRaises((RuntimeError, ValueError)):
                _verify(record, 12544)

    def test_existing_destination_stops_before_gpu_import(self):
        with TemporaryDirectory() as folder:
            with self.assertRaises(FileExistsError):
                probe(Path(folder)/"missing", folder)
            self.assertFalse(list(Path(folder).iterdir()))
