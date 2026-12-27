"""独立片段归属、分文件计划和校正策略。所有操作只读取模拟 RNA。"""

import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._exchange_plan import plan_clip_exchange
import test_exchange
from test_animation import animation, slot
from test_exchange_clips import action, clip
from test_nla import track
from test_queries import block
from test_shape_drivers import shape


def request(name="First", start=1, end=9):
    return dict(name=name, start=start, end=end)


def binding(uid, path='pose.bones["Base"].location', end=9):
    key = path.startswith("key_blocks")
    target = slot(1234, "KERise", "KEY") if key else slot(1234, "OBRig")
    curve = NS(data_path=path, array_index=0, mute=False, group=None, modifiers=[], sampled_points=[],
               is_valid=True, keyframe_points=[NS(co=NS(x=float(t))) for t in (1, 5, end)])
    result = action(uid, (target, [curve]))
    result.frame_range = (1, end)
    result.override_library, result.is_editable = None, True
    ad = animation(result, target)
    ad.action_extrapolation, ad.action_influence = "NOTHING", 1.
    return ad


class ExchangePlan(unittest.TestCase):
    def setUp(self):
        test_exchange.ExportReport.setUp(self)
        self.scene.animation_data = None
        self.scene.frame_end = 19
        self.scene.unit_settings.scale_length = .01
        self.rig.children, self.body.children = [self.body], []
        self.rig.delta_location = (0., 0., 0.)
        self.rig.lock_location = self.rig.lock_scale = (False, False, False)
        self.body.show_only_shape_key = False
        self.body.parent_type, self.body.vertex_groups = "OBJECT", [object()]
        mod = self.body.modifiers[0]
        mod.use_vertex_groups, mod.use_bone_envelopes = True, False
        mod.use_deform_preserve_volume, mod.vertex_group = False, ""
        self.body.data.shape_keys = None
        current = self.rig.animation_data = binding(31)
        second = binding(32)
        part = self.part = clip(second.action, second.action_slot, 11, 19)
        part.action_frame_end, part.use_reverse, part.scale = 9, False, 1.
        part.repeat, part.blend_type, part.extrapolation = 1., "REPLACE", "NOTHING"
        part.blend_in = part.blend_out = part.influence = 0.
        current.nla_tracks = [track("Second", part)]
        props = self.ops.wm.usd_export.get_rna_type.return_value.properties
        choices = [NS(identifier=n) for n in ("NEGATIVE_Z", "Y")]
        for name in ("export_global_forward_selection", "export_global_up_selection"):
            props[name] = NS(type="ENUM", enum_items=choices)
        self.requests = [request(), request("Return", 11, 19)]

    def read(self, **options):
        args = dict({"format": "GLB", "clips": self.requests}, **options)
        report = plan_clip_exchange(**args)()
        json.dumps(report, allow_nan=False)
        return report

    def add_shape(self):
        basis, target = shape("Basis"), shape("Rise")
        for key in (basis, target):
            key.relative_key, key.vertex_group, key.mute = basis, "", False
        keys = self.body.data.shape_keys = block("Key", 33, reference_key=basis, use_relative=True,
                                               key_blocks=[basis, target], id_type="KEY")
        keys.animation_data = binding(34, target.path_from_id()+".value", 19)
        return keys

    def test_packed_single_file_is_unsafe_for_fbx_copy(self):
        img = block("Packed", 84, source="FILE", packed_file=object(), filepath="//packed.png")
        tex = NS(type="TEX_IMAGE", name="Color", image=img)
        out = NS(type="OUTPUT_MATERIAL", is_active_output=True)
        edge = NS(is_valid=True, is_muted=False, from_node=tex, to_node=out)
        tree = NS(nodes=[tex, out], links=[edge], animation_data=None)
        mat = block("Mat", 85, node_tree=tree, animation_data=None)
        self.body.material_slots = [NS(material=mat)]
        self.assertIn("FBX_PACKED_COPY_RISK", self.read(format="FBX")["blockers"])
        self.assertFalse(self.read(format="GLB")["blockers"])

    def test_input_closed_intervals_unsafe_names_and_types(self):
        bad = [None, (), [], [request(str(i)) for i in range(17)], [1], [dict(request(), path="")],
               [request(), request("fiRst", 11, 19)], [request(), request("Return", 9, 19)],
               [request(end=1)], [request(start=False)], [request(end=8.)], [request(start=-1)]]
        for name in ("", "中文", "a/b", "x.txt", "con", "nUL", "COM3", "A"*65, 1, False, None):
            bad.append([request(name)])
        with patch("BlenderTools._exchange_plan._host") as host:
            for inputs in bad:
                with self.subTest(inputs=inputs), self.assertRaises(QueryError) as ex:
                    plan_clip_exchange(format="FBX", clips=inputs)
                self.assertEqual(ex.exception.code, "INVALID_ARGUMENT")
            host.assert_not_called()

    def test_copied_request_and_cancellation(self):
        read = plan_clip_exchange(format="GLTF", clips=self.requests)
        self.requests[0]["name"] = "../changed"
        self.assertEqual(read()["clips"][0]["name"], "First")
        with patch("BlenderTools._core.monotonic", side_effect=[1, 4, 5]), time_budget(1):
            with self.assertRaises(QueryError) as ex:
                read()
            self.assertEqual(ex.exception.code, "TIMEOUT")

    def test_slot_handles_are_only_unique_within_action(self):
        result = self.read()
        self.assertFalse(result["blockers"])
        self.assertTrue(result["original"]["check_files"])
        first, second = result["clips"]
        self.assertEqual((first["kind"], second["kind"]), ("ACTIVE", "NLA"))
        self.assertEqual((first["action"]["uid"], second["action"]["uid"]), (31, 32))
        self.assertEqual(first["slot"], second["slot"])
        self.assertEqual(second["scene_range"], [11, 19])
        self.assertEqual(second["source_scene_range"], [11, 19])
        self.assertEqual((second["slot_key_range"], second["path"]), ([1, 9], [0]))
        self.assertEqual(first["action_range"], second["action_range"])
        self.assertEqual((first["file"], second["file"]), ("First/sample.glb", "Return/sample.glb"))
        self.assertEqual(self.part.influence, 0.)

    def test_partial_and_reverse_scaled_strip_ranges_in_request_order(self):
        self.part.scale, self.part.use_reverse, self.part.frame_end = .5, True, 15
        result = self.read(clips=[request("Last", 12, 14), request("Head", 2, 4)])
        self.assertFalse(result["blockers"])
        self.assertEqual([x["action_range"] for x in result["clips"]], [[7, 3], [2, 4]])

    def test_four_format_corrections_only_read(self):
        for fmt in ("FBX", "GLTF", "GLB", "USD"):
            with self.subTest(fmt=fmt):
                p = self.read(format=fmt, gltf_native_axes=fmt in ("GLTF", "GLB"))
                self.assertFalse(p["blockers"])
                c = p["correction"]
                self.assertEqual((c["world_factor"], c["scene_scale"]),
                                 (1., .01) if fmt == "FBX" else (.01, 1.))
                self.assertEqual(c["target_axes"], ["-Z", "Y"])
                options = p["profile"]["options"]
                if fmt == "FBX":
                    self.assertTrue(options["apply_unit_scale"])
                elif fmt == "USD":
                    self.assertTrue(options["convert_orientation"])
                    self.assertEqual(options["export_global_forward_selection"], "NEGATIVE_Z")
                else:
                    self.assertTrue(options["export_yup"] and not options["export_anim_scene_split_object"])
                    self.assertFalse(p["original"]["profile"]["options"]["export_yup"])
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe, self.scene.unit_settings.scale_length),
                         (4, .25, .01))
        for group in vars(self.ops).values():
            for op in vars(group).values():
                op.assert_not_called()

    def test_corrected_profile_rechecks_operator(self):
        del self.ops.wm.usd_export.get_rna_type.return_value.properties["export_global_forward_selection"]
        report = self.read(format="USD")
        self.assertFalse(report["original"]["blockers"])
        self.assertIn("EXPORT_OPTIONS", report["blockers"])

    def test_check_shapes_and_disable_fbx_modifier_application(self):
        keys = self.add_shape()
        self.ops.export_scene.fbx.get_rna_type.return_value.properties["use_mesh_modifiers"] = NS(type="BOOLEAN")
        report = self.read(format="FBX")
        self.assertFalse(report["blockers"])
        self.assertFalse(report["profile"]["options"]["use_mesh_modifiers"])
        self.assertEqual(report["shape"]["action"]["uid"], 34)
        self.assertEqual(report["shape"]["slot"]["target_id_type"], "KEY")
        keys.animation_data.drivers = [NS(data_path='key_blocks["Rise"].value', array_index=0, mute=False)]
        self.assertIn("DRIVERS", self.read()["blockers"])

    def test_conflicts_and_extrapolated_action(self):
        ad = self.rig.animation_data
        ad.action_extrapolation = "HOLD_FORWARD"
        self.assertIn("AMBIGUOUS_CLIP", self.read()["clips"][1]["blockers"])
        ad.action_extrapolation = "NOTHING"
        self.part.frame_start = 9
        self.assertIn("AMBIGUOUS_CLIP", self.read()["clips"][0]["blockers"])

    def test_disabled_strip_and_partial_coverage(self):
        self.part.mute = True
        self.assertIn("CLIP_DISABLED", self.read()["blockers"])
        self.part.mute = False
        p = self.read(clips=[request(start=10, end=17), request("After", 20, 21)])
        self.assertIn("CLIP_NOT_COVERED", p["clips"][0]["blockers"])
        self.assertEqual(p["clips"][1]["blockers"], ["CLIP_OUTSIDE_SCENE", "NO_CLIP"])
        self.part.use_animated_time = True
        self.assertIn("COMPLEX_NLA", self.read()["blockers"])

    def test_missing_slot_and_unsupported_object_motion(self):
        self.rig.animation_data = binding(51, "location")
        self.assertIn("RIG_OBJECT_ANIMATION", self.read()["blockers"])
        self.rig.animation_data.action_slot = None
        self.assertIn("INVALID_SLOT", self.read()["blockers"])
        self.rig.animation_data = None
        self.assertIn("NO_CLIP", self.read()["blockers"])

    def test_invalid_selection_parent_and_skin(self):
        self.body.parent_type = "BONE"
        self.body.modifiers[0].use_bone_envelopes = True
        self.rig.children.append(self.extra)
        self.assertTrue({"CHARACTER_PARENT", "SKIN_BINDING", "UNSELECTED_CHILD"}
                        <= set(self.read()["blockers"]))
        self.extra.select_get = lambda **kwargs: True
        self.assertIn("CHARACTER_SELECTION", self.read()["blockers"])

    def test_readonly_data_constraints_and_unknown_units(self):
        self.body.data.is_editable = False
        self.rig.constraints = [object()]
        self.scene.unit_settings.system = "NONE"
        p = self.read()
        self.assertEqual(p["status"], "BLOCKED")
        self.assertTrue({"NOT_LOCAL_EDITABLE", "CONSTRAINTS", "UNKNOWN_UNITS"} <= set(p["blockers"]))

    def test_lock_and_delta_location_only_block_when_scaling_rig(self):
        self.rig.delta_location = (0., 2., 0.)
        self.rig.lock_scale = (True, False, False)
        for fmt in ("GLB", "GLTF", "USD"):
            self.assertTrue({"RIG_DELTA_LOCATION", "RIG_TRANSFORM_LOCKED"} <= set(self.read(format=fmt)["blockers"]))
        self.assertFalse(self.read(format="FBX")["blockers"])
        self.scene.unit_settings.scale_length = 1.
        self.assertFalse(self.read()["blockers"])

    def test_scene_animation_and_pinned_shape(self):
        self.add_shape()
        self.scene.animation_data = animation()
        self.scene.animation_data.drivers = [object()]
        self.body.show_only_shape_key = True
        self.assertTrue({"SCENE_ANIMATION", "SHAPE_PINNED"} <= set(self.read()["blockers"]))

    def test_linked_image_and_animated_material(self):
        image = block("Paint", 52, source="FILE", packed_file=object())
        image.library = block("Linked", 53)
        tex = NS(type="TEX_IMAGE", image=image, name="Color")
        tree = NS(nodes=[tex], links=[], animation_data=None)
        material = block("Mat", 54, animation_data=None, node_tree=tree)
        self.body.material_slots = [NS(material=material)]
        self.assertIn("MATERIAL_DEPENDENCY", self.read()["blockers"])
        image.library = None
        material.animation_data = animation()
        self.assertIn("MATERIAL_DEPENDENCY", self.read()["blockers"])


if __name__ == "__main__":
    unittest.main()
