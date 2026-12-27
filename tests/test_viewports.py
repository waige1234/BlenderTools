"""视口分页、相机来源、计划和冲突保护离线验证。"""

from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _viewports as views, _viewport_edit as edit
from BlenderTools._core import QueryError


def block(uid, **kwargs):
    return NS(session_uid=uid, name=str(uid), library=None, **kwargs)


class ViewportTests(unittest.TestCase):
    def setUp(self):
        self.camera = block(1, type="CAMERA", data=None)
        self.other = block(2, type="CAMERA", data=None)
        self.scene = block(3, frame_current=3, frame_subframe=0, camera=self.camera, timeline_markers=[])
        self.region = NS(view_perspective="PERSP", view_camera_zoom=0, view_camera_offset=[0, 0],
                         view_location=[0, 0, 0], view_distance=2, view_rotation=[1, 0, 0, 0], lock_rotation=False)
        self.space = NS(region_3d=self.region, shading=NS(type="SOLID"), local_view=None, region_quadviews=[],
                        lock_camera=False, lock_cursor=False, lock_object=None, use_local_camera=False,
                        camera=self.camera, lens=50, clip_start=.1, clip_end=300)
        self.item = ("id", 0, NS(width=42, height=22, regions=[]), self.space)

    def view(self):
        return views._view(self.scene, self.item)

    def test_catalog(self):
        for name in ("viewports", "plan_viewport", "apply_viewport", "restore_viewport"):
            doc = bt.help(name)
            self.assertFalse(doc["renders"] or doc["writes_files"] or doc["automatic_restore"])
            self.assertEqual(doc["restore"], "restore_viewport")

    def test_batch(self):
        for name in ("apply_viewport", "restore_viewport"):
            self.assertEqual(bt.batch([dict(tool=name)])["error"]["code"], "WRITE_IN_BATCH")

    def test_no_recovery(self):
        self.assertEqual(bt.restore_viewport(token="absent")["error"]["code"], "UNKNOWN_RECOVERY")

    def test_input(self):
        for opts in (dict(limit=0), dict(offset=True), dict(frame=True), dict(frame=1.5), dict(frame=1048575)):
            self.assertEqual(bt.viewports(**opts)["error"]["code"], "INVALID_ARGUMENT")

    def test_invalid_camera(self):
        for opts in (dict(mode="LOCAL"), dict(mode="LOCAL", camera_uid=True), dict(mode="SCENE", camera_uid=1),
                     dict(mode="CAMERA"), dict(mode="SCENE", location=[1, 2, 3]), dict(mode="ORTHO", zoom=0)):
            self.assertEqual(bt.plan_viewport(view_id="k", **opts)["error"]["code"], "INVALID_ARGUMENT")

    def test_invalid_framing(self):
        for opts in (dict(zoom=float("nan")), dict(zoom=601), dict(zoom=-31), dict(offset=[0, 2]),
                     dict(offset=[True, 0]), dict(offset=[0])):
            reply = bt.plan_viewport(view_id="x", mode="SCENE", **opts)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_free_limits(self):
        for opts in (dict(distance=0), dict(distance=float("inf")), dict(lens=0),
                     dict(location=[1, 2]), dict(location=[0, 0, 1e9])):
            reply = bt.plan_viewport(view_id="x", mode="PERSP", **opts)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_freeze(self):
        offset = [.1, .2]
        plan = edit.plan_viewport(view_id="x", mode="LOCAL", camera_uid=1, offset=offset)
        offset.reverse()
        with patch.object(edit, "_inspect", lambda args: args):
            self.assertEqual(plan()["offset"], [.1, .2])

    def test_malformed_plan(self):
        for plan in (None, {}, dict(args={}), dict(args=dict(mode="LOCAL")), dict(args={}, extra=float("nan"))):
            self.assertEqual(bt.apply_viewport(plan=plan)["error"]["code"], "INVALID_ARGUMENT")

    def test_no_window(self):
        bpy = NS(app=NS(background=True), context=NS(window=None))
        layer = NS(name="layer", objects=NS(active=None))
        with patch.object(views, "_host", return_value=(bpy, self.scene, layer)):
            data = bt.viewports()["data"]
        self.assertEqual(data["items"], [])
        self.assertIsNone(data["screen"])
        self.assertEqual(data["render_camera"]["uid"], 1)

    def test_no_region(self):
        self.space.region_3d = None
        self.assertEqual(self.view()["risks"], ["NO_REGION"])

    def test_free_camera(self):
        self.assertIsNone(self.view()["viewing_camera"])
        self.assertEqual(self.view()["viewport_render_camera"]["uid"], 1)
        self.assertFalse(self.view()["local_render_override"])

    def test_local_binding(self):
        self.space.camera = self.other
        self.space.use_local_camera = True
        self.assertEqual(self.view()["viewport_render_camera"]["uid"], 2)
        self.assertTrue(self.view()["local_render_override"])
        self.assertIsNone(self.view()["viewing_camera"])
        self.region.view_perspective = "CAMERA"
        self.assertEqual(self.view()["viewing_camera"]["uid"], 2)
        self.assertFalse(self.view()["matches_render"])
        self.assertIn("NO_VIEW_CAMERA", self.view()["risks"])

    def test_out_of_sync(self):
        self.space.camera = self.other
        self.assertIn("CAMERA_NOT_SYNCED", self.view()["risks"])
        self.assertIsNone(self.view()["viewport_render_camera"])

    def test_locked(self):
        self.region.lock_rotation = True
        self.space.local_view = object()
        self.space.region_quadviews = [1, 2, 3, 4]
        self.assertEqual(self.view()["risks"], ["QUAD_VIEW", "LOCAL_VIEW", "VIEW_LOCKED"])

    def test_early_binding(self):
        self.scene.timeline_markers = [NS(camera=self.other, name="b", frame=6)]
        self.assertEqual(views._prediction(self.scene, 2)["camera"]["uid"], 2)
        self.assertEqual(self.scene.frame_current, 3)

    def test_ambiguous(self):
        self.scene.timeline_markers = [NS(camera=c, name="same", frame=8) for c in (self.camera, self.other)]
        self.assertEqual(views._prediction(self.scene, 9)["conflict"], {"frame": 8})

    def test_rotation_sync(self):
        expected = self.view()["settings"]
        actual = dict(expected, rotation=[0, 1, 0, 0])
        self.assertFalse(edit._matches(actual, expected))
        actual["mode"] = expected["mode"] = "CAMERA"
        self.assertTrue(edit._matches(actual, expected))
        actual["offset"] = [.1, 0]
        self.assertFalse(edit._matches(actual, expected))

    def test_conflict_keeps_token(self):
        saved = {"before": self.view()["settings"]}
        with patch.dict(edit._pending, {"t": deepcopy(saved)}), patch.object(
                edit, "_verify", side_effect=QueryError("NO_VIEWPORT", "gone")), patch.object(edit, "_set") as write:
            self.assertEqual(bt.restore_viewport(token="t")["error"]["code"], "RESTORE_CONFLICT")
            self.assertEqual(edit._pending["t"], saved)
            write.assert_not_called()
