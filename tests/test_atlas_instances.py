"""视口实例身份、寿命、排序与预算。"""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools import _atlas_instances as api
from BlenderTools._core import QueryError, time_budget


def _host(uid):
    return NS(session_uid=uid, type="EMPTY", instance_type="COLLECTION", instance_collection=True)


def _item(host, number, source_uid=19):
    source = NS(session_uid=source_uid, type="MESH", is_missing=False, is_evaluated=False)
    data = NS(as_pointer=lambda: 42)
    evaluated = NS(original=source, type="MESH", is_evaluated=True, data=data)
    source.evaluated_get = lambda graph: evaluated
    return NS(parent=NS(original=host), is_instance=True, show_self=True, particle_system=None,
              object=evaluated, instance_object=evaluated, matrix_world=[(number, 0, 0, 1)],
              persistent_id=[number, 2147483647])


class TestInstances(unittest.TestCase):
    def setUp(self):
        self.a = _host(11)
        self.b = NS(session_uid=12, type="MESH", instance_type="NONE",
                    modifiers=[NS(type="NODES", show_viewport=True, node_group=True)])
        self.current = NS(objects=[self.a, self.b])
        self.graph = NS(mode="VIEWPORT", object_instances=[])

    def collect(self, *ids):
        return api.collect_instances(self.graph, self.current, ids)

    def test_validate_before_host(self):
        args = [11, 12]
        ids = api.validate_instancers(args)
        args.clear()
        self.assertEqual(ids, (11, 12))
        for bad in (None, True, "1", [1, 1], [0], [True], [1.0], list(range(1, 34))):
            with self.subTest(bad=bad), self.assertRaises(QueryError) as cm:
                api.validate_instancers(bad)
            self.assertEqual(cm.exception.code, "INVALID_ARGUMENT")
        self.assertEqual(api.collect_instances(None, None, ()), [])

    def test_order_and_lifetime(self):
        def rows():
            yield NS(is_instance=False)
            yield _item(_host(99), 8)
            hidden = _item(self.a, 2)
            hidden.show_self = False
            yield hidden
            for host, number, uid in [(self.a, 7, 19), (self.b, 0, 19),
                                      (self.a, 2, 19), (self.a, 8, 15)]:
                item = _item(host, number, uid)
                yield item
                item.persistent_id.clear()
                item.matrix_world.clear()
                item.object = item.instance_object = None

        self.graph.object_instances = rows()
        result = self.collect(12, 11)
        self.assertEqual([(info["parent_uid"], info["source_uid"], info["persistent_id"])
                          for owner, mat, info in result],
                         [(12, 19, [0, 2147483647]), (11, 15, [8, 2147483647]),
                          (11, 19, [2, 2147483647]), (11, 19, [7, 2147483647])])
        for owner, mat, info in result:
            self.assertEqual(owner.original.session_uid, info["source_uid"])
            self.assertEqual(mat[0][0], info["persistent_id"][0])

    def test_no_partial_result(self):
        self.graph.object_instances = [_item(self.a, 1)]
        with self.assertRaises(QueryError) as cm:
            self.collect(11, 12)
        self.assertEqual(cm.exception.code, "NO_INSTANCES")
        self.graph.object_instances.append(_item(self.a, 1))
        with self.assertRaises(QueryError) as cm:
            self.collect(11)
        self.assertEqual(cm.exception.code, "UNSUPPORTED")
        self.b.modifiers[0].show_viewport = False
        with self.assertRaises(QueryError) as cm:
            self.collect(12)
        self.assertEqual(cm.exception.code, "WRONG_TYPE")
        self.graph.mode = "RENDER"
        with self.assertRaises(QueryError):
            self.collect(11)

    def test_procedural_mesh_and_identity_change(self):
        item = _item(self.a, 0)
        self.graph.object_instances = [item]
        item.instance_object = NS(data=None)
        with self.assertRaises(QueryError) as cm:
            self.collect(11)
        self.assertEqual(cm.exception.code, "UNSUPPORTED")
        item.instance_object = item.object
        source = item.object.original
        source.evaluated_get = lambda graph: NS(type="MESH", is_evaluated=True, original=source,
                                                data=NS(as_pointer=lambda: 43))
        with self.assertRaises(QueryError) as cm:
            self.collect(11)
        self.assertEqual(cm.exception.code, "EVALUATION_UNAVAILABLE")
        item.matrix_world = [(float("nan"),)]
        with self.assertRaises(QueryError) as cm:
            self.collect(11)
        self.assertEqual(cm.exception.code, "INVALID_RESULT")

    def test_limits(self):
        self.graph.object_instances = [_item(self.a, 1), _item(self.a, 2)]
        for key in ("_MAX_ROWS", "_MAX_INSTANCES"):
            with patch.object(api, key, 1), self.assertRaises(QueryError) as cm:
                self.collect(11)
            self.assertEqual(cm.exception.code, "LIMIT_EXCEEDED")
        with time_budget(1e-20), self.assertRaises(QueryError) as cm:
            self.collect(11)
        self.assertEqual(cm.exception.code, "TIMEOUT")
