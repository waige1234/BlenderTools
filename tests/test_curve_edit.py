"""普通 Python 验证曲线编辑参数、计划重建及恢复分派。独立台架另查实际求值。"""

from copy import deepcopy
import json
import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools import _changes, _curve_data, _curve_edit
from BlenderTools._core import QueryError


class CurveMeasureTests(unittest.TestCase):
    def setUp(self):
        class ScaleX:
            def __matmul__(self, p):
                return (p[0] * 2, p[1], p[2])

        self.mesh = Record(vertices=[Record(co=p) for p in [(0, 0, 0), (3, 0, 0), (3, 4, 0)]],
                           edges=[Record(vertices=e) for e in [(0, 1), (1, 2)]],
                           polygons=[], materials=[], uv_layers=[], loops=[], loop_triangles=[])
        self.obj = Record()
        self.owner = Record(is_evaluated=True, original=self.obj, matrix_world=ScaleX(),
                            to_mesh=Mock(return_value=self.mesh), to_mesh_clear=Mock())
        self.obj.evaluated_get = Mock(return_value=self.owner)
        self.bpy = Record(context=Record(evaluated_depsgraph_get=Mock(return_value=object())))
        self.layer = Record(objects=[self.obj])

    def measure(self):
        return _curve_data.measure(self.bpy, self.layer, self.obj)

    def test_sampled_lengths_and_face_geometry(self):
        with patch.object(_curve_data, "_geometry_id", return_value="test"):
            wire = self.measure()
            self.assertEqual((wire["length"], wire["world_length"]), (7, 10))
            self.assertEqual(wire["world_bounds"]["max"], [6, 4, 0])
            self.mesh.polygons.append(object())
            surface = self.measure()
            self.assertIsNone(surface["length"])
            self.assertIsNone(surface["world_length"])
        self.assertEqual(self.owner.to_mesh_clear.call_count, 2)

    def test_release_temporary_mesh_on_timeout_only_if_acquired(self):
        self.owner.to_mesh.return_value = None
        self.assertFalse(self.measure()["available"])
        self.owner.to_mesh_clear.assert_not_called()
        self.owner.to_mesh.return_value = self.mesh
        with patch.object(_curve_data, "_geometry_id", side_effect=QueryError("TIMEOUT", "late")):
            with self.assertRaises(QueryError) as exc:
                self.measure()
        self.assertEqual(exc.exception.code, "TIMEOUT")
        self.owner.to_mesh_clear.assert_called_once_with()


