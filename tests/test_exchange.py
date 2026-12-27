"""离线核对格式算子、导出边界、动画槽和采样网格。模拟宿主中无可执行的文件操作。"""

import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import BlenderTools as bt
from BlenderTools._exchange_formats import on_grid, profile, sampling
from test_animation import Action, animation, slot
from test_queries import LayerObjects, block, geometry, instance
from test_support_fk import world


class Profiles(unittest.TestCase):
    def test_public_entries_are_read_only(self):
        for name in ("exchange_formats", "plan_export"):
            info = bt.help(name)
            self.assertTrue(info["read_only"] and info["batch"])
            self.assertEqual(info["formats"], ["FBX", "GLTF", "GLB", "USD"])
            self.assertNotIn(name, bt.PLANNERS)
            with patch.dict(sys.modules, {"bpy": None}):
                self.assertEqual(bt.call(name, **info["example"]["args"])["error"]["code"], "NO_HOST")
        self.assertFalse(bt.help("plan_export")["writes_files"])

    def test_invalid_arguments_do_not_dispatch_first_query(self):
        bad = (dict(format="fbx"), dict(format=None), dict(scope="ACTIVE"), dict(root_uid=2),
               dict(scope="HIERARCHY"), dict(scope="HIERARCHY", root_uid=True), dict(root_bone=" "),
               dict(axis_up="Y"), dict(axis_forward="X"), dict(axis_forward="-X", axis_up="X"),
               dict(axis_forward="NEGATIVE_X", axis_up="Z"), dict(start=1), dict(end=1),
               dict(start=True, end=2), dict(start=2, end=1), dict(start=1, end=1048575),
               dict(start=1, end=2.0), dict(sample_step=0), dict(sample_step=121), dict(sample_step=1.5),
               dict(sample_step=False), dict(animation=1), dict(offset=True), dict(limit=101),
               dict(filepath="never.glb"), dict(keep=True), dict(check_files=1), dict(gltf_native_axes=1),
               dict(gltf_split_objects=None), dict(gltf_split_objects=True, animation=False),
               dict(format="USD", gltf_native_axes=True), dict(format="FBX", gltf_split_objects=True))
        for options in bad:
            with self.subTest(options=options), patch.object(bt, "_read") as read:
                report = bt.batch([dict(tool="scene"), dict(tool="plan_export", args=dict({"format": "GLB"}, **options))])
                self.assertEqual((report["phase"], report["failed_index"], report["error"]["code"]),
                                 ("preflight", 1, "INVALID_ARGUMENT"))
                read.assert_not_called()
        self.assertEqual(bt.exchange_formats(format="OTHER")["error"]["code"], "INVALID_ARGUMENT")

    def test_fbx_bone_axes_and_scene_units(self):
        from BlenderTools._keyframe_values import _single
        grid = sampling(1, 20, .1, 24, 1, True)
        self.assertTrue(on_grid(_single(11.1), grid))
        self.assertFalse(on_grid(_single(11.11), grid))
        self.assertEqual(profile("FBX", step=.5)["options"]["bake_anim_step"], .5)
        p = profile("FBX", step=3, forward="-Y", up="Z")
        options = p["options"]
        self.assertEqual((p["extension"], p["units"], p["blockers"]), (".fbx", "APPLY_SCENE_UNITS", []))
        self.assertEqual((options["axis_forward"], options["axis_up"]), ("-Y", "Z"))
        self.assertEqual((options["primary_bone_axis"], options["secondary_bone_axis"]), ("Y", "X"))
        self.assertTrue(options["use_selection"] and options["apply_unit_scale"])
        self.assertFalse(options["add_leaf_bones"] or options["bake_anim_use_all_actions"])
        self.assertEqual((options["bake_anim_step"], options["bake_anim_simplify_factor"]), (3., 0.))

    def test_gltf_container_and_fixed_axes(self):
        for fmt, external, container in (("GLTF", True, "GLTF_SEPARATE"), ("GLB", False, "GLB")):
            p = profile(fmt, step=2)
            self.assertEqual((p["forward"], p["up"], p["units"], p["sidecars"]), ("-Z", "Y", "GLTF_METERS", external))
            self.assertEqual((p["options"]["export_format"], p["options"]["export_frame_step"]), (container, 2))
            self.assertFalse(p["options"]["export_optimize_animation_size"])
            self.assertEqual(profile(fmt, forward="Y", up="Z")["blockers"], ["GLTF_AXES_UNSUPPORTED"])

    def test_usd_signed_axis_identifiers_and_step(self):
        p = profile("USD", step=2)
        self.assertEqual((p["extension"], p["units"], p["blockers"]), (".usda", "STAGE_METERS", ["USD_STEP_UNSUPPORTED"]))
        self.assertFalse(p["options"]["convert_orientation"])
        p = profile("USD", animation=False, step=2, forward="-Z", up="-Y")
        self.assertFalse(p["blockers"] or p["options"]["export_animation"])
        self.assertTrue(p["options"]["convert_orientation"])
        self.assertEqual(p["options"]["export_global_forward_selection"], "NEGATIVE_Z")
        self.assertEqual(p["options"]["export_global_up_selection"], "NEGATIVE_Y")

    def test_fractional_rate_partial_final_step_and_disabled_animation(self):
        grid = sampling(-2, 9, 4, 30, 1.001, True)
        self.assertEqual((grid["count"], grid["last"], grid["end_on_grid"]), (3, 6, False))
        self.assertAlmostEqual(grid["fps_effective"], 30000/1001)
        self.assertAlmostEqual(grid["sample_hz"], 7500/1001)
        self.assertAlmostEqual(grid["duration_seconds"], 11*1001/30000)
        self.assertEqual([t for t in (-6, -2, 2, 2.5, 6, 9, 10) if on_grid(t, grid)], [-2, 2, 6])
        one = sampling(8, 8, 120, 30, 1, True)
        self.assertTrue(one["count"] == 1 and one["end_on_grid"] and on_grid(8, one))
        off = sampling(-2, 9, 1, 30, 1, False)
        self.assertEqual((off["count"], off["last"], off["sample_hz"], off["end_on_grid"]), (0, None, None, None))
        self.assertFalse(on_grid(-2, off))


