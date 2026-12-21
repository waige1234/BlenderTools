"""雕刻查询离线验证。模拟全文件中的共享所有者与基础网格属性。"""

from copy import deepcopy
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._core import QueryError
from BlenderTools._sculpt import SCULPT_FIELDS, read_attributes
from test_queries import LayerObjects, block, instance


def attribute(domain, kind, values):
    return Record(domain=domain, data_type=kind, data=[Record(value=x) for x in values])


def multires(name):
    return Record(type="MULTIRES", name=name, levels=2, sculpt_levels=1, render_levels=3,
                  total_levels=3, show_viewport=True, show_render=True, is_external=False,
                  use_sculpt_base_mesh=False)


class SculptTests(unittest.TestCase):
    def setUp(self):
        self.attrs = {
            ".sculpt_mask": attribute("POINT", "FLOAT", [0.0, 0.25, 1.0, 0.5, 1.0, 0.25]),
            ".sculpt_face_set": attribute("FACE", "INT", [5, -2, 0, 5]),
            ".hide_vert": attribute("POINT", "BOOLEAN", [True, False, True, False, False, False]),
            ".hide_edge": attribute("EDGE", "BOOLEAN", [False, False, False, True, False]),
            ".hide_poly": attribute("FACE", "BOOLEAN", [False, False, True, True]),
        }
        self.mesh = block("Base", 20, vertices=range(6), edges=range(5), polygons=range(4),
                          attributes=self.attrs, is_editmode=False, users=3)
        self.obj = instance("A", 10, self.mesh)
        self.peer = instance("OtherScene", 11, self.mesh)
        self.obj.use_dynamic_topology_sculpting = self.peer.use_dynamic_topology_sculpting = False
        objects = LayerObjects([self.obj])
        objects.active = self.obj
        scene = block("Scene", 30, objects=objects, frame_current=15, frame_subframe=0.5,
                      unit_settings=Record(system="METRIC", scale_length=1))
        self.context = Record(mode="OBJECT", scene=scene, view_layer=Record(objects=objects))
        self.host = Record(context=self.context, data=Record(objects=[self.peer, self.obj]))
        modules = patch.dict(sys.modules, {"bpy": self.host})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **args):
        result = bt.sculpt(**args)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_mask_and_raw_snapshot(self):
        original = deepcopy(self.attrs)
        row = self.read(uid=10, name="A")
        self.assertEqual(set(row), set(SCULPT_FIELDS))
        self.assertEqual((row["uid"], row["data_uid"], row["source"]), (10, 20, "ORIGINAL"))
        self.assertEqual((row["users"], row["owner_total"], row["shared"]), (3, 2, True))
        self.assertEqual((row["vertices"], row["edges"], row["polygons"]), (6, 5, 4))
        mask = row["mask"]
        self.assertEqual((mask["min"], mask["max"], mask["mean"]), (0, 1, 0.5))
        self.assertEqual(mask["full"], {"count": 2, "indices": [2, 4], "truncated": False})
        self.assertEqual(mask["nonzero"]["count"], 5)
        self.assertEqual(read_attributes(self.mesh),
                         {name: tuple(v.value for v in a.data) for name, a in original.items()})
        self.assertEqual(self.attrs, original)

    def test_face_set_paging_preserves_sign_and_independent_hide_domains(self):
        first = self.read(limit=1)
        groups = first["face_sets"]
        self.assertEqual((groups["total"], groups["next_offset"], groups["truncated"]),
                         (3, 1, True))
        self.assertEqual(groups["items"], [{"id": -2, "hidden": 0, "count": 1,
                                            "indices": [1], "truncated": False}])
        hidden = first["hidden"]
        self.assertEqual(hidden["vertices"],
                         dict(present=True, count=2, indices=[0], truncated=True))
        self.assertEqual(hidden["edges"], dict(present=True, count=1, indices=[3], truncated=False))
        self.assertEqual(hidden["faces"], dict(present=True, count=2, indices=[2], truncated=True))
        middle = self.read(offset=1, limit=1)
        self.assertEqual(middle["mask"]["full"], dict(count=2, indices=[2], truncated=True))
        self.assertEqual(middle["face_sets"]["items"][0]["id"], 0)
        last = self.read(offset=2, limit=1)["face_sets"]
        self.assertIsNone(last["next_offset"])
        self.assertEqual(last["items"], [{"id": 5, "hidden": 1, "count": 2,
                                          "indices": [0], "truncated": True}])
        self.assertEqual(self.read(offset=15)["face_sets"]["items"], [])

    def test_nonfinite_and_out_of_range_masks_are_never_clamped(self):
        self.attrs[".sculpt_mask"] = attribute(
            "POINT", "FLOAT", [float("nan"), float("inf"), -float("inf"), -1.0, 2.0, 0.5])
        mask = self.read(limit=2)["mask"]
        self.assertEqual(mask["nonfinite"], dict(count=3, indices=[0, 1], truncated=True))
        self.assertEqual(mask["out_of_range"]["indices"], [3, 4])
        self.assertEqual((mask["nonzero"]["count"], mask["full"]["count"]), (3, 0))
        self.assertEqual((mask["min"], mask["max"], mask["mean"]), (-1, 2, 0.5))
        self.attrs[".sculpt_mask"] = attribute("POINT", "FLOAT", [float("nan")] * 6)
        mask = self.read()["mask"]
        self.assertTrue(mask["present"])
        self.assertEqual((mask["min"], mask["max"], mask["mean"]), (None, None, None))

    def test_absent_attributes_and_present_empty_are_distinct(self):
        names = tuple(self.attrs)
        self.attrs.clear()
        row = self.read()
        self.assertFalse(row["mask"]["present"])
        self.assertEqual(row["mask"]["nonzero"]["count"], 0)
        self.assertEqual((row["face_sets"]["present"], row["face_sets"]["total"]), (False, 0))
        for domain in row["hidden"].values():
            self.assertEqual(domain, dict(present=False, count=0, indices=[], truncated=False))
        self.assertEqual(read_attributes(self.mesh), dict.fromkeys(names))
        self.assertEqual(self.attrs, {})
        self.mesh.vertices = self.mesh.polygons = ()
        self.attrs[".sculpt_mask"] = attribute("POINT", "FLOAT", [])
        self.attrs[".sculpt_face_set"] = attribute("FACE", "INT", [])
        row = self.read()
        self.assertTrue(row["mask"]["present"])
        self.assertIsNone(row["mask"]["mean"])
        self.assertTrue(row["face_sets"]["present"])
        self.assertEqual(row["face_sets"]["items"], [])

    def test_invalid_schema_blocks_query_and_edit_snapshot(self):
        for name, attr in self.attrs.items():
            for key, value in (("domain", "CORNER"), ("data_type", "STRING"), ("data", [])):
                with self.subTest(name=name, key=key), patch.object(attr, key, value):
                    self.assertEqual(bt.sculpt()["error"]["code"], "INVALID_ATTRIBUTE")
                    with self.assertRaises(QueryError) as caught:
                        read_attributes(self.mesh)
                    self.assertEqual(caught.exception.code, "INVALID_ATTRIBUTE")
                    self.assertEqual(caught.exception.details["attribute"], name)

    def test_field_filter_skips_unrelated_attributes(self):
        del self.attrs[".hide_poly"]
        self.attrs[".sculpt_mask"] = object()
        only = self.read(fields=["face_sets"])
        self.assertEqual(set(only), {"face_sets"})
        self.assertTrue(all(item["hidden"] == 0 for item in only["face_sets"]["items"]))
        del self.mesh.attributes
        self.assertEqual(self.read(fields=["mode", "polygons"]), {"mode": "OBJECT", "polygons": 4})

    def test_filtered_lists_include_totals_without_mesh_access(self):
        del self.mesh.attributes, self.mesh.vertices, self.mesh.edges, self.mesh.polygons
        self.obj.modifiers = [multires("Detail"), multires("More")]
        self.peer.modifiers = [multires("Peer")]
        self.assertEqual(self.read(fields=["owner_uids"], limit=1),
                         dict(owner_uids=[10], owner_total=2, owners_truncated=True))
        self.assertEqual(self.read(fields=["multires_owner_uids"], limit=1),
                         dict(multires_owner_uids=[10], multires_owner_count=2))
        self.assertEqual(self.read(fields=["dyntopo_owner_uids"], limit=1),
                         dict(dyntopo_owner_uids=[], dyntopo_owner_count=0))
        row = self.read(fields=["multires"], limit=1)
        self.assertEqual((row["multires_total"], row["multires_truncated"]), (2, True))
        self.assertEqual([m["name"] for m in row["multires"]], ["Detail"])

    def test_timeout_during_attribute_read_stops_scan(self):
        checks = [None, QueryError("TIMEOUT", "超时")]
        with patch("BlenderTools._core.check_time", side_effect=checks):
            with self.assertRaises(QueryError) as caught:
                read_attributes(self.mesh)
        self.assertEqual(caught.exception.code, "TIMEOUT")

    def test_static_sculpt_with_multires_reads_base_mesh_only(self):
        self.context.mode = self.obj.mode = "SCULPT"
        self.obj.modifiers = [multires("Detail")]
        row = self.read()
        self.assertTrue(row["available"])
        self.assertEqual((row["mode"], row["source"], row["vertices"]), ("SCULPT", "ORIGINAL", 6))
        self.assertEqual(row["multires"][0]["levels"], 2)
        self.assertIn("MULTIRES", row["blockers"])

    def test_dyntopo_target_or_shared_owner_prevents_all_mesh_data_access(self):
        del self.mesh.attributes, self.mesh.vertices, self.mesh.edges, self.mesh.polygons
        self.context.mode = "SCULPT"
        for current in (True, False):
            self.obj.mode = "SCULPT" if current else "OBJECT"
            self.peer.mode = "OBJECT" if current else "SCULPT"
            self.obj.use_dynamic_topology_sculpting = current
            self.peer.use_dynamic_topology_sculpting = not current
            row = self.read(limit=1)
            self.assertFalse(row["available"])
            self.assertEqual(row["dyntopo"], current)
            self.assertIn("DYNTOPO", row["blockers"])
            self.assertEqual(row["dyntopo_owner_uids"], [10 if current else 11])
            for field in ("vertices", "edges", "polygons", "mask", "hidden", "face_sets"):
                self.assertIsNone(row[field])

    def test_modes_identity_and_preflight(self):
        del self.host.data
        self.assertEqual(bt.sculpt(uid=10, name="B")["error"]["code"], "IDENTITY_MISMATCH")
        for obj, name, value in ((self.mesh, "is_editmode", True), (self.obj, "mode", "EDIT"),
                                 (self.context, "mode", "PAINT_WEIGHT")):
            with patch.object(obj, name, value):
                self.assertEqual(bt.sculpt()["error"]["code"], "WRONG_MODE")
        with patch.object(self.obj, "is_evaluated", True):
            self.assertEqual(bt.sculpt()["error"]["code"], "EVALUATED")
        for args in (dict(limit=True), dict(limit=101), dict(offset=-1), dict(uid=False),
                     dict(source="EVALUATED"), dict(fields=["mask", "mask"])):
            result = bt.batch([{"tool": "sculpt"}, {"tool": "sculpt", "args": args}])
            self.assertEqual((result["phase"], result["completed"]), ("preflight", 0))
