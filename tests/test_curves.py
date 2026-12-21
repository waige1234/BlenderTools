"""传统曲线的离线只读测试。区分原始样条与按需请求的求值几何。"""

from copy import deepcopy
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from test_queries import LayerObjects, block, instance


def bezier(co, left, right):
    return Record(co=co, handle_left=left, handle_right=right,
                  handle_left_type="FREE", handle_right_type="ALIGNED",
                  select_control_point=True, select_left_handle=True, select_right_handle=False,
                  tilt=-0.25, radius=0.5, hide=False)


def poly(co):
    return Record(co=co, select=False, tilt=0, radius=1, hide=False)


def spline(kind, points, cyclic=False):
    bez = kind == "BEZIER"
    return Record(type=kind, bezier_points=points if bez else [], points=[] if bez else points,
                  resolution_u=8, material_index=0, hide=False, use_cyclic_u=cyclic)


class CurveTests(unittest.TestCase):
    def setUp(self):
        self.lines = [
            spline("BEZIER", [bezier((0, 0, 0), (0, 0, 0), (0, 3, 4)),
                              bezier((3, 0, 0), (3, 0, 0), (3, 0, 0))]),
            spline("POLY", [poly((0, 0, 0, 1)), poly((3, 0, 0, 0.75)), poly((3, 4, 0, 1))], True),
        ]
        self.data = block("Path", 20, splines=self.lines, is_editmode=False, shape_keys=None,
                          dimensions="3D", users=3, resolution_u=12, bevel_depth=0.1, extrude=0)
        self.obj = instance("A", 10, self.data)
        self.peer = instance("B", 11, self.data)
        self.obj.type = self.peer.type = "CURVE"
        self.objects = LayerObjects([self.obj])
        self.objects.active = self.obj
        scene = Record(objects=self.objects, frame_current=3, frame_subframe=0.5, session_uid=15,
                       unit_settings=Record(system="METRIC", scale_length=1))
        self.context = Record(mode="OBJECT", scene=scene,
                              view_layer=Record(objects=self.objects, as_pointer=lambda: 192))
        self.measure = Mock(return_value={"vertices": 19})
        host = Record(context=self.context, data=Record(objects=[self.obj, self.peer]))
        modules = patch.dict(sys.modules, {"bpy": host, "BlenderTools._curve_data": Record(measure=self.measure)})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, fn, **kwargs):
        reply = fn(**kwargs)
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def test_original_paging_includes_all_counts_and_only_requested_splines(self):
        original = deepcopy(self.lines)
        first = self.read(bt.curve, limit=1)
        self.assertEqual((first["uid"], first["data_uid"], first["source"]), (10, 20, "ORIGINAL"))
        self.assertEqual((first["total"], first["points"], first["next_offset"]), (2, 5, 1))
        self.assertEqual((first["owner_total"], first["users"], first["shared"]), (2, 3, True))
        self.assertEqual(first["types"], {"BEZIER": 1, "POLY": 1})
        self.assertEqual(first["cyclic_splines"], 1)
        a, = first["items"]
        self.assertEqual((a["index"], a["control_length"], a["endpoint_gap"]), (0, 3, 3))
        self.assertEqual(a["handle_types"], {"FREE": 2, "ALIGNED": 2})
        self.assertEqual((a["zero_handles"], a["zero_used_handles"]), (3, 1))
        page = self.read(bt.curve, uid=10, name="A", fields=["items"], offset=1)
        self.assertIsNone(page["next_offset"])
        b, = page["items"]
        self.assertEqual((b["cyclic"], b["endpoint_gap"], b["control_length"]), (True, 5, 12))
        self.assertFalse(b["coincident_endpoints"])
        self.assertEqual(self.lines, original)
        self.measure.assert_not_called()

    def test_curve_fields_do_not_force_sample_or_evaluation(self):
        self.lines[0].bezier_points[0] = object()
        self.assertEqual(self.read(bt.curve, fields=["points", "uid"]), {"points": 5, "uid": 10})
        self.measure.assert_not_called()
        row = self.read(bt.curve, fields=["evaluated"])
        self.assertEqual(row, {"evaluated": {"vertices": 19}})
        self.measure.assert_called_once()

    def test_reject_mixed_evaluation_after_data_switch(self):
        def switch(*args):
            self.obj.data = block("Empty", 21, splines=[], is_editmode=False)
            return {"vertices": 0}
        self.measure.side_effect = switch
        reply = bt.curve(fields=["total", "data_uid", "items", "evaluated"])
        self.assertEqual(reply["error"]["code"], "CONTEXT_CHANGED")

    def test_bezier_handles_and_selection(self):
        page = self.read(bt.curve_points, limit=1)
        self.assertEqual((page["spline"], page["type"], page["next_offset"]), (0, "BEZIER", 1))
        p, = page["items"]
        self.assertEqual(p["handle_right"], [0, 3, 4])
        self.assertTrue(p["handle_left_selected"] and p["selected"] and p["handle_left_zero"])
        self.assertFalse(p["handle_left_used"] or p["handle_right_selected"] or p["handle_right_zero"])
        self.assertEqual((p["handle_right_length"], p["radius"], p["tilt"]), (5, 0.5, -0.25))
        self.assertIsNone(p["weight"])
        self.lines[0].use_cyclic_u = True
        self.assertEqual(self.read(bt.curve)["items"][0]["zero_used_handles"], 3)
        self.assertTrue(self.read(bt.curve_points)["items"][0]["handle_left_used"])

    def test_weight_separate_from_poly_xyz_and_no_handles(self):
        page = self.read(bt.curve_points, spline=1, offset=1, limit=1,
                         fields=["index", "co", "weight", "handle_left"])
        self.assertTrue(page["cyclic"] and page["truncated"])
        self.assertEqual(page["items"], [{"index": 1, "co": [3, 0, 0],
                                          "weight": 0.75, "handle_left": None}])
        self.assertEqual(self.read(bt.curve_points, offset=500)["items"], [])
        self.lines[1].use_cyclic_u = False
        self.lines[1].points[-1].co = (0, 0, 0, 2)
        line = self.read(bt.curve)["items"][1]
        self.assertTrue(line["coincident_endpoints"])
        self.assertFalse(line["cyclic"])
        self.assertEqual(line["control_length"], 6)

    def test_empty_single_point_and_bad_index(self):
        self.lines[:] = [spline("POLY", []), spline("NURBS", [poly((1, 2, 3, 2))])]
        a, b = self.read(bt.curve)["items"]
        self.assertEqual((a["control_length"], b["control_length"]), (0, 0))
        self.assertIsNone(b["endpoint_gap"])
        self.assertEqual(self.read(bt.curve_points)["items"], [])
        self.lines.clear()
        self.assertEqual(self.read(bt.curve)["total"], 0)
        self.assertEqual(bt.curve_points()["error"]["code"], "INDEX_OUT_OF_RANGE")
        self.assertFalse(self.lines)

    def test_query_modes_and_identity(self):
        for fn in (bt.curve, bt.curve_points):
            self.assertEqual(fn(uid=11)["error"]["code"], "NOT_FOUND")
            self.assertEqual(fn(uid=10, name="B")["error"]["code"], "IDENTITY_MISMATCH")
            for kind in ("CURVES", "FONT", "MESH", "SURFACE"):
                with patch.object(self.obj, "type", kind):
                    self.assertEqual(fn()["error"]["code"], "NOT_CURVE")
            for obj, name, value in ((self.obj, "mode", "EDIT"), (self.data, "is_editmode", True),
                                     (self.context, "mode", "EDIT_MESH")):
                with patch.object(obj, name, value):
                    self.assertEqual(fn()["error"]["code"], "WRONG_MODE")
            with patch.object(self.data, "is_evaluated", True):
                self.assertEqual(fn()["error"]["code"], "EVALUATED")

    def test_bad_inputs_preflight_before_any_read(self):
        for fn in (bt.curve, bt.curve_points):
            for args in (dict(name=""), dict(uid=True), dict(offset=-1), dict(limit=101),
                         dict(fields=["unknown"]), dict(source="EDIT")):
                self.assertEqual(fn(**args)["error"]["code"], "INVALID_ARGUMENT")
        for value in (True, -1, 1.5, None):
            result = bt.batch([{"tool": "curve", "args": {"fields": ["evaluated"]}},
                               {"tool": "curve_points", "args": {"spline": value}}])
            self.assertEqual((result["phase"], result["completed"]), ("preflight", 0))
            self.measure.assert_not_called()