class CurveValueTests(unittest.TestCase):
    def setUp(self):
        self.bezier = {
            "type": "BEZIER", "cyclic": False,
            "points": [
                dict(co=[u, 0, 0], handle_left=[u - 0.25, 0, 0], handle_right=[u + 0.25, 0, 0],
                     handle_left_type="FREE", handle_right_type="FREE", tilt=0.25, radius=2)
                for u in (0, 1, 2)
            ],
        }
        self.poly = {"type": "POLY", "cyclic": False,
                     "points": [{"co": [0, 0, 0, 1]}, {"co": [1, 0, 0, 0.75]}, {"co": [1, 1, 0, 1]}]}

    def propose(self, row, **args):
        before = deepcopy(row)
        spec = bt._prepare("plan_curve_edit", {"uid": 1, **args}).spec
        updated, blockers = _curve_edit.propose(row, spec)
        self.assertEqual(row, before)
        return updated, blockers

    def test_moving_bezier_point_preserves_both_handle_offsets(self):
        updated, blockers = self.propose(self.bezier, point=1, co=[3, -1, 2])
        self.assertFalse(blockers)
        expected = deepcopy(self.bezier)
        expected["points"][1].update(co=[3, -1, 2], handle_left=[2.75, -1, 2],
                                    handle_right=[3.25, -1, 2])
        self.assertEqual(updated, expected)

    def test_explicit_handle_is_absolute_with_or_without_moving_point(self):
        for move in (False, True):
            args = {"co": [2, 1, 0]} if move else {}
            updated, blockers = self.propose(self.bezier, point=1, handle_left=[-2, 0, 2], **args)
            self.assertFalse(blockers)
            expected = deepcopy(self.bezier)
            expected["points"][1]["handle_left"] = [-2, 0, 2]
            if move:
                expected["points"][1].update(co=[2, 1, 0], handle_right=[2.25, 1, 0])
            self.assertEqual(updated, expected)

    def test_automatic_neighbor_blocks_whole_spline_edit(self):
        for kind in ("AUTO", "ALIGNED", "VECTOR"):
            self.bezier["points"][0]["handle_right_type"] = kind
            updated, blockers = self.propose(self.bezier, point=1, co=[2, 1, 0])
            self.assertIn("CONSTRAINED_HANDLES", blockers)
            self.assertEqual(updated, self.bezier)

    def test_implicit_handle_motion_cannot_collapse_or_overflow(self):
        # 锚点本身仍可表示，0.25 的手柄偏移却会在单精度下消失。
        updated, blockers = self.propose(self.bezier, point=1, co=[2**24, 0, 0])
        self.assertIn("HANDLE_COLLAPSE", blockers)
        self.assertEqual(updated, self.bezier)
        self.bezier["points"][1]["handle_left"] = [2**127, 0, 0]
        updated, blockers = self.propose(self.bezier, point=1, co=[2**127, 0, 0])
        self.assertIn("HANDLE_OVERFLOW", blockers)
        self.assertEqual(updated, self.bezier)

    def test_poly_weight_survives_closure_and_coordinate_change(self):
        updated, blockers = self.propose(self.poly, point=1, co=[2, -1, 0], cyclic=True)
        self.assertFalse(blockers)
        expected = deepcopy(self.poly)
        expected["points"][1]["co"] = [2, -1, 0, 0.75]
        expected["cyclic"] = True
        self.assertEqual(updated, expected)
        reopened, blockers = self.propose(updated, cyclic=False)
        self.assertFalse(blockers)
        self.assertEqual(reopened, dict(expected, cyclic=False))

    def test_poly_rejects_bezier_handle(self):
        _, blockers = self.propose(self.poly, point=0, handle_right=[0, 0, 1])
        self.assertIn("POLY_HANDLE", blockers)

    def test_out_of_range_point_and_short_poly_closure(self):
        with self.assertRaises(QueryError) as err:
            self.propose(self.poly, point=3, co=[0, 1, 2])
        self.assertEqual(err.exception.code, "INDEX_OUT_OF_RANGE")
        short = dict(self.poly, points=self.poly["points"][:2])
        updated, blockers = self.propose(short, cyclic=True)
        self.assertIn("TOO_FEW_POINTS", blockers)
        self.assertEqual(updated, short)

    def test_rounding_to_same_poly_coordinate_does_not_move_point(self):
        updated, blockers = self.propose(self.poly, point=1, co=[1 + 2**-26, 0, 0])
        self.assertFalse(blockers)
        self.assertEqual(updated, self.poly)


