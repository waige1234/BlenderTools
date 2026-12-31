"""大图集的预算、块边界、孤立样本和零边距回执。"""

from array import array
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch
import unittest

from BlenderTools import _atlas_bake as atlas, _atlas_margin as margin, _bake, _projection
from BlenderTools._atlas_limits import MAX_PIXELS
from BlenderTools._core import QueryError


class Pixels:
    def __init__(self, values):
        self.values = values

    def __len__(self):
        return len(self.values)

    def foreach_get(self, out):
        out[:] = self.values


class AtlasLargeTests(unittest.TestCase):
    def test_component_budget(self):
        self.assertEqual(MAX_PIXELS, 2048**2)
        self.assertEqual(_bake.pixel_budget(True), [4*MAX_PIXELS])
        self.assertEqual(_bake.pixel_budget(False), [4*1024**2])
        oversized = NS(pixels=range(4*(MAX_PIXELS+1)))
        self.assertEqual(_bake._pixels(oversized, [MAX_PIXELS+1, 1], _bake.pixel_budget(True)),
                         {"status": "LIMIT"})
        with patch.object(_projection.state, "source", return_value="unchanged") as source:
            _projection.recheck(dict(uid=3, sources=[], atlas_member=True))
            source.assert_called_once_with(3, atlas=True)

    def test_uniform_blocks_and_finite_guard(self):
        data = array("f", [0., 0., 0., 1.])*32770
        image = NS(pixels=Pixels(data))

        def inspect():
            return _bake._pixels(image, [32770, 1], _bake.pixel_budget(True))

        self.assertEqual(inspect()["status"], "UNIFORM")
        data[65536] = -0.
        self.assertEqual(inspect()["status"], "UNIFORM")
        data[-4] = .25
        self.assertEqual(inspect()["status"], "VARIED")
        self.assertEqual(inspect()["sha256"], sha256(data).hexdigest())
        for i in (0, 65536, 131072):
            data[i] = float("inf")
            self.assertEqual(inspect()["status"], "NONFINITE")
            data[i] = 0.

    def test_mixed_runs(self):
        n = 32770
        owners = bytearray(n)
        src = array("f", [1., 0., 1., 1.])*n
        dst = array("f", [0., 0., 0., 1.])*n
        for i in (0, 2, 16384, n-1):
            src[i*4+3] = -0.
        self.assertEqual(atlas._merge(src, dst, owners, 1), n-4)
        for i in (0, 1, 2, 16383, 16384, 16385, n-2, n-1):
            self.assertEqual(owners[i], 2 if src[i*4+3] else 0)
            self.assertEqual(dst[i*4], src[i*4+3])
        with self.assertRaises(QueryError) as conflict:
            atlas._merge(src, dst, owners, 2)
        self.assertEqual(conflict.exception.details["pixel"], 1)
        src[-1] = .999
        with self.assertRaises(QueryError) as ambiguous:
            atlas._merge(src, dst, bytearray(n), 2)
        self.assertEqual(ambiguous.exception.code, "ATLAS_AMBIGUOUS_PIXEL")

    def test_large_owner_map(self):
        width, height = 1025, 1024
        owners = bytearray(width*height)
        for y in range(2, height-2):
            i = y*width
            owners[i+2:i+510] = bytes([1])*508
            owners[i+515:i+1023] = bytes([2])*508
        donor = margin.donors(owners, width, height, 2)
        self.assertEqual(donor[0], 2*width+2)
        self.assertEqual(donor[512*width+511], 510*width+509)
        self.assertEqual(donor[512*width+512], -1)
        self.assertEqual(donor[512*width+513], 510*width+515)
        self.assertEqual(donor[512*width+1010], 512*width+1010)
        self.assertEqual(owners.count(0), width*height-1016*(height-4))

    def test_zero_margin_profile(self):
        path, owners = Path("plain.png"), bytearray([1, 0, 0, 2])
        record = dict(atlas_owners=owners, margin_px=0, images=[dict(size=[4, 1])], atlas_result={})
        report = dict(complete=True, status="PASS", contaminated_pixels=0, checked_pixels=0,
                      profile=dict(margin_px=0))
        with patch.object(atlas.delivery, "checked_atlas_path", return_value=path) as checked, \
                patch.object(margin, "inspect_stage", return_value=report):
            atlas.inspect_stage(record)
        self.assertEqual(record["atlas_result"], dict(profile=dict(margin_px=0)))
        self.assertEqual(checked.call_count, 2)
        self.assertNotIn("atlas_owners", record)
