"""合成对象与修改器，检查只读栈查询的分页、身份、设置及预检。"""

import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

import BlenderTools as bt


class Stack(list):
    active = None


def block(name, uid, **attributes):
    return Record(name=name, session_uid=uid, library=None, override_library=None,
                  is_editable=True, **attributes)


def modifier(kind, uid, **settings):
    return Record(name=kind.title(), type=kind, persistent_uid=uid, show_viewport=True,
                  show_render=False, show_in_editmode=True, use_pin_to_last=False, **settings)


class ModifierTests(unittest.TestCase):
    def setUp(self):
        self.data = block("Form", 10, users=3, shape_keys=Record(key_blocks=["Basis", "Expand"]))
        self.cutter = block("Cutter", 3, type="EMPTY", data=None)
        self.cutter.library = block("Lib", 4)
        self.boolean = modifier(
            "BOOLEAN", 12, operand_type="OBJECT", operation="DIFFERENCE", solver="EXACT",
            object=self.cutter, collection=None, material_mode="INDEX", double_threshold=1e-6,
            use_self=False, use_hole_tolerant=False,
        )
        rig = modifier("ARMATURE", 13, object=block("Rig", 8), use_vertex_groups=True,
                       use_bone_envelopes=False, use_multi_modifier=False, use_deform_preserve_volume=True,
                       vertex_group="Mask", invert_vertex_group=True)
        self.stack = Stack([modifier("NODES", 11), self.boolean, rig])
        self.stack.active = self.boolean
        self.obj = block("Target", 1, type="MESH", mode="OBJECT", data=self.data,
                         modifiers=self.stack, vertex_groups=["Group"])
        self.other = block("Other", 2, type="MESH", mode="OBJECT", data=self.data,
                           modifiers=Stack(), vertex_groups=[])
        self.scene = Record(objects=[self.obj, self.cutter])
        self.layer = Record(objects=Record(active=self.obj))
        self.bpy = Record(context=Record(scene=self.scene, view_layer=self.layer, mode="OBJECT"),
                          data=Record(objects=[self.obj, self.other, self.cutter]))
        mocked = patch.dict(sys.modules, {"bpy": self.bpy})
        mocked.start()
        self.addCleanup(mocked.stop)

    def read(self, **kwargs):
        result = bt.modifiers(**kwargs)
        self.assertTrue(result["ok"], result)
        return result["data"]

    def test_stack_order_pagination_and_active_outside_page(self):
        first = self.read(limit=1)
        self.assertEqual((first["total"], first["active_index"], first["next_offset"]), (3, 1, 1))
        self.assertTrue(first["truncated"])
        self.assertEqual(first["items"], [{
            "index": 0, "type": "NODES", "name": "Nodes", "persistent_uid": 11,
            "show_viewport": True, "show_render": False, "show_in_editmode": True,
            "use_pin_to_last": False, "settings": None,
        }])
        second = self.read(offset=first["next_offset"], limit=2, fields=["index", "name"])
        self.assertEqual(second["items"], [{"index": 1, "name": "Boolean"},
                                           {"index": 2, "name": "Armature"}])
        self.assertIsNone(second["next_offset"])
        self.assertFalse(second["truncated"])
        self.assertEqual(self.read(offset=100)["items"], [])

    def test_owners_across_file_and_empty_stack(self):
        row = self.read(uid=1, name="Target")
        self.assertEqual((row["uid"], row["name"], row["data_uid"]), (1, "Target", 10))
        self.assertEqual((row["shared"], row["owner_total"], row["users"]), (True, 2, 3))
        self.assertEqual((row["vertex_groups"], row["shape_keys"]), (1, 2))
        self.assertEqual(bt.modifiers(uid=2)["error"]["code"], "NOT_FOUND")
        self.scene.objects.append(self.other)
        empty = self.read(uid=2)
        self.assertEqual((empty["items"], empty["total"], empty["active_index"]), ([], 0, None))
        self.bpy.data.objects.remove(self.obj)
        self.scene.objects.remove(self.obj)
        self.data.shape_keys = None
        self.data.users = 2
        one = self.read(name="Other")
        self.assertEqual((one["shared"], one["owner_total"], one["shape_keys"]), (False, 1, 0))

    def test_edit_mode_and_reference_summaries(self):
        self.bpy.context.mode = "EDIT_MESH"
        self.obj.mode = "EDIT"
        row = self.read()
        self.assertEqual(row["mode"], "EDIT")
        values = row["items"][1]["settings"]
        self.assertEqual(values["object"], {"name": "Cutter", "uid": 3, "library_uid": 4})
        self.assertIsNone(values["collection"])
        self.boolean.operand_type = "COLLECTION"
        self.boolean.object = None
        self.boolean.collection = block("Set", 7)
        values = self.read(fields=["settings"])["items"][1]["settings"]
        self.assertIsNone(values["object"])
        self.assertEqual(values["collection"], {"name": "Set", "uid": 7, "library_uid": None})
        self.assertEqual((values["operand_type"], values["operation"], values["solver"]),
                         ("COLLECTION", "DIFFERENCE", "EXACT"))
        self.assertIs(self.stack.active, self.boolean)
        self.assertEqual((self.bpy.context.mode, self.obj.mode), ("EDIT_MESH", "EDIT"))

    def test_only_requested_attributes_on_current_page(self):
        self.stack[0] = Record(type="ARRAY")
        self.stack[1] = Record(show_on_cage=False, is_active=True, is_override_data=False,
                               show_expanded=True)
        self.stack.active = self.stack[1]
        self.assertEqual(self.read(offset=1, limit=1, fields=list(vars(self.stack[1])))["items"],
                         [vars(self.stack[1])])
        row, = self.read(offset=2, fields=["settings"])["items"]
        self.assertEqual(row["settings"]["object"], {"name": "Rig", "uid": 8, "library_uid": None})
        self.assertTrue(row["settings"]["use_deform_preserve_volume"])
        self.assertEqual(row["settings"]["vertex_group"], "Mask")

    def test_configuration_and_vector_conversion(self):
        self.stack[:] = [
            modifier("ARRAY", 1, fit_type="FIXED_COUNT", count=3, fit_length=2.0, curve=None,
                     use_relative_offset=True, relative_offset_displace=(1.0, 0.0, 0.0),
                     use_constant_offset=False, constant_offset_displace=(0.0, 0.0, 0.0),
                     use_object_offset=False, offset_object=None, use_merge_vertices=False,
                     merge_threshold=0.01, use_merge_vertices_cap=False, start_cap=self.cutter,
                     end_cap=None, offset_u=0.0, offset_v=0.0),
            modifier("BEVEL", 2, affect="EDGES", offset_type="OFFSET", width=0.2, width_pct=1.0,
                     segments=4, profile_type="SUPERELLIPSE", profile=0.5, limit_method="ANGLE",
                     angle_limit=0.5, edge_weight="bevel_weight_edge", vertex_group="", invert_vertex_group=False,
                     use_clamp_overlap=True, harden_normals=False, material=-1, mark_seam=True,
                     mark_sharp=False),
            modifier("SOLIDIFY", 3, solidify_mode="EXTRUDE", thickness=0.1, offset=-1.0,
                     use_rim=True, use_rim_only=False, use_even_offset=False, use_flip_normals=False,
                     vertex_group="", invert_vertex_group=False, thickness_vertex_group=0.0,
                     material_offset=0, material_offset_rim=0, nonmanifold_thickness_mode="FIXED",
                     nonmanifold_boundary_mode="NONE"),
            modifier("MIRROR", 4, use_axis=(True, False, False), use_bisect_axis=(True, False, False),
                     use_bisect_flip_axis=(False,) * 3, bisect_threshold=0.01, mirror_object=self.cutter,
                     use_clip=True, use_mirror_merge=True, merge_threshold=0.01,
                     use_mirror_vertex_groups=True, use_mirror_u=False, use_mirror_v=True),
            modifier("SUBSURF", 5, subdivision_type="SIMPLE", levels=1, render_levels=2, quality=3,
                     uv_smooth="NONE", boundary_smooth="ALL", use_creases=False, use_limit_surface=True,
                     use_custom_normals=False, show_only_control_edges=True, use_adaptive_subdivision=False),
        ]
        self.stack.active = None
        array, bevel, solidify, mirror, subsurf = [r["settings"] for r in self.read()["items"]]
        self.assertEqual((array["count"], array["relative_offset_displace"]), (3, [1.0, 0.0, 0.0]))
        self.assertEqual(array["start_cap"]["uid"], 3)
        self.assertEqual((bevel["width"], bevel["segments"], solidify["thickness"]), (0.2, 4, 0.1))
        self.assertEqual(bevel["edge_weight"], "bevel_weight_edge")
        self.assertEqual(mirror["use_axis"], [True, False, False])
        self.assertEqual(mirror["mirror_object"], array["start_cap"])
        self.assertEqual((subsurf["levels"], subsurf["render_levels"]), (1, 2))

    def test_invalid_options_before_host_and_identity_errors(self):
        with patch("BlenderTools._modifiers._host") as host:
            for args in ({"uid": True}, {"name": " "}, {"limit": 101}, {"offset": -1},
                         {"fields": ["users"]}, {"fields": ["name", "name"]}):
                with self.subTest(args=args):
                    self.assertEqual(bt.call("modifiers", **args)["error"]["code"], "INVALID_ARGUMENT")
            host.assert_not_called()
        self.assertEqual(bt.modifiers(uid=3)["error"]["code"], "NOT_MESH")
        self.assertEqual(bt.modifiers(name="Other", uid=1)["error"]["code"], "IDENTITY_MISMATCH")
        self.layer.objects.active = None
        self.assertEqual(bt.modifiers()["error"]["code"], "NO_ACTIVE")

    def test_timeout_during_stack_walk(self):
        class SlowStack(Stack):
            def __iter__(self):
                clock.return_value = 2.0
                yield self[0]
                raise AssertionError("超过时限后仍在读取下一项")

        self.obj.modifiers = SlowStack(self.stack)
        with patch("BlenderTools._core.monotonic", return_value=0.0) as clock:
            self.assertEqual(bt.modifiers(timeout=1)["error"]["code"], "TIMEOUT")
