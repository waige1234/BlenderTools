"""宿主边界的合成测试。真实的编辑态与求值结果另在专用进程测试。"""

import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._core import QueryError, check_time, time_budget
from BlenderTools._geometry import MeshView, mesh_view


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.obj = Record(is_evaluated=False, mode="OBJECT",
                          data=Record(is_editmode=False, is_evaluated=False))
        self.owner = Record(is_evaluated=True, original=self.obj, to_mesh=Mock(), to_mesh_clear=Mock())
        self.layer = Record(objects=[self.obj])
        self.graph = object()
        self.obj.evaluated_get = Mock(return_value=self.owner)
        self.bpy = Record(context=Record(mode="OBJECT", evaluated_depsgraph_get=lambda: self.graph))

    def view(self, source="EVALUATED"):
        return mesh_view(self.bpy, self.layer, self.obj, source)

    def test_temporary_mesh_owned_by_evaluated_object(self):
        with self.view() as view:
            self.assertIs(view.data, self.owner.to_mesh.return_value)
            self.assertIs(view.owner, self.owner)
            self.owner.to_mesh_clear.assert_not_called()
        self.obj.evaluated_get.assert_called_once_with(self.graph)
        self.owner.to_mesh.assert_called_once_with(preserve_all_data_layers=True, depsgraph=self.graph)
        self.owner.to_mesh_clear.assert_called_once_with()

    def test_release_on_timeout_and_failed_read(self):
        with self.assertRaisesRegex(RuntimeError, "read failed"):
            with self.view():
                raise RuntimeError("read failed")
        self.owner.to_mesh_clear.assert_called_once_with()
        with patch("BlenderTools._core.monotonic", return_value=0) as clock:
            with self.assertRaises(QueryError) as failure, time_budget(1), self.view():
                clock.return_value = 1
                check_time()
        self.assertEqual(failure.exception.code, "TIMEOUT")
        self.assertEqual(self.owner.to_mesh_clear.call_count, 2)

    def test_reject_wrong_graph_or_excluded_target(self):
        self.layer.objects.clear()
        with self.assertRaises(QueryError) as failure, self.view():
            self.fail("unexpected view")
        self.assertEqual(failure.exception.code, "NOT_IN_VIEW_LAYER")
        self.obj.evaluated_get.assert_not_called()
        self.layer.objects.append(self.obj)
        self.owner.original = None
        with self.assertRaises(QueryError) as failure, self.view():
            self.fail("unexpected view")
        self.assertEqual(failure.exception.code, "EVALUATION_UNAVAILABLE")
        self.owner.to_mesh.assert_not_called()
        self.owner.to_mesh_clear.assert_not_called()

    def test_borrow_live_edit_data_even_on_error(self):
        self.bpy.context.mode = "EDIT_MESH"
        self.obj.mode = "EDIT"
        self.obj.data.is_editmode = True
        bm = Mock(is_wrapped=True, is_valid=True)
        module = Record(from_edit_mesh=Mock(return_value=bm))
        with patch.dict(sys.modules, {"bmesh": module}):
            with self.assertRaisesRegex(RuntimeError, "stop"), self.view("EDIT") as view:
                self.assertIs(view.data, bm)
                raise RuntimeError("stop")
        module.from_edit_mesh.assert_called_once_with(self.obj.data)
        bm.free.assert_not_called()
        self.owner.to_mesh.assert_not_called()

    def test_bounds_are_computed_from_actual_vertices(self):
        class Transform:
            def __matmul__(self, point):
                x, y, z = point
                return x + y, x - y, z
        owner = Record(matrix_world=Transform(), material_slots=())
        data = Record(vertices=[], edges=[], polygons=[], uv_layers=[])
        view = MeshView(owner, data, "ORIGINAL")
        self.assertIsNone(view.counts(["bounds"])["bounds"])
        data.vertices = [Record(co=co) for co in [(0, 1, 0), (1, 0, 0), (0, 0, 0)]]
        box = view.counts(["world_bounds"])["world_bounds"]
        self.assertEqual(box, {"min": [0, -1, 0], "max": [1, 1, 0]})
        data.vertices[0].co = (float("nan"), 0, 0)
        with self.assertRaises(QueryError):
            view.counts(["bounds"])

    def test_bad_inputs_rejected_before_host_access(self):
        for query in (bt.mesh, bt.uv, bt.topology):
            for value in (None, "AUTO", "original", 1, []):
                self.assertEqual(query(source=value)["error"]["code"], "INVALID_ARGUMENT")
        for value in (-1, float("inf"), float("nan"), True, "0.01", 10**400):
            for query in (bt.uv, bt.topology):
                self.assertEqual(query(epsilon=value)["error"]["code"], "INVALID_ARGUMENT")
        for value in (0, False, "", " "):
            self.assertEqual(bt.uv(layer=value)["error"]["code"], "INVALID_ARGUMENT")
        with patch.object(bt, "_read") as read:
            r = bt.batch([{"tool": "mesh"}, {"tool": "uv", "args": {"epsilon": -1}}])
            self.assertEqual((r["failed_index"], r["completed"], r["phase"]), (1, 0, "preflight"))
            read.assert_not_called()

    def test_legacy_fields_are_lightweight(self):
        doc = bt.help("mesh")
        for field in ("bounds", "world_bounds", "triangles"):
            self.assertIn(field, doc["fields"])
            self.assertNotIn(field, doc["default_fields"])
        for name in ("mesh", "topology", "uv"):
            self.assertEqual(bt.help(name)["sources"], ["ORIGINAL", "EDIT", "EVALUATED"])


if __name__ == "__main__":
    unittest.main()
