"""Offline checks for explicit export scope, budgets and evaluated-only defects."""

from contextlib import contextmanager
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _delivery_check as delivery
from BlenderTools._core import QueryError


def block(uid, **kwargs):
    return NS(session_uid=uid, name=str(uid), library=None, **kwargs)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        data = block(4)
        self.objects = [
            block(i, type="MESH", data=data, visible_get=lambda view_layer, i=i: i != 3,
                  select_get=lambda view_layer, i=i: i == 2)
            for i in (1, 2, 3)
        ]
        self.scene = block(5, objects=self.objects, frame_current=10, frame_subframe=.25)
        self.layer = NS(name="Layer", objects=self.objects[:])
        self.host = NS(context=NS(mode="OBJECT", scene=self.scene, view_layer=self.layer))
        self.acquired, self.released = [], []
        self.bind("_host", lambda: (self.host, self.scene, self.layer))
        self.bind("mesh_view", self.view)
        self.bind("_extra", lambda view: [])

    def bind(self, name, fn):
        mock = patch.object(delivery, name, fn)
        mock.start()
        self.addCleanup(mock.stop)

    @contextmanager
    def view(self, bpy, layer, obj, source):
        key = (obj.session_uid, source)
        self.acquired.append(key)
        n = 8 if key == (1, "EVALUATED") else 2
        try:
            yield NS(counts=lambda fields: dict(vertices=4, edges=4, polygons=1, triangles=n),
                     snapshot=lambda topology: key)
        finally:
            self.released.append(key)

    def query(self, **kwargs):
        result = bt.delivery_check(**kwargs)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_strict_before_host(self):
        for params in (dict(object_uids=True), dict(object_uids=[1, 1]), dict(object_uids=[0]),
                       dict(object_uids=[True]), dict(object_uids=[1], selected_only=True),
                       dict(expected_triangles=-1), dict(max_triangles=True), dict(max_triangles=2**53),
                       dict(sample_limit=21), dict(topology=1), dict(selected_only=1), dict(limit=0)):
            with self.subTest(params=params):
                self.assertEqual(bt.delivery_check(**params)["error"]["code"], "INVALID_ARGUMENT")
        self.assertFalse(self.acquired)

    def test_missing_and_wrong_type_never_fall_back(self):
        self.scene.objects += [block(8, type="MESH", data=block(9)), block(10, type="LIGHT")]
        for uid, error in ((8, "NOT_IN_VIEW_LAYER"), (10, "NOT_MESH"), (11, "NOT_FOUND")):
            self.assertEqual(bt.delivery_check(object_uids=[1, uid])["error"]["code"], error)
        self.host.context.mode = "EDIT_MESH"
        self.assertEqual(bt.delivery_check()["error"]["code"], "WRONG_MODE")
        self.assertFalse(self.acquired)

    def test_empty_is_not_pass(self):
        row = self.query(object_uids=[], max_triangles=0, expected_triangles=0)
        self.assertEqual(row["status"], "EMPTY")
        for k in ("passed", "over_budget", "expected_delta"):
            self.assertIsNone(row[k])
        self.assertFalse(self.acquired)

    def test_shared_data_is_counted_per_object(self):
        row = self.query(topology=False, limit=1, expected_triangles=12, max_triangles=10)
        self.assertEqual(row["total"], 2)
        self.assertEqual(row["unique_meshes"], 1)
        self.assertEqual(self.acquired, [(1, "ORIGINAL"), (1, "EVALUATED"), (2, "EVALUATED")])
        self.assertEqual(self.released, self.acquired)
        self.assertEqual(row["totals"]["original"]["triangles"], 4)
        self.assertEqual(row["totals"]["evaluated"]["triangles"], 10)
        self.assertFalse(row["over_budget"])
        self.assertEqual(row["expected_delta"], -2)
        self.assertFalse(row["passed"])
        page = self.query(topology=False, offset=1, expected_triangles=12, max_triangles=10)
        self.assertEqual(page["report_digest"], row["report_digest"])
        self.assertEqual(page["items"][0]["object"]["uid"], 2)
        self.assertTrue(self.query(topology=False, selected_only=True, expected_triangles=2)["passed"])
        self.assertTrue(self.query(topology=False, max_triangles=9)["over_budget"])

    def test_evaluated_only_flags_even_when_not_on_page(self):
        def inspect(key, epsilon, limit):
            found = key == (1, "EVALUATED")
            return dict(short_edges=dict(count=int(found)), degenerate_faces=dict(count=0))
        self.bind("inspect_topology", inspect)
        r = self.query(object_uids=[3, 1], limit=1)
        self.assertFalse(r["items"][0]["visible"])
        self.assertEqual(r["flagged_objects"], 1)
        self.assertEqual(r["status"], "FAIL")
        self.assertEqual(r["totals"]["evaluated"]["short_edges"], 1)
        last = self.query(object_uids=[3, 1], offset=1)
        self.assertEqual(last["items"][0]["evaluated_only"], ["short_edges"])

    def test_instances_not_treated_as_zero(self):
        self.bind("_extra", lambda view: ["instances"])
        row = self.query(topology=False, expected_triangles=10, max_triangles=10)
        self.assertEqual(row["status"], "INCOMPLETE")
        for k in ("passed", "over_budget", "expected_delta"):
            self.assertIsNone(row[k])

    def test_release_on_evaluation_failure(self):
        def fail(view):
            raise QueryError("EVALUATION_UNAVAILABLE", "fixture")
        self.bind("_extra", fail)
        self.assertEqual(bt.delivery_check(topology=False)["error"]["code"], "EVALUATION_UNAVAILABLE")
        self.assertEqual(self.acquired, self.released)

    def test_context_change_rejected(self):
        def advance(view):
            self.scene.frame_current += 1
            return []
        self.bind("_extra", advance)
        self.assertEqual(bt.delivery_check(topology=False)["error"]["code"], "CONTEXT_CHANGED")
        self.assertEqual(self.acquired, self.released)
