"""相对关系、分页和局部坐标差。合成 Key 不依赖 bpy。"""

import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._core import QueryError, time_budget
from BlenderTools._shape_keys import relations
from test_bindings import Groups
from test_queries import LayerObjects, block, geometry, instance


def shape(name, parent=None, coords=()):
    return Record(name=name, relative_key=parent, value=0.25, slider_min=-1, slider_max=2,
                  lock_shape=False, mute=False, vertex_group="", interpolation="KEY_LINEAR",
                  frame=10, data=[Record(co=point) for point in coords])


class RelationTests(unittest.TestCase):
    def test_reverse_order_and_long_chain(self):
        nodes = [shape("Root")]
        nodes[0].relative_key = nodes[0]
        for i in range(1300):
            nodes.append(shape(str(i), nodes[-1]))
        keys = Record(reference_key=nodes[0], key_blocks=nodes[::-1], use_relative=True)
        info = relations(keys)
        self.assertEqual(info["Root"], dict(depth=0, relative_key=None, dependents=["0"], status="OK"))
        self.assertEqual(info["1299"], dict(depth=1300, relative_key="1298", dependents=[], status="OK"))
        with patch("BlenderTools._core.monotonic", side_effect=[0, 2]), \
                time_budget(1), self.assertRaises(QueryError) as ctx:
            relations(keys)
        self.assertEqual(ctx.exception.code, "TIMEOUT")

    def test_cycles_orphans_and_descendants(self):
        root = shape("Root")
        a, b, c = shape("A"), shape("B"), shape("C")
        a.relative_key, b.relative_key, c.relative_key = b, a, c
        orphan = shape("Orphan", shape("Foreign"))
        nodes = [shape("D", b), c, b, root, a, orphan, shape("Descendant", orphan), shape("OK", root)]
        info = relations(Record(reference_key=root, key_blocks=nodes, use_relative=True))
        self.assertEqual([info[k]["status"] for k in ("A", "B", "C")], ["CYCLE"] * 3)
        self.assertEqual(info["D"]["status"], "INVALID_ANCESTOR")
        self.assertEqual(info["Orphan"]["status"], "MISSING_PARENT")
        self.assertEqual(info["Descendant"]["status"], "INVALID_ANCESTOR")
        self.assertEqual(info["OK"]["depth"], 1)

    def test_no_reference_and_duplicate_names(self):
        keys = Record(reference_key=None, key_blocks=[shape("A")], use_relative=True)
        self.assertEqual(relations(keys)["A"]["status"], "INVALID_REFERENCE")
        keys.key_blocks.append(shape("A"))
        with self.assertRaises(QueryError) as ctx:
            relations(keys)
        self.assertEqual(ctx.exception.code, "INVALID_HIERARCHY")


