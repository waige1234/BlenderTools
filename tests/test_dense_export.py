"""等时长采样预检、临时帧率、异常中断和外部改动。"""

from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools import _dense_export as dense
from BlenderTools._core import QueryError, check_time, time_budget


class DenseExportTests(unittest.TestCase):
    def setUp(self):
        self.render = NS(fps=30, fps_base=1.001, frame_map_old=100, frame_map_new=100)
        self.scene = NS(render=self.render)
        self.layer = NS(name="Layer")
        self.bpy = NS(context=NS(scene=self.scene, view_layer=self.layer))
        self.plan = dict(format="GLB", subdivisions=4, clips=[{"end": 9}, {"end": 19}])
        self.baseline = vars(self.render).copy()

    def clock(self):
        return dense.dense_clock(self.bpy, self.scene, self.layer, None, None, self.plan)

    def test_legacy_does_not_require_render(self):
        for plan in ({}, {"format": "GLTF"}):
            self.assertEqual(dense.dense_blockers(None, plan), [])
            with dense.dense_clock(None, None, None, None, None, plan) as count:
                self.assertEqual(count, 1)

    def test_exact_seconds_and_original_scene_time(self):
        for fmt in ("FBX", "USD", "GLTF", "GLB"):
            for n in (1, 2, 4, 8):
                with self.subTest(fmt=fmt, n=n):
                    self.plan.update(format=fmt, subdivisions=n)
                    with self.clock() as count:
                        self.assertEqual(n, count)
                        r = self.render
                        rate = r.fps*r.fps_base if fmt in ("GLTF", "GLB") else r.fps/r.fps_base
                        for t in (1, 4.25, 9, 11, 14.75, 19):
                            self.assertAlmostEqual(t*n/rate, t*1.001/30)
                            self.assertEqual(t*n*r.frame_map_old/r.frame_map_new, t)
                    self.assertEqual(vars(self.render), self.baseline)

    def test_invalid_subdivision_rejected_before_write(self):
        for n in (True, False, 0, -1, 3, 4., None, "4", 16):
            self.plan.update(subdivisions=n)
            with self.subTest(n=n), self.assertRaises(QueryError) as ex:
                with self.clock():
                    self.fail()
            self.assertEqual(ex.exception.details["blockers"], ["INVALID_SUBDIVISIONS"])
        self.assertEqual(vars(self.render), self.baseline)

    def test_limits_and_existing_time_mapping(self):
        self.render.fps = 8191
        self.plan["clips"][1]["end"] = 262143
        self.assertEqual(dense.dense_blockers(self.scene, self.plan), [])
        self.render.frame_map_new = 50
        self.render.fps = 8192
        self.plan["clips"][1]["end"] += 1
        self.assertEqual(dense.dense_blockers(self.scene, self.plan), ["TIME_REMAP", "DENSE_RATE", "DENSE_RANGE"])

    def test_invalid_and_unrepresentable_clock(self):
        for base in (0., -1., float("inf"), float("nan"), 200000.):
            self.render.fps_base = base
            self.assertEqual(dense.dense_blockers(self.scene, self.plan), ["DENSE_RATE"])
        self.plan["format"] = "USD"
        self.assertEqual(dense.dense_blockers(self.scene, self.plan), [])

    def test_timeout_does_not_prevent_rollback(self):
        with patch("BlenderTools._core.monotonic", return_value=1.) as timer, self.assertRaises(QueryError) as ex:
            with time_budget(10), self.clock():
                self.assertEqual(self.render.frame_map_new, 4)
                timer.return_value = 20.
                check_time()
        self.assertEqual(ex.exception.code, "TIMEOUT")
        self.assertEqual(vars(self.render), self.baseline)

    def test_interrupted_mid_setup(self):
        failure = QueryError("TIMEOUT", "cancel")
        with patch.object(dense, "check_time", side_effect=[None, None, failure]), self.assertRaises(QueryError) as ex:
            with self.clock():
                self.fail()
        self.assertIs(ex.exception, failure)
        self.assertEqual(vars(self.render), self.baseline)

    def test_outside_edit_survives_conflict(self):
        with self.assertRaises(QueryError) as ex:
            with self.clock():
                self.render.fps = 25
                self.render.frame_map_new = 5
        self.assertEqual(ex.exception.code, "RESTORE_CONFLICT")
        self.assertEqual(ex.exception.details["fields"], ["fps", "frame_map_new"])
        self.assertEqual(vars(self.render), dict(self.baseline, fps=25, frame_map_new=5))

    def test_failed_set_rolls_back_remaining_fields(self):
        def fail(render, name, value):
            if name == "frame_map_old":
                raise RuntimeError("locked")
            setattr(render, name, value)

        with patch.object(dense, "setattr", fail, create=True), self.assertRaisesRegex(RuntimeError, "locked"):
            with self.clock():
                self.fail()
        self.assertEqual(vars(self.render), self.baseline)

    def test_clamp_detected_and_undone(self):
        def clamp(render, name, value):
            setattr(render, name, min(100, value) if name == "fps" else value)

        with patch.object(dense, "setattr", clamp, create=True), self.assertRaises(QueryError) as ex:
            with self.clock():
                self.fail()
        self.assertEqual(ex.exception.code, "DENSE_RATE")
        self.assertEqual(vars(self.render), self.baseline)
