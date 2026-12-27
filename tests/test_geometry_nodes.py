"""几何节点只读边界与数值核查。无需 Blender。"""

from types import SimpleNamespace as Row
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _geometry_nodes as nodes, _geometry_result as result
from BlenderTools._geometry_attributes import _describe
from BlenderTools._core import QueryError


class GeometryNodesTests(unittest.TestCase):
    def test_offline(self):
        for tool in ("geometry_inputs", "geometry_nodes", "geometry_attributes", "geometry_instances",
                     "geometry_result"):
            doc = bt.help(tool)
            self.assertTrue(doc["read_only"] and doc["batch"] and not doc["writes_files"])
            args = dict(uid=1, modifier_uid=2) if tool == "geometry_inputs" else dict(uid=1)
            self.assertEqual(bt.call(tool, **args)["error"]["code"], "NO_HOST")

    def test_batch_preflight(self):
        for args in (dict(source="ORIGINAL", component="INSTANCES"), dict(source="ORIGINAL", reference_path=[0]),
                     dict(source="EDIT"), dict(component="mesh"), dict(include_internal=1), dict(domain="VERTEX"),
                     dict(sample_offset=-1), dict(sample_limit=17), dict(limit=101), dict(attribute=" ")):
            reply = bt.batch([dict(tool="geometry_nodes", args=dict(uid=5)),
                              dict(tool="geometry_attributes", args=dict(uid=5, **args))])
            self.assertEqual((reply["phase"], reply["completed"], reply["failed_index"]), ("preflight", 0, 1))

    def test_identifiers(self):
        for reply in (bt.geometry_nodes(uid=True), bt.geometry_inputs(uid=3, modifier_uid=0),
                      bt.geometry_inputs(uid=3, modifier_uid=2, identifier=""),
                      bt.geometry_nodes(uid=3, offset=True), bt.geometry_instances(uid=2, limit=0)):
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_path_and_depth(self):
        for path in ([False], [0]*17, [-1], [1.0], "1", None):
            self.assertEqual(bt.geometry_instances(uid=1, reference_path=path)["error"]["code"], "INVALID_ARGUMENT")
        for depth in (17, True, -1):
            self.assertEqual(bt.geometry_result(uid=1, max_depth=depth)["error"]["code"], "INVALID_ARGUMENT")
        self.assertEqual(result.validate_path([0]*16), (0,)*16)

    def test_interface(self):
        socket = Row(item_type="SOCKET", in_out="INPUT")
        group = Row(interface=Row(items_tree=[Row(item_type="PANEL"), Row(item_type="SOCKET", in_out="OUTPUT"),
                                             socket, socket]))
        self.assertEqual(nodes._inputs(group), [socket, socket])

    def test_configured_attribute(self):
        socket = Row(identifier="A", name="Size", socket_type="NodeSocketFloat", hide_in_modifier=False,
                     attribute_domain="POINT", default_value=2)
        obj = Row(data=Row(is_editmode=True), vertex_groups={"mask": 0})
        row = nodes._input(obj, dict(A=1, A_use_attribute=1, A_attribute_name="mask"), 1, socket)
        self.assertEqual((row["source"], row["stored"], row["default"]), ("ATTRIBUTE", 1, 2))
        self.assertTrue(row["vertex_group"])
        self.assertIsNone(row["original_attribute"])
        self.assertEqual(nodes._input(obj, {}, 1, socket)["source"], "UNBOUND")

    def test_value_conversion(self):
        ref = Row(session_uid=4, library=None, name="X")
        self.assertEqual(nodes._value(ref), dict(uid=4, name="X", library_uid=None))
        self.assertEqual(nodes._value(((1, 2), (3, 4))), [[1, 2], [3, 4]])
        self.assertEqual(nodes._value(b"test"), "test")
        self.assertIsNone(nodes._value([0]*17))
        self.assertIsNone(nodes._value({}))

    def test_stats_not_page(self):
        attr = Row(data=[Row(value=v) for v in (1, 3, 8)], data_type="INT", domain="POINT", name="n",
                   is_internal=False)
        row = _describe(attr, "INSTANCE", 1, 1)
        self.assertEqual((row["samples"], row["next_sample_offset"], row["domain"]), ([3], 2, "INSTANCE"))
        self.assertEqual(row["stats"], dict(min=1, max=8, mean=4))
        self.assertEqual(_describe(attr, "POINT", 0, 0)["samples"], [])

    def test_adapter_position_not_sampled(self):
        attr = Row(data=[object()], data_type="FLOAT_VECTOR", domain="POINT", name="position", is_internal=False)
        self.assertIsNone(_describe(attr, "INSTANCE", 0, 1)["samples"])
        attr.data_type = "UNKNOWN"
        self.assertIsNone(_describe(attr, "POINT", 0, 1)["samples"])

    def test_nonfinite(self):
        attr = Row(data=[Row(value=float("nan"))], data_type="FLOAT", domain="POINT", name="a", is_internal=False)
        with self.assertRaises(QueryError):
            _describe(attr, "POINT", 0, 0)
        with self.assertRaises(QueryError):
            result._include(None, [0, 0, float("inf")])

    def test_corrupt_reference(self):
        for index in (-1, 1):
            with self.assertRaises(QueryError):
                result._index([object()], [Row(value=index)], 0)
        cloud = Row(points=[0], attributes={})
        geo = Row(instances_pointcloud=lambda: cloud, instance_references=lambda: [])
        with self.assertRaises(QueryError):
            result._instances(geo)

    def test_reference_path(self):
        bpy = Row(types=Row(GeometrySet=Row, Object=str, Collection=tuple))
        child = Row()
        root = Row(instance_references=lambda: [child, "external", None, ()])
        self.assertIs(result.follow(bpy, root, [0]), child)
        for i in range(1, 5):
            with self.assertRaises(QueryError) as caught:
                result.follow(bpy, root, [i])
            self.assertEqual(caught.exception.code, "NOT_FOUND" if i == 4 else "UNSUPPORTED_REFERENCE")

    def test_instance_count_independent_of_mesh_loops(self):
        root = Row(mesh=Row(vertices=[], edges=[], polygons=[], loops=range(9)),
                   curves=None, volume=None, pointcloud=None, grease_pencil=None)
        direct = dict(bounds=None, world_bounds=None)
        columns = ([None], 2, [Row(value=0)]*2, [])
        self.assertEqual(result._expanded(None, root, None, 0, direct, columns)["warnings"], dict(DEPTH_LIMIT=2))
        expanded = result._expanded(None, root, None, 2, direct, columns)
        self.assertEqual((expanded["loops"], expanded["visited_instances"]), (9, 2))
        self.assertEqual(expanded["warnings"], dict(EMPTY_REFERENCE=2))
        self.assertFalse(expanded["complete"])

    def test_limits(self):
        root = Row(mesh=Row(vertices=[0], edges=[], polygons=[], loops=[]),
                   curves=None, volume=None, pointcloud=None, grease_pencil=None)
        for limit in ("MAX_VERTICES", "MAX_INSTANCES"):
            with patch.object(result, limit, 0), self.assertRaises(QueryError) as caught:
                result._expanded(None, root, None, 1, dict(bounds=None, world_bounds=None), ([], 1, [], []))
            self.assertEqual(caught.exception.code, "GEOMETRY_LIMIT")

    def test_receipt_rejects_ambiguous_attribute(self):
        from tools.run_geometry_nodes_test import attr
        with self.assertRaises(ValueError):
            attr(dict(items=[dict(name="A"), dict(name="A")]), "A")
