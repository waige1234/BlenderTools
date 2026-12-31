"""排布不需要编辑器。核对整岛、原精度、共享许可、间距与停止条件。"""

from copy import deepcopy
import json
import math
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _uv_pack_edit as editor
from BlenderTools._core import QueryError
from BlenderTools._mesh_data import MeshData
from BlenderTools._uv_pack_layout import layout
from test_uv_islands import pinned
from test_uv_overlap import rectangle, separate


def pack(geos, **kwargs):
    run = bt._prepare("plan_uv_pack", dict(object_uids=list(geos), layer="Atlas", **kwargs))
    data, updates = layout(geos, run.spec)
    json.dumps(data, allow_nan=False)
    return data, updates


def moved(geos, changes):
    result = {uid: deepcopy(geo) for uid, geo in geos.items()}
    for uid, updates in changes.items():
        for i, value in updates.items():
            result[uid].uv[i] = value
    return result


class PackTests(unittest.TestCase):
    def test_interrupted_write_requires_only_exact_planned_values(self):
        source = MeshData([], [], [], [], (), [], [], {
            "Atlas": ("CORNER", "FLOAT2", ((0., 0.), (1., 0.), (1., 1.))),
            "Other": ("CORNER", "FLOAT2", ((0., 1.), (1., 0.), (1., 1.))),
        }, {}, [])
        mapping = {0: (.125, .25), 1: (.625, .75)}
        for i in range(3):
            actual = deepcopy(source)
            domain, kind, points = actual.layers["Atlas"]
            actual.layers["Atlas"] = (domain, kind, tuple(mapping[j] if j < i else p for j, p in enumerate(points)))
            self.assertEqual(editor._interrupted_signature(source, actual, "Atlas", mapping), actual.signature())
        for name, point in (("Atlas", (.125, .251)), ("Other", (.125, .25))):
            actual = deepcopy(source)
            domain, kind, points = source.layers[name]
            actual.layers[name] = (domain, kind, (point, *points[1:]))
            with self.assertRaises(QueryError) as err:
                editor._interrupted_signature(source, actual, "Atlas", mapping)
            self.assertEqual(err.exception.code, "RESTORE_CONFLICT")

    def test_preview_retry_requires_intact_retained_state(self):
        for linked, count, observed, retryable in ((True, 1, "expected", True), (False, 1, "expected", False),
                                                    (True, 2, "expected", False), (True, 1, "changed", False)):
            record = dict(geometry="same", after="packed", evaluated_after="expected", copy_count=count,
                          copies={3: dict(linked=linked, identity=((123, 0, "Copy"),))})
            pending = {}
            failure = QueryError("RESTORE_FAILED", "interrupted", restored=False)
            with patch.object(editor, "restore", side_effect=failure), patch.object(editor, "_check"), \
                    patch.object(editor, "_observe", return_value=("same", "packed", observed)):
                with self.assertRaises(QueryError) as err:
                    editor._finish_preview(record, pending)
            details = err.exception.details
            self.assertEqual(details["retryable"], retryable)
            self.assertEqual(details["copy_uids"], [123])
            if retryable:
                saved = pending[details["recovery"]]
                self.assertEqual(saved, record)
                record["copies"].clear()
                self.assertTrue(saved["copies"])
            else:
                self.assertNotIn("recovery", details)
                self.assertFalse(pending)

    def test_public_contract_and_validation(self):
        info = bt.help("plan_uv_pack")
        self.assertEqual((info["execute"], info["restore"]), ("model", "restore_model"))
        self.assertTrue(info["read_only"])
        args = dict(object_uids=[2, 1], layer="UV")
        pair = [[1, 0], [2, 0]]
        for arg in (dict(layer=None), dict(layer=" "), dict(object_uids=None), dict(object_uids=[1]),
                    dict(object_uids=[1, 1]), dict(object_uids=[True, 2]), dict(margin=.5), dict(margin=-.1),
                    dict(margin=True), dict(margin=math.nan), dict(epsilon=-1), dict(limit=101),
                    dict(allow_pairs=[pair, pair[::-1]]), dict(allow_pairs=[[[1, 0], [3, 0]]]),
                    dict(allow_pairs=[[0, 1]]), dict(allow_pairs=[[[1, 0], [1, 0]]])):
            self.assertEqual(bt.plan_uv_pack(**{**args, **arg})["error"]["code"], "INVALID_ARGUMENT", arg)
        with patch.dict("sys.modules", bpy=None):
            self.assertEqual(bt.plan_uv_pack(**args)["error"]["code"], "NO_HOST")

    def test_shrink_preserves_shape_margin_and_is_idempotent(self):
        mesh = pinned(separate(rectangle(-2, -3, 3, 1), rectangle(1, 1, .5, .5)[::-1]))
        geos = {11: mesh, 22: mesh}
        data, updates = pack(geos, limit=1)
        self.assertFalse(data["blockers"])
        self.assertLess(data["scale"], 1)
        self.assertEqual(data["overlap_after"]["unexpected"], 0)
        self.assertEqual(len(data["placements"]), 1)
        self.assertEqual(data["placement_total"], 4)
        actual = moved(geos, updates)
        self.assertEqual(mesh.uv[0], (-2, -3))
        boxes = []
        for geo in actual.values():
            for i in [0, 4]:
                u, v = zip(*geo.uv[i:i+4])
                self.assertGreaterEqual(min(*u, *v), .01)
                self.assertLessEqual(max(*u, *v), .99)
                self.assertAlmostEqual((max(u)-min(u))/(max(v)-min(v)), 3 if not i else 1, places=5)
                boxes.append((min(u), min(v), max(u), max(v)))
        for i, (a, b, c, d) in enumerate(boxes):
            for x, y, z, w in boxes[:i]:
                self.assertGreaterEqual(max(a-z, b-w, x-c, y-d), .01)
        self.assertEqual(pack(actual)[1], {})
        self.assertEqual(pack({22: mesh, 11: mesh})[1], updates)

    def test_fixed_corner_and_intentional_overlap_do_not_move(self):
        first = rectangle(.125, .125, .125, .125)
        second = rectangle(.625, .75, .1875, .125)
        moving = rectangle(.0625, .0625, .875, .875)
        geos = {1: pinned(separate(moving, second, first), 8), 2: pinned(separate(moving, second, first), 8)}
        blocked, updates = pack(geos)
        self.assertIn("PROTECTED_OVERLAP", blocked["blockers"])
        self.assertFalse(updates)
        allowed = [[[1, i], [2, i]] for i in [1, 2]]
        data, changes = pack(geos, allow_pairs=allowed)
        self.assertEqual(data["overlap_before"]["total"], 11)
        self.assertEqual(data["overlap_after"]["total"], 2)
        self.assertEqual((data["protected_total"], data["pinned_islands"]), (4, 2))
        self.assertTrue(all(set(changes[k]) == set(range(4)) for k in geos))
        self.assertEqual(pack(moved(geos, changes), allow_pairs=allowed)[1], {})

    def test_same_object_pairs_and_non_overlapping_allowance(self):
        a = rectangle(.15, .02, .25, .25)
        geos = {1: pinned(separate(a, a)), 2: pinned(separate(rectangle(.75, .75, .5, .5)))}
        data, changes = pack(geos, allow_pairs=[[[1, 1], [1, 0]]])
        self.assertEqual(data["overlap_after"]["allowed"], 1)
        self.assertEqual(list(changes), [2])
        data, changes = pack(geos, allow_pairs=[[[1, 1], [2, 0]]])
        self.assertIn("ALLOW_PAIR_NOT_OVERLAPPING", data["blockers"])
        with self.assertRaises(QueryError) as err:
            pack(geos, allow_pairs=[[[1, 1], [2, 1]]])
        self.assertEqual(err.exception.code, "UV_ISLAND_NOT_FOUND")

    def test_incomplete_empty_no_space_and_work_limits(self):
        anchor = pinned(separate(rectangle(0, 0)), 0)
        moving = pinned(separate(rectangle(0, .5)))
        for geo, blocker in ((anchor, "NO_SPACE"), (None, "UV_INCOMPLETE"), (pinned(separate()), "EMPTY_UV"),
                             (pinned(separate(rectangle(-1, 0)), 1), "PROTECTED_OUTSIDE_TILE"),
                             (pinned(separate(rectangle(0, 0, .1, 0))), "UV_INCOMPLETE")):
            data, updates = pack({1: geo, 2: moving})
            self.assertIn(blocker, data["blockers"])
            self.assertFalse(updates)
        with patch("BlenderTools._uv_pack_layout._MAX_WORK", 0):
            data, updates = pack({1: moving, 2: moving})
            self.assertIn("PACK_BUDGET_EXHAUSTED", data["blockers"])
            self.assertFalse(updates)

    def test_connected_island_pinned_by_one_corner(self):
        from test_uv import square
        mesh = pinned(square(), 0)
        mesh.uv = [(x*.25, y*.25) for x, y in mesh.uv]
        data, changes = pack({1: mesh, 2: pinned(separate(rectangle(0, 0)))})
        self.assertEqual(data["pinned_islands"], 1)
        self.assertEqual(list(changes), [2])
        self.assertEqual(data["overlap_after"]["status"], "PASS")
