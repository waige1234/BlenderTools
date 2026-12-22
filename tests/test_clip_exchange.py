"""公开写入入口、临时根变换和失败补偿。不载入 Blender 或真实场景。"""

import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools import _clip_exchange as api
from BlenderTools._core import QueryError
from BlenderTools._exchange_bundle import BundleError


class DispatchTests(unittest.TestCase):
    def test_offline_and_preflight_only(self):
        query = bt.help("plan_clip_exchange")
        self.assertTrue(query["read_only"] and query["batch"])
        self.assertFalse(query["writes_files"])
        for tool in ("export_clips", "restore_exchange"):
            doc = bt.help(tool)
            self.assertTrue(doc["writes_files"])
            self.assertFalse(doc["read_only"] or doc["batch"])
            report = bt.batch([dict(tool="scene"), dict(tool=tool)])
            self.assertEqual((report["failed_index"], report["completed"], report["error"]["code"]),
                             (1, 0, "WRITE_IN_BATCH"))

    def test_invalid_and_blocked_never_dispatch(self):
        with patch.object(api, "_host") as host, patch.object(api, "Bundle") as bundle:
            dst = str(Path.cwd()/"no-write")
            for result in (bt.export_clips(plan={}, output=dst), bt.export_clips(plan={}, output="."),
                           bt.export_clips(plan={}, output=dst, keep=1), bt.restore_exchange(receipt=None)):
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
            blocked = dict(policy="SCENE_CLIP_FILES", blockers=["AMBIGUOUS_CLIP"], request={})
            self.assertEqual(bt.export_clips(plan=blocked, output=dst)["error"]["code"], "PLAN_BLOCKED")
            host.assert_not_called()
            bundle.assert_not_called()
        self.assertEqual(bt.restore_exchange(receipt={"token": "invented"})["error"]["code"], "INVALID_RECEIPT")

    def test_request_recomputed_not_trusted(self):
        p = dict(policy="SCENE_CLIP_FILES", request={}, blockers=[], guard="ok",
                 profile={"options": {"export_animation": True}})
        with patch.object(api, "plan_clip_exchange", return_value=lambda: p):
            self.assertEqual(api._validate(json.loads(json.dumps(p)))(), p)
            copied = dict(p, profile={"options": {"filepath": "replacement"}})
            with self.assertRaisesRegex(QueryError, "重新预检"):
                api._validate(copied)()

    def test_interactive_or_named_background_refused(self):
        for background, path in ((False, ""), (True, "project.blend")):
            host = NS(app=NS(background=background), data=NS(filepath=path, is_saved=bool(path)))
            with patch.object(api, "_host", return_value=(host, None, None)), patch.object(api, "_validate"), \
                    patch.object(api, "Bundle") as create:
                e = bt.export_clips(plan={}, output=str(Path.cwd()/"new"))
                self.assertEqual(e["error"]["code"], "ISOLATED_BACKGROUND_REQUIRED")
                create.assert_not_called()

    def test_pending_output_does_not_get_reported_as_clean(self):
        host = NS(app=NS(background=True), data=NS(filepath="", is_saved=False))
        with patch.object(api, "_host", return_value=(host, None, Mock())), patch.object(api, "_validate"), \
                patch.object(api, "_write_clips", side_effect=QueryError("TIMEOUT", "expired")), \
                patch.object(api, "Bundle") as create:
            create.return_value.abort.side_effect = BundleError("UNSEALED_OUTPUT", "kept")
            result = bt.export_clips(plan={}, output=str(Path.cwd()/"new"), keep=True)
            self.assertEqual(result["error"]["code"], "UNSEALED_OUTPUT")
            self.assertEqual(result["error"]["details"]["reason"], "TIMEOUT")
            create.return_value.finish.assert_not_called()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.scene = NS(frame_start=1, frame_end=19, frame_current=7, frame_subframe=.375,
                        unit_settings=NS(scale_length=.01))
        self.scene.frame_set = self.set_frame
        self.layer = NS(update=lambda: None)
        self.bpy = NS(context=NS(scene=self.scene, view_layer=self.layer))
        self.rig = NS(location=(2., -3., 5.), scale=(2., 2., 2.))
        self.bundle = NS(new_clip=lambda name: Path(name), seal_clip=Mock())
        self.plan = dict(format="GLB", profile=dict(extension=".glb"),
                         clips=[dict(name="A", scene_range=[1, 5]), dict(name="B", scene_range=[14, 19])],
                         correction=dict(world_factor=.01, scene_scale=1.))

    def set_frame(self, t, subframe=0):
        self.scene.frame_current, self.scene.frame_subframe = t, subframe

    def execute(self, dispatch):
        with patch.object(api, "_host", return_value=(self.bpy, self.scene, self.layer)), \
                patch.object(api, "_objects", return_value=(self.rig, None)), patch.object(api, "_dispatch", dispatch):
            api._write_clips(self.bundle, self.plan)

    def state(self):
        s = self.scene
        return (tuple(self.rig.location), tuple(self.rig.scale), s.unit_settings.scale_length,
                s.frame_start, s.frame_end, s.frame_current, s.frame_subframe)

    def test_scaled_translation_disjoint_ranges_and_subframe_restored(self):
        before, observations = self.state(), []
        self.execute(lambda *args: observations.append(self.state()))
        self.assertEqual(self.state(), before)
        self.assertEqual([row[3:] for row in observations], [(1, 5, 1, 0), (14, 19, 14, 0)])
        for row in observations:
            self.assertEqual(row[:3], ((.02, -.03, .05), (.02, .02, .02), 1.))
        self.assertEqual(self.bundle.seal_clip.call_count, 2)

    def test_interruption_and_conflict(self):
        before = self.state()
        with self.assertRaisesRegex(QueryError, "expired"):
            self.execute(Mock(side_effect=[None, QueryError("TIMEOUT", "expired")]))
        self.assertEqual(self.state(), before)
        def external(*args):
            self.rig.location = (2., 4., 6.)
        with self.assertRaises(QueryError) as exc:
            self.execute(external)
        self.assertEqual(exc.exception.code, "RESTORE_CONFLICT")
        self.assertEqual(self.state(), ((2., 4., 6.), *before[1:]))

    def test_mid_transform_failure_restores_earlier_assignment(self):
        class Locked:
            location = (7., 8., 9.)
            @property
            def scale(self):
                return (1., 1., 1.)
            @scale.setter
            def scale(self, _):
                raise RuntimeError("locked")
        self.rig = Locked()
        before = self.state()
        with self.assertRaisesRegex(RuntimeError, "locked"):
            self.execute(Mock())
        self.assertEqual(self.state(), before)
        self.bundle.seal_clip.assert_not_called()