class ShapeQueryTests(unittest.TestCase):
    def setUp(self):
        mesh = geometry(21, users=2)
        basis = self.basis = shape("Rest", coords=[(0, 0, 0)] * 3)
        basis.relative_key = basis
        parent = self.parent = shape("Wide", basis, [(1, 0, 0)] * 3)
        detail = self.detail = shape('Lift "R"', parent, [(1, 0, 0), (2, 0, 0), (1, -3, 4)])
        detail.lock_shape, detail.mute, detail.vertex_group = True, True, "Mask"
        parent.vertex_group = "Missing"
        self.keys = mesh.shape_keys = block("Key", 31, reference_key=basis, use_relative=True,
                                          eval_time=5, key_blocks=Groups([basis, parent, detail]))
        self.obj = instance("Face", 1, mesh)
        self.peer = instance("Peer", 2, mesh)
        self.obj.use_dynamic_topology_sculpting = self.peer.use_dynamic_topology_sculpting = False
        self.obj.vertex_groups = Groups([Record(name="Mask", lock_weight=True)])
        self.obj.active_shape_key, self.obj.show_only_shape_key = detail, False
        objects = LayerObjects([self.obj])
        objects.active = self.obj
        scene = block("Scene", 11, objects=objects, frame_current=1, frame_subframe=0,
                      unit_settings=Record(system="METRIC", scale_length=1))
        self.context = Record(scene=scene, view_layer=Record(objects=objects), mode="OBJECT",
                              evaluated_depsgraph_get=Mock(return_value="Graph"))
        host = Record(context=self.context, data=Record(objects=[self.obj, self.peer]))
        modules = patch.dict(sys.modules, {"bpy": host})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **args):
        result = bt.call("shape_keys", **args)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def error(self, code, **args):
        result = bt.call("shape_keys", **args)
        self.assertEqual(result["error"]["code"], code, result)

    def test_default_identity_flags_and_mask_without_deltas(self):
        self.detail.data = None
        query = self.read(name="Face", uid=1)
        self.assertEqual((query["uid"], query["data_uid"], query["key_uid"]), (1, 21, 31))
        self.assertEqual((query["owner_uids"], query["shared"]), ([1, 2], True))
        self.assertEqual((query["basis"], query["active_key"]), ("Rest", self.detail.name))
        basis, parent, item = query["items"]
        self.assertTrue(basis["is_basis"])
        self.assertIsNone(basis["mask_exists"])
        self.assertFalse(parent["mask_exists"])
        self.assertEqual(item["depth"], 2)
        self.assertTrue(item["mask_exists"] and item["lock_shape"] and item["mute"])
        self.assertEqual((item["slider_min"], item["slider_max"], item["value"]), (-1, 2, 0.25))
        self.context.evaluated_depsgraph_get.assert_not_called()

    def test_nested_evidence_limited_after_full_statistics(self):
        fields = ["index", "chain", "samples", "max_delta", "delta_reference"]
        query = self.read(key=self.detail.name, fields=fields, limit=1)
        self.assertEqual((query["total"], query["key_total"], query["owner_total"]), (1, 3, 2))
        self.assertEqual(query["owner_uids"], [1])
        self.assertTrue(query["owners_truncated"])
        self.assertEqual(query["items"], [
            dict(index=2, chain=["Wide"], chain_total=2, chain_truncated=True, changed_count=2,
                 delta_reference="Wide", max_delta=5, samples_truncated=True,
                 samples=[dict(vertex=1, delta=[1, 0, 0], distance=1)])])
        self.assertEqual(self.read(key="Rest", fields=["samples_truncated"])["items"],
                         [{"samples_truncated": False}])
        self.assertEqual(self.read(key="Wide", fields=["samples_truncated"])["items"],
                         [{"samples_truncated": False}])

    def test_direct_dependents_and_full_indices(self):
        self.keys.key_blocks.append(shape("Other", self.parent))
        page = self.read(offset=1, limit=1, fields=["index", "dependents"])
        self.assertEqual((page["total"], page["next_offset"]), (4, 2))
        self.assertEqual(page["items"], [dict(index=1, dependents=[self.detail.name],
                                              dependent_total=2, dependents_truncated=True)])
        self.assertFalse(self.read(offset=4, fields=["evaluated_value"])["items"])
        self.context.evaluated_depsgraph_get.assert_not_called()

    def test_empty_keys_do_not_implicitly_create(self):
        self.obj.data.shape_keys = self.obj.active_shape_key = None
        result = self.read(fields=["evaluated_value"])
        self.assertEqual((result["key_uid"], result["basis"], result["use_relative"]), (None,) * 3)
        self.assertEqual((result["total"], result["items"]), (0, []))
        self.error("SHAPE_KEY_NOT_FOUND", key="Rest")
        self.context.evaluated_depsgraph_get.assert_not_called()
        self.assertIsNone(self.obj.data.shape_keys)

    def test_absolute_ignores_relative_pointers_compares_with_reference(self):
        self.keys.use_relative = False
        self.detail.relative_key = self.detail
        row, = self.read(key=self.detail.name, fields=["relative_key", "chain", "depth", "status",
                                                       "delta_reference", "changed_count"])["items"]
        self.assertEqual(row, dict(relative_key=None, chain=None, chain_total=None, chain_truncated=None,
                                   depth=None, status="OK", delta_reference="Rest", changed_count=3))

    def test_bad_relative_key_returns_no_fake_deltas(self):
        self.parent.relative_key = None
        result = self.read(key=self.detail.name, fields=["status", "changed_count", "max_delta"])
        self.assertEqual(result["invalid_total"], 2)
        self.assertEqual(result["items"], [dict(status="INVALID_ANCESTOR", changed_count=None, max_delta=None)])
        self.parent.relative_key = self.basis
        self.detail.data[2].co = (float("nan"), 0, 0)
        self.error("INVALID_GEOMETRY", key=self.detail.name, fields=["samples"], limit=1)
        self.detail.data.pop()
        self.error("INVALID_GEOMETRY", fields=["max_delta"])

    def test_evaluated_slider_identity_and_scope(self):
        row = dict(key=self.detail.name, fields=["value", "evaluated_value"])
        final = Record(is_evaluated=True, original=self.keys,
                       key_blocks=Groups([Record(name=self.detail.name, value=0.75)]))
        self.keys.evaluated_get = Mock(return_value=final)
        self.assertEqual(self.read(**row)["items"], [dict(value=0.25, evaluated_value=0.75)])
        self.keys.evaluated_get.assert_called_once_with("Graph")
        final.key_blocks.clear()
        self.error("EVALUATION_MISMATCH", **row)
        final.is_evaluated = False
        self.error("EVALUATION_UNAVAILABLE", **row)
        self.context.view_layer.objects = []
        self.error("NOT_IN_VIEW_LAYER", uid=1, **row)

    def test_bad_arguments_mode_and_identity(self):
        for args in (dict(key=" "), dict(key=0), dict(offset=-1), dict(uid=True),
                     dict(fields=["not_a_field"]), dict(limit=101)):
            self.error("INVALID_ARGUMENT", **args)
        self.error("IDENTITY_MISMATCH", name="Peer", uid=1)
        self.error("SHAPE_KEY_NOT_FOUND", key="rest")
        self.peer.use_dynamic_topology_sculpting = True
        self.error("DYNTOPO")
        self.context.mode = "EDIT_MESH"
        self.error("WRONG_MODE")
