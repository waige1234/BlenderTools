"""图集清单、后台限定及像素归属。普通 Python，不导入宿主。"""

from array import array
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _atlas_bake
from BlenderTools._core import QueryError


class AtlasBakeTests(unittest.TestCase):
    def test_invalid_lists(self):
        for ids in ([], [1], [0, 1], [True, 2], [1, 1], 1, "1", list(range(1, 18))):
            error = bt.plan_bake_execution(object_uids=ids, output_dir="out")
            self.assertEqual(error["error"]["code"], "INVALID_ARGUMENT", ids)
        for options in (dict(object_uid=1), dict(bake_type="NORMAL", source_uids=[2]),
                        dict(geometry_source="EVALUATED"), dict(bake_type="AO", source_uids=[])):
            error = bt.plan_bake_execution(object_uids=[1, 2], output_dir="out", **options)
            self.assertEqual(error["error"]["code"], "INVALID_ARGUMENT")

    def test_offline(self):
        with patch.dict("sys.modules", bpy=None):
            for options in ({}, dict(bake_type="NORMAL", source_uids=[3], geometry_source="EVALUATED"),
                            dict(bake_type="AO", source_uids=[3, 4])):
                reply = bt.plan_bake_execution(object_uids=(1, 2), output_dir="out", **options)
                self.assertEqual(reply["error"]["code"], "NO_HOST")

    def test_actual_pixel_owner(self):
        owners = bytearray(3)
        out = array("f", [0, 0, 0, 1]*3)
        black = array("f", [0, 0, 0, 1]+[0, 0, 0, 0]*2)
        red = array("f", [0, 0, 0, 0]*2+[1, 0, 0, 1])
        self.assertEqual(_atlas_bake._merge(black, out, owners, 0), 1)
        self.assertEqual(_atlas_bake._merge(red, out, owners, 1), 1)
        self.assertEqual(list(owners), [1, 0, 2])
        self.assertEqual(list(out), [0, 0, 0, 1]*2+[1, 0, 0, 1])
        with self.assertRaises(QueryError) as exc:
            _atlas_bake._merge(black, out, owners, 2)
        self.assertEqual(exc.exception.code, "ATLAS_PIXEL_CONFLICT")
        self.assertEqual(exc.exception.details["pixel"], 0)

    def test_empty_or_ambiguous(self):
        for alpha, code in ((0., "ATLAS_EMPTY_MEMBER"), (.5, "ATLAS_AMBIGUOUS_PIXEL"),
                            (float("nan"), "ATLAS_AMBIGUOUS_PIXEL")):
            with self.assertRaises(QueryError) as exc:
                _atlas_bake._merge(array("f", [1., 0., 0., alpha]), array("f", [0]*4), bytearray(1), 0)
            self.assertEqual(exc.exception.code, code)