class CurveEditTests(unittest.TestCase):
    def setUp(self):
        modules = patch.dict(sys.modules, {"bpy": None})
        modules.start()
        self.addCleanup(modules.stop)

    def assert_error(self, reply, code="INVALID_ARGUMENT"):
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code)

    def test_valid_plans_reach_host_boundary(self):
        info = bt.help("plan_curve_edit")
        self.assertTrue(info["read_only"] and info["batch"])
        for args in (dict(cyclic=False), dict(spline=2, cyclic=True),
                     dict(point=0, co=[0, 0, 0]), dict(point=2, handle_left=(-1, 0.5, 4)),
                     dict(point=5, handle_right=[0, 1, 2], cyclic=False)):
            with self.subTest(args=args):
                self.assert_error(bt.plan_curve_edit(uid=1, **args), "NO_HOST")

    def test_scope_and_indices(self):
        for args in ({}, {"point": 0}, {"co": [0, 1, 2]}, {"handle_left": [0, 1, 2]},
                     {"handle_right": [0, 1, 2], "cyclic": True},
                     {"cyclic": False, "source": "EVALUATED"}, {"cyclic": "true"},
                     {"cyclic": 1}, {"cyclic": 0}, {"cyclic": []}):
            with self.subTest(args=args):
                self.assert_error(bt.plan_curve_edit(uid=1, **args))
        for key in ("uid", "spline", "point"):
            for value in (True, -1, None, 1.0, "1", []):
                with self.subTest(key=key, value=value):
                    args = dict(uid=1, spline=0, point=0, co=[1, 2, 3])
                    args[key] = value
                    self.assert_error(bt.plan_curve_edit(**args))
        self.assert_error(bt.plan_curve_edit(uid=0, cyclic=True))

    def test_xyz_shape_and_single_precision_limits(self):
        for key in ("co", "handle_left", "handle_right"):
            for value in ([], [1, 2], [1, 2, 3, 1], "123", {"x": 1, "y": 2, "z": 3},
                          [0, "1", 2], [0, False, 2], [0, 1, float("nan")], [0, float("inf"), 0],
                          [-1e39, 0, 0], [0, 0, 10**400]):
                with self.subTest(key=key, value=value):
                    self.assert_error(bt.plan_curve_edit(uid=1, point=0, **{key: value}))

    def test_bad_plan_in_batch_prevents_all_reads(self):
        steps = [{"tool": "curve"}, {"tool": "plan_curve_edit", "args": {"uid": 1, "point": 0}}]
        with patch.object(bt, "_read") as read:
            report = bt.batch(steps)
            read.assert_not_called()
        self.assert_error(report)
        self.assertEqual((report["phase"], report["failed_index"]), ("preflight", 1))

    def test_argument_freezing_and_write_dispatch(self):
        args = dict(uid=1, point=0, co=[1, 2, 3], handle_left=[0, 2, 3],
                    handle_right=[2, 2, 3], cyclic=False)
        request = bt._prepare("plan_curve_edit", args)
        self.assertIsInstance(request, _curve_edit.CurvePlan)
        for key in ("co", "handle_left", "handle_right"):
            expected = args[key].copy()
            args[key].clear()
            self.assertEqual(list(request.spec[key]), expected)
        self.assertEqual(request.spec["action"], "CURVE_EDIT")
        plan = json.loads(json.dumps({"args": request.spec, "guard": "before"}))
        with patch.object(_curve_edit, "execute", return_value={"uid": 1}) as execute:
            for keep in (False, True):
                with self.subTest(keep=keep):
                    self.assertTrue(bt.model(plan=plan, keep=keep)["ok"])
                    rebuilt, supplied, kept, pending = execute.call_args.args
                    self.assertIsInstance(rebuilt, _curve_edit.CurvePlan)
                    self.assertEqual(rebuilt.spec, request.spec)
                    self.assertEqual(supplied, plan)
                    self.assertIsNot(supplied["args"], plan["args"])
                    self.assertIs(kept, keep)
                    self.assertIs(pending, _changes._pending)
            plan["args"]["co"] = [1, 2]
            self.assert_error(bt.model(plan=plan))
            self.assertEqual(execute.call_count, 2)

    def test_refused_or_stale_plan_cannot_attach(self):
        args = bt._prepare("plan_curve_edit", {"uid": 1, "cyclic": True}).spec
        for status, code in (("BLOCKED", "CURVE_BLOCKED"), ("NO_CHANGE", "NO_CHANGE")):
            plan = {"args": args, "status": status, "ready": False}
            with patch.object(_curve_edit.CurvePlan, "assess", return_value=(plan, {}, None)), \
                    patch.object(_curve_edit, "_attach") as attach:
                self.assert_error(bt.model(plan=plan), code)
                altered = deepcopy(plan)
                altered.update(ready=True, status="READY")
                self.assert_error(bt.model(plan=altered, keep=True), "STALE_PLAN")
                attach.assert_not_called()

    def test_recovery_token_survives_conflict_and_expires_after_success(self):
        token = "curve-copy"
        record = {"kind": "curve", "spec": {"uid": 7}}
        baseline = {"vertices": 3, "edges": 2, "length": 4.5}
        conflict = QueryError("RESTORE_CONFLICT", "曲线已发生外部变化", restored=False)
        with patch.dict(_changes._pending, {token: record}), \
                patch.object(_curve_edit, "restore", side_effect=[conflict, baseline]) as restore:
            self.assert_error(bt.restore_model(token=token), "RESTORE_CONFLICT")
            self.assertIs(_changes._pending[token], record)
            reply = bt.restore_model(token=token)
            self.assertEqual(reply["data"], {"uid": 7, "restored": True, "baseline": baseline})
            self.assert_error(bt.restore_model(token=token), "UNKNOWN_RECOVERY")
            self.assertEqual(restore.call_count, 2)


if __name__ == "__main__":
    unittest.main()