def operator(fmt=None):
    op = Mock(side_effect=AssertionError("只读检查不可执行算子"))
    op.poll.return_value = True
    props = op.get_rna_type.return_value.properties = {}
    for name, value in (profile(fmt)["options"] if fmt else {}).items():
        if type(value) is str:
            choices = ("GLTF_SEPARATE", "GLB") if name == "export_format" else (value,)
            props[name] = NS(type="ENUM", enum_items=[NS(identifier=v) for v in choices])
        elif type(value) is bool:
            props[name] = NS(type="BOOLEAN")
        else:
            props[name] = NS(type="INT" if type(value) is int else "FLOAT", hard_min=0, hard_max=120)
    return op


class Bones(list):
    def __getitem__(self, name):
        return next(x for x in self if x.name == name)


class ExportReport(unittest.TestCase):
    def setUp(self):
        ops = self.ops = NS(export_scene=NS(fbx=operator("FBX"), gltf=operator("GLTF")),
                            import_scene=NS(fbx=operator(), gltf=operator()),
                            wm=NS(fbx_import=operator(), usd_import=operator(), usd_export=operator("USD")))
        root = NS(name="Base", parent=None)
        data = block("Rest", 11, users=1, is_editmode=False, pose_position="POSE",
                     bones=[root, NS(name="Child", parent=root)])
        rig = self.rig = instance("Rig", 1, data, selected=True)
        rig.type = "ARMATURE"
        rig.pose = NS(bones=Bones([NS(name="Base", path_from_id=lambda: 'pose.bones["Base"]', constraints=[])]))
        body = self.body = instance("Body", 2, geometry(12, 1), selected=True)
        body.parent = rig
        body.modifiers = [NS(type="ARMATURE", object=rig, show_viewport=True, show_render=True)]
        extra = self.extra = instance("Extra", 3)
        layer = self.layer = LayerObjects([extra, rig, body])
        layer.active = body
        for obj in layer:
            obj.matrix_world, obj.instance_type, obj.id_type = world(), "NONE", "OBJECT"
        render = NS(fps=30, fps_base=1.001, frame_map_old=1, frame_map_new=1)
        scene = self.scene = block("Scene", 101, objects=list(layer), render=render, frame_current=4, frame_subframe=.25,
                                   frame_start=1, frame_end=9, frame_step=1, use_preview_range=False,
                                   unit_settings=NS(system="METRIC", scale_length=1., length_unit="METERS"))
        self.context = NS(scene=scene, mode="OBJECT", view_layer=NS(name="View", objects=layer))
        host = NS(context=self.context, app=NS(background=True, version_string="5.1.2"), ops=ops)
        modules = patch.dict(sys.modules, {"bpy": host})
        modules.start()
        self.addCleanup(modules.stop)

    def plan(self, **options):
        result = bt.plan_export(**dict({"format": "GLB"}, **options))
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_four_profiles_without_operator_execution(self):
        result = bt.batch([dict(tool="exchange_formats"), dict(tool="plan_export", args={"format": "GLB"})])
        self.assertTrue(result["ok"], result)
        formats, plan = [row["data"] for row in result["results"]]
        self.assertEqual([row["format"] for row in formats["items"]], ["FBX", "GLTF", "GLB", "USD"])
        self.assertEqual([op["name"] for op in formats["items"][0]["importers"]], ["import_scene.fbx", "wm.fbx_import"])
        self.assertTrue(all(not row["blockers"] and row["exporter"]["poll"] for row in formats["items"]))
        self.assertNotIn("guard", plan)
        self.assertEqual(plan["status"], "CLEAR")
        for area in vars(self.ops).values():
            for op in vars(area).values():
                op.assert_not_called()

    def test_split_and_native_axes_are_independent_explicit_controls(self):
        for fmt in ("GLB", "GLTF"):
            default = self.plan(format=fmt)["profile"]["options"]
            self.assertTrue(default["export_yup"] and default["export_morph_animation"])
            self.assertFalse(default["export_anim_scene_split_object"])
            self.scene.unit_settings.scale_length = .01
            native = self.plan(format=fmt, gltf_native_axes=True)
            self.assertTrue({"VERIFY_PHYSICAL_SCALE", "GLTF_NATIVE_AXES"} <= set(native["warnings"]))
            self.assertFalse(native["profile"]["options"]["export_yup"])
            self.assertNotIn("SPLIT_OBJECT_ANIMATION", native["warnings"])
            split = self.plan(format=fmt, gltf_split_objects=True)
            self.assertTrue(split["profile"]["options"]["export_anim_scene_split_object"])
            self.assertIn("SPLIT_OBJECT_ANIMATION", split["warnings"])
            self.assertTrue(split["profile"]["options"]["export_yup"])
            wrong = self.plan(format=fmt, gltf_native_axes=True, axis_forward="-Z", axis_up="Y")
            self.assertIn("GLTF_AXES_UNSUPPORTED", wrong["blockers"])

    def test_shape_policy_rechecks_operator_for_entire_selection(self):
        self.assertNotIn("use_mesh_modifiers", self.plan(format="FBX")["profile"]["options"])
        self.body.data.shape_keys = NS(key_blocks=[1, 2])
        self.assertIn("EXPORT_OPTIONS", self.plan(format="FBX")["blockers"])
        self.ops.export_scene.fbx.get_rna_type.return_value.properties["use_mesh_modifiers"] = NS(type="BOOLEAN")
        report = self.plan(format="FBX", offset=1, limit=1)
        self.assertFalse(report["blockers"])
        self.assertIn("FBX_MODIFIERS_DISABLED", report["warnings"])
        self.assertFalse(report["profile"]["options"]["use_mesh_modifiers"])
        self.assertEqual(report["profile"]["options"]["path_mode"], "COPY")
        self.assertEqual(report["items"][0]["type"], "ARMATURE")

    def test_material_missing_on_another_page_blocks_selection(self):
        image = block("File", 45, source="FILE", packed_file=None, filepath="")
        tex = NS(type="TEX_IMAGE", name="Albedo", image=image)
        out = NS(type="OUTPUT_MATERIAL", is_active_output=True)
        link = NS(is_valid=True, is_muted=False, from_node=tex, to_node=out)
        mat = block("Mat", 46, node_tree=NS(nodes=[tex, out], links=[link]))
        self.body.material_slots = [NS(material=mat)]
        report = self.plan(offset=1, check_files=True)
        self.assertEqual(report["dependency_counts"]["missing_images"], 1)
        self.assertIn("MISSING_TEXTURE", report["blockers"])
        self.assertEqual(report["items"][0]["type"], "ARMATURE")
        self.assertEqual(self.plan()["items"][0]["textures"]["references"], 1)

    def test_texture_transfer_risks_follow_export_profile_and_hidden_rows(self):
        image = block("File", 45, source="FILE", packed_file=object(), filepath="//packed.png")
        tex = NS(type="TEX_IMAGE", name="Albedo", image=image)
        out = NS(type="OUTPUT_MATERIAL", is_active_output=True)
        edge = NS(is_valid=True, is_muted=False, from_node=tex, to_node=out)
        self.body.material_slots = [NS(material=block("Mat", 46, node_tree=NS(nodes=[tex, out], links=[edge])))]
        self.assertIn("FBX_PACKED_COPY_RISK", self.plan(format="FBX", offset=2)["warnings"])
        self.assertNotIn("FBX_PACKED_COPY_RISK", self.plan(format="GLB")["warnings"])
        image.source, image.filepath = "TILED", "//tex.<UDIM>.png"
        image.tiles = [NS(number=1001), NS(number=1011)]
        image.packed_files = [NS(tile_number=1001), NS(tile_number=1011)]
        for fmt in ("GLTF", "GLB", "FBX", "USD"):
            r = self.plan(format=fmt, offset=2)
            self.assertEqual(r["dependency_counts"]["tile_total"], 2)
            self.assertEqual("GLTF_TILE_UV_RISK" in r["warnings"], fmt in ("GLTF", "GLB"))
            self.assertEqual("FBX_TILE_COPY_RISK" in r["warnings"], fmt == "FBX")
            self.assertIn("CHECK_TILE_TRANSFER", r["warnings"])

    def test_readonly_entries_have_examples_and_paging(self):
        for name in ("material_dependencies", "plan_animation_export"):
            info = bt.help(name)
            self.assertTrue(info["read_only"] and info["batch"])
            self.assertFalse(info["writes_files"])
            self.assertEqual(info["limit"], [1, 100])
            self.assertNotIn(name, bt.PLANNERS)
            self.assertTrue(bt.batch([info["example"]])["ok"])

    def test_missing_operator_and_poll_failure(self):
        del self.ops.import_scene
        self.ops.export_scene.gltf.poll.return_value = False
        plan = self.plan()
        self.assertIn("EXPORT_CONTEXT", plan["blockers"])
        self.assertFalse(plan["profile"]["importers"][0]["registered"])
        self.ops.export_scene.gltf.poll.side_effect = RuntimeError("no context")
        self.assertTrue(self.plan()["profile"]["exporter"]["registered"])
        self.assertIn("EXPORT_CONTEXT", self.plan()["blockers"])
        self.ops.export_scene.gltf.get_rna_type.side_effect = RuntimeError("unregistered")
        self.assertIn("EXPORTER_UNAVAILABLE", self.plan()["blockers"])
        del self.ops.export_scene.gltf
        self.assertIn("EXPORTER_UNAVAILABLE", self.plan()["blockers"])

    def test_rna_type_changes_are_not_silently_coerced(self):
        props = self.ops.export_scene.fbx.get_rna_type.return_value.properties
        props["axis_up"].type = "INT"
        props["use_selection"].type = "FLOAT"
        props["bake_anim_step"].type = "STRING"
        report = bt.exchange_formats(format="FBX")["data"]["items"]
        self.assertEqual(len(report), 1)
        writer = report[0]["exporter"]
        self.assertEqual(set(writer["incompatible"]), {"axis_up", "use_selection", "bake_anim_step"})
        self.assertIn("EXPORT_OPTIONS", report[0]["blockers"])

    def test_dynamic_enums_missing_and_out_of_range_options(self):
        props = self.ops.export_scene.gltf.get_rna_type.return_value.properties
        props["export_format"].enum_items.clear()
        self.assertIn("DYNAMIC_ENUM", self.plan()["warnings"])
        props["export_animation_mode"].enum_items = [NS(identifier="ACTIONS")]
        props["export_frame_step"].hard_max = 1
        del props["export_skins"]
        plan = self.plan(sample_step=2)
        self.assertIn("EXPORT_OPTIONS", plan["blockers"])
        writer = plan["profile"]["exporter"]
        self.assertEqual(writer["missing"], ["export_skins"])
        self.assertEqual(writer["dynamic"], ["export_format"])
        self.assertEqual(set(writer["incompatible"]), {"export_frame_step", "export_animation_mode"})

    def test_pages_keep_full_scope_and_hidden_blockers(self):
        self.rig.data.pose_position = "REST"
        first = self.plan(limit=1)
        second = self.plan(limit=1, offset=1)
        self.assertEqual((first["total"], first["next_offset"], second["next_offset"]), (2, 1, None))
        self.assertEqual([p["items"][0]["name"] for p in (first, second)], ["Body", "Rig"])
        self.assertEqual(first["roots"][0]["uid"], 1)
        self.assertEqual(first["items"][0]["armatures"][0]["status"], "OK")
        self.assertIn("REST_DISPLAY", first["blockers"])
        for key in ("scope_id", "types", "roots", "blockers", "status"):
            self.assertEqual(first[key], second[key])
        self.assertNotIn("REST_DISPLAY", self.plan(animation=False)["blockers"])

    def test_hierarchy_exclusion_and_selection_are_separate(self):
        params = dict(scope="HIERARCHY", root_uid=1)
        self.assertEqual(self.plan(**params)["scope_id"], self.plan()["scope_id"])
        self.assertEqual(self.plan(scope="VIEW_LAYER")["missing_selection"], 1)
        self.extra.parent = self.body
        self.layer.remove(self.extra)
        p = self.plan(**params)
        self.assertIn("EXCLUDED_DESCENDANT", p["blockers"])
        self.assertEqual((p["total"], p["excluded_total"], p["missing_selection"]), (2, 1, 0))
        q = self.plan(scope="HIERARCHY", root_uid=3)
        self.assertEqual(q["extra_selection"], 2)
        self.assertTrue({"ROOT_NOT_IN_VIEW_LAYER", "EMPTY_SCOPE", "SELECTION_MISMATCH"} <= set(q["blockers"]))

    def test_binding_parent_and_root_outside_selection(self):
        self.rig.select_get = lambda **kw: False
        p = self.plan(root_bone="Base")
        self.assertTrue({"PARENT_OUTSIDE_SCOPE", "ARMATURE_OUTSIDE_SCOPE", "ROOT_BONE"} <= set(p["blockers"]))
        self.body.modifiers[0].object = None
        self.assertIn("INVALID_ARMATURE", self.plan()["blockers"])
        self.body.select_get = lambda **kw: False
        self.assertIn("EMPTY_SCOPE", self.plan()["blockers"])
        self.assertIs(self.layer.active, self.body)

    def test_ambiguous_root_requires_explicit_top_level_bone(self):
        self.rig.data.bones.append(NS(name="Other", parent=None))
        for name in (None, "Child", "Missing"):
            self.assertIn("ROOT_BONE", self.plan(root_bone=name)["blockers"])
        self.assertEqual(self.plan(root_bone="Base")["items"][1]["root_bone"], "Base")
        self.assertIn("MULTIPLE_ROOTS", self.plan(root_bone="Base")["warnings"])

    def test_scene_range_units_preview_and_retiming(self):
        self.scene.use_preview_range = True
        self.scene.render.frame_map_new = 2
        self.scene.frame_step = 2
        self.scene.unit_settings.scale_length = .01
        self.context.mode = "POSE"
        p = self.plan(start=2, end=9, sample_step=2)
        self.assertTrue({"TIME_REMAP", "SCENE_RANGE_MISMATCH", "OBJECT_MODE_REQUIRED"} <= set(p["blockers"]))
        self.assertTrue({"PREVIEW_RANGE", "SCENE_FRAME_STEP", "END_OFF_GRID", "CHECK_UNITS"} <= set(p["warnings"]))
        self.assertEqual((p["frame"], p["subframe"], p["units"]["scale_length"]), (4, .25, .01))
        self.assertEqual((self.scene.frame_current, self.scene.frame_subframe, self.context.mode), (4, .25, "POSE"))

    def test_implicit_instances_and_axis_ambiguity(self):
        self.body.instance_type = "COLLECTION"
        self.body.matrix_world[0][0] = -1.
        self.rig.matrix_world[1][1] = 1.5
        self.rig.hide_render = True
        self.rig.data.library = block("Linked", 56)
        self.rig.constraints = [object()]
        p = self.plan(axis_forward="Y", axis_up="Z")
        self.assertTrue({"INSTANCE_SCOPE", "GLTF_AXES_UNSUPPORTED"} <= set(p["blockers"]))
        self.assertTrue({"VISIBILITY", "LINKED_DATA", "CONSTRAINTS", "MIRRORED_TRANSFORM",
                         "NON_UNIFORM_TRANSFORM"} <= set(p["warnings"]))

    def test_raw_slot_only_and_sampling_risks_outside_page(self):
        def curve(bone, *times):
            return NS(data_path=f'pose.bones["{bone}"].location', array_index=0, mute=False, group=None,
                      modifiers=[], sampled_points=[], keyframe_points=[NS(co=NS(x=float(t))) for t in times])

        own, other = slot(-7, "OBRig"), slot(3, "OBExtra")
        action = Action("Move", 50, other, own)
        action.layers = [NS(name="Layer", strips=[NS(channelbags=[
            NS(slot_handle=3, fcurves=[curve("Base", -10, 30)]),
            NS(slot_handle=-7, fcurves=[curve("Base", 0, 1, 2.5, 5, 10), curve("Base2", 2, 9)])])])]
        ad = self.rig.animation_data = animation(action, own)
        ad.drivers, ad.nla_tracks = [object()], [object()]
        first = self.plan(sample_step=2, limit=1)
        self.assertEqual(first["channel_counts"], dict(root_keys=5, curves=2, keys=7, fractional=1,
                                                       off_grid=2, outside=2, tracks=1, drivers=1))
        self.assertTrue({"SHARED_ACTION_OR_SLOTS", "KEYS_OFF_GRID", "KEYS_OUTSIDE_RANGE",
                         "EVALUATED_ANIMATION"} <= set(first["warnings"]))
        row = self.plan(sample_step=2, offset=1)["items"][0]["animation"][0]
        self.assertEqual((row["slot"]["handle"], row["key_range"], row["examples"]), (-7, [0, 10], [2.5, 2]))
        self.assertIn("ANIMATION_DISABLED", self.plan(animation=False)["warnings"])

    def test_missing_shape_slot_is_not_filled_from_another_owner(self):
        data = self.body.data
        action = Action("Shape", 51, slot(6, "KEExpressions", "KEY"))
        data.id_type, data.animation_data = "MESH", animation()
        data.shape_keys = block("Keys", 52, id_type="KEY", key_blocks=[1, 2], animation_data=animation(action))
        p = self.plan()
        self.assertEqual([(r["owner_kind"], r["slot_status"]) for r in p["items"][0]["animation"]],
                         [("DATA", "NO_ACTION"), ("SHAPE_KEYS", "UNASSIGNED")])
        self.assertIn("UNASSIGNED_SLOT", p["warnings"])
        self.assertIsNone(data.shape_keys.animation_data.action_slot)

    def test_material_groups_and_shared_resources(self):
        class ID:
            def __init__(self, **props):
                vars(self).update(props)

        def image(i, source="FILE", packed=None):
            return ID(type="TEX_IMAGE", image=ID(name=str(i), session_uid=i, library=None,
                                                source=source, packed_file=packed))

        external = image(41)
        nested = ID(type="GROUP", node_tree=ID(nodes=[external, image(42, packed=object())]))
        nested.node_tree.nodes.append(nested)
        material = ID(node_tree=ID(nodes=[nested, image(43, source="GENERATED"), external]))
        self.body.material_slots = [NS(material=material), NS(material=material), NS(material=None)]
        self.body.data.users = 2
        self.body.data.shape_keys = NS(key_blocks=[1, 2])
        self.body.modifiers[0].show_render = False
        self.body.matrix_world = world(scale=2)
        p = self.plan()
        self.assertTrue({"CHECK_SHAPE_KEYS", "SHARED_DATA", "CHECK_MATERIALS", "MODIFIER_VISIBILITY",
                         "EXTERNAL_IMAGES", "OBJECT_SCALE"} <= set(p["warnings"]))
        self.assertEqual(p["items"][0]["materials"], dict(total=1, images=3, external=1,
                                                          examples=[dict(name="41", uid=41, library_uid=None)]))


if __name__ == "__main__":
    unittest.main()
