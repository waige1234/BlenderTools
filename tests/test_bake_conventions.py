"""法线 Y 方向与 AO 采样预算的预检、计划绑定和隔离场景设置。"""

from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _atlas_bake as atlas, _bake_execute as run, _bake_state as state, _projection as projection
from BlenderTools._core import QueryError


def scene(samples=12, normal_g="POS_Y"):
    fmt = NS(file_format="PNG", color_mode="RGB", color_depth="8")
    return NS(cycles=NS(samples=samples, use_adaptive_sampling=True),
              render=NS(bake=NS(normal_g=normal_g), image_settings=fmt),
              objects=[NS(session_uid=i, type="MESH", name=str(i), library=None,
                          data=NS(session_uid=10+i, polygons=[0])) for i in (1, 2, 3)])


class BakeConventionTests(unittest.TestCase):
    def test_argument_limits(self):
        with patch.dict("sys.modules", bpy=None):
            for target in (dict(object_uid=1), dict(object_uids=[1, 2])):
                for kind, key, valid, invalid in (
                    ("NORMAL", "normal_y", ("POS_Y", "NEG_Y"), ("POS_X", "NEG_Z", "neg_y", 1, [], False)),
                    ("AO", "ao_samples", (1, 64, 4096), (0, -1, 4097, 1., True, "2", [], float("nan"))),
                ):
                    for value in valid+invalid:
                        reply = bt.plan_bake_execution(**target, source_uids=[3], output_dir="out",
                                                       bake_type=kind, **{key: value})
                        expected = "NO_HOST" if value in valid and type(value) in (int, str) else "INVALID_ARGUMENT"
                        self.assertEqual(reply["error"]["code"], expected, (target, kind, value))
                    for other in {"NORMAL", "AO", "EMIT"}-{kind}:
                        reply = bt.plan_bake_execution(**target, bake_type=other, output_dir="out",
                                                       source_uids=None if other == "EMIT" else [3],
                                                       **{key: valid[0]})
                        self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_defaults_and_isolation(self):
        original = scene(24, "NEG_Y")
        for kind, explicit, expected in (
            ("NORMAL", {}, dict(normal_y="POS_Y")),
            ("NORMAL", dict(normal_y="NEG_Y"), dict(normal_y="NEG_Y")),
            ("AO", {}, dict(ao_samples=24)),
            ("AO", dict(ao_samples=8), dict(ao_samples=8)),
        ):
            args = projection.request(1, kind, [3], 0, 0, **explicit)
            control = projection.controls(args)
            self.assertEqual(control, dict(bake_type=kind, **explicit))
            temp = scene(100)
            record = dict(controls=control)
            projection.configure(temp, original, record)
            self.assertEqual(record["applied"], expected)
            self.assertEqual(temp.cycles.samples, expected.get("ao_samples", 24))
            self.assertEqual(temp.render.bake.normal_g, expected.get("normal_y", "POS_Y"))
            self.assertEqual(temp.cycles.use_adaptive_sampling, "ao_samples" not in explicit)
            self.assertEqual(original, scene(24, "NEG_Y"))

    def test_clamped_budget_rejected(self):
        class Fixed:
            samples = property(lambda self: 2, lambda self, value: None)

        with self.assertRaises(QueryError) as error:
            projection.configure(NS(cycles=Fixed()), scene(), dict(controls=dict(bake_type="AO", ao_samples=16)))
        self.assertEqual(error.exception.code, "CHANGE_MISMATCH")

    def test_preserve_guard_when_request_and_report_both_edited(self):
        original = scene()
        host = NS(app=NS(background=True), data=NS(filepath=""))

        def inspect():
            return dict(context=dict(target="IMAGE_TEXTURES", save_mode="INTERNAL"), bake_options={},
                        blockers=[], images=[], slots=dict(items=[]))

        def plan(kind, **options):
            return state.plan_bake_execution(object_uid=1, source_uids=[3], output_dir="out",
                                             bake_type=kind, **options)()

        with patch.object(state, "_host", return_value=(host, original, None)), \
                patch.object(projection, "_host", return_value=(host, original, None)), \
                patch.object(state._bake, "plan_bake", return_value=inspect), \
                patch.object(state, "source", return_value="original"), \
                patch.object(projection, "_static", side_effect=lambda obj: obj.session_uid), \
                patch.object(run, "_launch") as launch:
            normal = plan("NORMAL")
            ao = plan("AO", ao_samples=8)
            self.assertEqual(normal["report"]["bake_options"]["normal_g"], "POS_Y")
            self.assertEqual(ao["report"]["projection"]["samples"], 8)
            self.assertNotIn("ao_samples", ao["report"]["bake_options"])
            self.assertNotEqual(plan("AO")["guard"], plan("AO", ao_samples=12)["guard"])
            for before, after in ((normal, plan("NORMAL", normal_y="NEG_Y")), (ao, plan("AO", ao_samples=4))):
                self.assertTrue(before["ready"] and after["ready"])
                edited = deepcopy(before)
                edited["args"], edited["report"] = after["args"], after["report"]
                self.assertEqual(bt.bake(plan=edited)["error"]["code"], "STALE_PLAN")
            original.render.bake.normal_g = "NEG_Y"
            self.assertEqual(bt.bake(plan=normal)["error"]["code"], "STALE_PLAN")
            launch.assert_not_called()

    def test_atlas_uses_one_setting_and_returns_it_after_resume(self):
        original = scene(32)
        settings = dict(bake_type="AO", ao_samples=64)
        record = dict(controls=settings, sources=[3], selection=[1, [1]], source="guard", events=[],
                      projection_uv=None, atlas=True, atlas_result={})
        members = [dict(uid=uid, guard=str(uid), slots={}, projection={}) for uid in (1, 2)]
        temps = []

        def create(child, plan):
            temp = scene()
            projection.configure(temp, original, child)
            temps.append(temp)
            return child["uid"]

        with patch.object(projection, "create", side_effect=create):
            atlas.create(record, dict(report=dict(images=[], atlas=dict(members=members))))
        self.assertEqual([s.cycles.samples for s in temps], [64, 64])
        self.assertEqual(original.cycles.samples, 32)
        with patch.dict(run._pending, {"token": record}), patch.object(atlas, "recheck", return_value="guard"), \
                patch.object(state, "selection", return_value=record["selection"]), \
                patch.object(run.delivery, "deliver", return_value={}):
            data = bt.resume_bake(token="token")["data"]
            self.assertTrue(data["resumed"])
            self.assertEqual(data["projection"], {"ao_samples": 64})
