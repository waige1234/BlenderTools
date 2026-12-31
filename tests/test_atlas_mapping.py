"""离线验证静态与当前帧贴图映射。重用材质查询的组实例和链接样例。"""

import json
from math import pi
from types import SimpleNamespace as NS
import unittest

from BlenderTools._atlas_mapping import trace_mask, trace_texture, validate_texture
from BlenderTools._core import QueryError
from test_material_queries import block, node, tree, wire


def vector(*args, **kw):
    item = node(*args, **kw)
    for socket in item.inputs + item.outputs:
        socket.type = "VECTOR"
        socket.bl_idname = "NodeSocketVector"
    return item


def mapping(name, location=(0., 0., 0.), rotation=(0., 0., 0.), scale=(1., 1., 1.)):
    item = vector(name, "MAPPING", ["Vector", "Location", "Rotation", "Scale"], ["Vector"],
                  vector_type="POINT")
    for socket, value in zip(item.inputs[1:], (location, rotation, scale)):
        socket.default_value = value
    return item


class AtlasMapping(unittest.TestCase):
    def setUp(self):
        self.image = block(100, source="GENERATED", has_data=True, size=[128, 64])
        self.tex = vector("Atlas", "TEX_IMAGE", ["Vector"], ["Color"], image=self.image,
                          interpolation="Linear", extension="REPEAT", projection="FLAT")
        self.uv = vector("Input", "UVMAP", outputs=["UV"], uv_map="Other", from_instancer=False)
        self.root = tree(101, [self.tex, self.uv])
        self.material = block(102, node_tree=self.root)
        self.layers = [NS(name="Other", active_render=False), NS(name="Paint", active_render=True)]
        self.owner = NS(data=NS(uv_layers=self.layers, materials=[None]),
                        material_slots=[NS(link="OBJECT", material=self.material)])
        self.texture = dict(slot=0, node="Atlas")

    def read(self, layer="Paint", size=(128, 64)):
        data = trace_texture(self.owner, validate_texture(self.texture), layer, size)
        json.dumps(data, allow_nan=False)
        return data

    def error(self, code, *args, **kw):
        with self.assertRaises(QueryError) as caught:
            self.read(*args, **kw)
        self.assertEqual(caught.exception.code, code)

    def chain(self, *items):
        self.root.nodes.extend(items)
        nodes = (self.uv, *items, self.tex)
        self.root.links = [wire(a.outputs[0], b.inputs[0]) for a, b in zip(nodes, nodes[1:])]

    def test_strict_preflight_and_frozen_path(self):
        for bad in (None, [], {}, {"node": "Atlas"}, {"slot": 0}, dict(self.texture, uid=1),
                    dict(self.texture, slot=True), dict(self.texture, slot=-1), dict(self.texture, slot=2.),
                    dict(self.texture, node=""), dict(self.texture, path="Map"),
                    dict(self.texture, dynamic=1), dict(self.texture, dynamic=None),
                    dict(self.texture, path=["\0"]), dict(self.texture, path=["g"]*33)):
            with self.subTest(bad=bad), self.assertRaises(QueryError) as caught:
                validate_texture(bad)
            self.assertEqual(caught.exception.code, "INVALID_ARGUMENT")
        self.texture["path"] = ["Left"]
        spec = validate_texture(self.texture)
        self.texture["slot"] = 1
        self.texture["path"].append("Deep")
        self.assertEqual((spec.slot, spec.node, spec.path), (0, "Atlas", ("Left",)))

    def test_unlinked_image_uses_render_active_uv_and_effective_slot(self):
        for extension in ("REPEAT", "MIRROR", "EXTEND", "CLIP"):
            self.tex.extension = extension
            row = self.read()
            self.assertEqual(row["matrix"], [[1., 0., 0.], [0., 1., 0.]])
            self.assertEqual((row["image"]["uid"], row["material"]["uid"], row["link"]), (100, 102, "OBJECT"))
            self.assertEqual((row["extension"], row["interpolation"]), (extension, "Linear"))
            self.assertEqual(row["steps"][0]["type"], "ACTIVE_RENDER_UV")
        self.error("UV_LAYER_MISMATCH", "Other")
        self.layers[0].active_render = True
        self.error("UV_LAYER_MISMATCH")

    def test_active_uv_sources_and_instancer_rejection(self):
        self.chain()
        self.error("UV_LAYER_MISMATCH")
        self.assertEqual(self.read("Other")["steps"][0]["layer"], "Other")
        self.uv.uv_map = ""
        self.assertEqual(self.read()["layer"], "Paint")
        self.uv.type = "TEX_COORD"
        self.assertEqual(self.read()["steps"][0]["identifier"], "UV")
        self.uv.from_instancer = True
        self.error("UNSUPPORTED_MAPPING")
        self.uv.from_instancer = False
        self.uv.outputs[0].identifier = "Object"
        self.error("UNSUPPORTED_MAPPING")

    def test_original_identity_with_evaluated_mapping(self):
        self.material.session_uid = self.image.session_uid = 0
        self.material.is_evaluated = self.image.is_evaluated = True
        self.material.original = block(301)
        self.material.original.library = block(303)
        self.image.original = block(302)
        self.chain(mapping("Evaluated", (1, 2, 3)))
        row = self.read("Other")
        self.assertEqual(row["material"], dict(name="301", uid=301, library_uid=303))
        self.assertEqual((row["image"]["uid"], row["image"]["name"]), (302, "302"))
        self.assertEqual(row["matrix"], [[1., 0., 1.], [0., 1., 2.]])

    def test_reject_unverifiable_identity(self):
        for item in (self.material, self.image):
            item.is_evaluated = True
            for invalid in (None, block(0), block(401, is_evaluated=True)):
                item.original = invalid
                self.error("EVALUATION_UNAVAILABLE")
            item.original = block(402)
            item.original.is_missing = True
            self.error("EVALUATION_UNAVAILABLE")
            item.original.is_missing = False

    def test_point_order_and_negative_scale(self):
        self.chain(mapping("Map", (5, 9, 0), (0, 0, pi/2), (2, -3, 1)))
        row = self.read("Other")
        self.assertEqual([s["type"] for s in row["steps"]], ["UVMAP", "MAPPING", "TEX_IMAGE"])
        for r, expected in zip(row["matrix"], ((0, 3, 5), (2, 0, 9))):
            for x, y in zip(r, expected):
                self.assertAlmostEqual(x, y)

    def test_chained_points_keep_depth(self):
        first = mapping("A", (0, 0, 3), (pi/2, 0, 0))
        second = mapping("B", (2, 4, 1), (0, pi/2, 0), (1, 1, 2))
        self.chain(first, vector("Redirect", "REROUTE", ["i"], ["o"]), second)
        # A sends (u,v,0) to (u,0,v+3). B sends that to (2v+8,4,1-u).
        matrix = self.read("Other")["matrix"]
        for result, target in zip(matrix, ((0, 2, 8), (0, 0, 4))):
            for x, y in zip(result, target):
                self.assertAlmostEqual(x, y)

    def test_instance_path_and_identifiers_cross_both_group_boundaries(self):
        # 同一组通过两个实例使用。插口显示名完全相同，仅 identifier 不同。
        inp = vector("Group Input", "GROUP_INPUT", outputs=["A", "B"])
        out = vector("Group Output", "GROUP_OUTPUT", ["C"], is_active_output=True)
        group = tree(200, [inp, out], [wire(inp.outputs[1], out.inputs[0])])
        left, right = [vector(key, "GROUP", ["A", "B"], ["C"], node_tree=group) for key in ("L", "R")]
        a, b = mapping("First", (1, 2, 0)), mapping("Second", (3, 4, 0))
        self.root.nodes.extend((left, right, a, b))
        self.root.links = [wire(self.uv.outputs[0], m.inputs[0]) for m in (a, b)]
        self.root.links.extend([wire(a.outputs[0], left.inputs[1]), wire(b.outputs[0], right.inputs[1]),
                                wire(right.outputs[0], self.tex.inputs[0])])
        self.assertEqual(self.read("Other")["matrix"], [[1, 0, 3], [0, 1, 4]])
        group.nodes.append(self.tex)
        group.links.append(wire(inp.outputs[1], self.tex.inputs[0]))
        self.root.nodes = [n for n in self.root.nodes if n is not self.tex]
        self.root.links.pop()
        for name, expected in (("L", 1), ("R", 3)):
            self.texture["path"] = [name]
            row = self.read("Other")
            self.assertEqual(row["matrix"][0][2], expected)
            self.assertEqual(row["path"], [name])
        right.mute = True
        self.error("UNSUPPORTED_MAPPING", "Other")

    def test_dynamic_transform_parameters_and_animation(self):
        m = mapping("Transform")
        self.chain(m)
        self.root.links.append(wire(self.uv.outputs[0], m.inputs[2]))
        self.error("DYNAMIC_MAPPING", "Other")
        self.root.links[-1].is_muted = True
        m.inputs[2].is_linked = False
        self.error("DYNAMIC_MAPPING", "Other")
        self.root.links.pop()
        self.root.animation_data = NS(action=None, drivers=[object()], nla_tracks=[])
        self.error("DYNAMIC_MAPPING", "Other")
        self.root.original = NS(name="Original", animation_data=self.root.animation_data)
        self.root.animation_data = None
        self.error("DYNAMIC_MAPPING", "Other")

    def animated_material(self):
        self.material.is_evaluated = True
        self.material.original = block(301, node_tree=tree(302, []))
        self.root.is_evaluated = True
        self.root.original = self.material.original.node_tree
        self.texture["dynamic"] = True
        return self.material.original.node_tree

    def test_evaluated_values_only_and_fresh_animation_readback(self):
        original = self.animated_material()
        original.animation_data = NS(action=object(), drivers=[], nla_tracks=[object()])
        original.nodes.append(mapping("Map", location=(10., 10., 0.)))
        m = mapping("Map", location=(1., 2., 3.))
        self.chain(m)
        self.texture["dynamic"] = False
        self.error("DYNAMIC_MAPPING", "Other")
        self.texture["dynamic"] = True
        data = self.read("Other")
        self.assertTrue(data["dynamic"])
        self.assertEqual(data["material"]["uid"], 301)
        self.assertEqual(data["animation"], [dict(owner="NODE_TREE", path=[], action=True,
                                                 drivers=0, nla_tracks=1)])
        self.assertEqual(data["matrix"], [[1, 0, 1], [0, 1, 2]])
        m.inputs[3].default_value = (5., .5, 1.)
        self.assertEqual(self.read("Other")["matrix"], [[5, 0, 1], [0, .5, 2]])
        self.assertEqual(data["matrix"], [[1, 0, 1], [0, 1, 2]])
        self.root.links.append(wire(self.uv.outputs[0], m.inputs[2]))
        self.error("DYNAMIC_MAPPING", "Other")

    def test_invalid_driver_and_unverified_animation(self):
        self.texture["dynamic"] = True
        self.error("EVALUATION_UNAVAILABLE")
        original = self.animated_material()
        valid = NS(mute=False, is_valid=True, driver=NS(is_valid=True))
        original.animation_data = NS(action=None, drivers=[valid], nla_tracks=[])
        self.assertEqual(self.read()["animation"][0]["drivers"], 1)
        valid.driver.is_valid = False
        self.error("DYNAMIC_MAPPING")
        valid.mute = True
        self.assertTrue(self.read()["dynamic"])
        self.material.node_tree = original
        original.nodes.append(self.tex)
        self.error("EVALUATION_UNAVAILABLE")

    def test_animated_group_path_and_mask_original(self):
        self.animated_material()
        m = mapping("Pan", location=(.125, -.5, 0))
        child = self.root
        self.chain(m)
        child.animation_data = NS(action=object(), drivers=[], nla_tracks=[])
        self.material.node_tree = tree(401, [vector("Instance", "GROUP", node_tree=child)])
        self.material.node_tree.original = self.material.original.node_tree
        self.material.node_tree.is_evaluated = True
        child.is_evaluated = False
        self.texture["path"] = ["Instance"]
        self.error("EVALUATION_UNAVAILABLE", "Other")
        child.is_evaluated = True
        child.original = tree(402, [])
        self.image.original = block(403)
        self.image.is_evaluated = True
        row, image = trace_mask(self.owner, validate_texture(self.texture), "Other")
        self.assertIs(image, self.image.original)
        self.assertEqual(row, self.read("Other"))
        self.assertEqual(row["animation"], [dict(owner="NODE_TREE", path=["Instance"], action=True,
                                                drivers=0, nla_tracks=0)])
        self.assertEqual(row["matrix"], [[1, 0, .125], [0, 1, -.5]])
        self.image.animation_data = child.animation_data
        self.error("DYNAMIC_MAPPING", "Other")

    def test_no_implicit_vector_conversion_or_cycle(self):
        m = mapping("Transform")
        self.chain(m)
        m.vector_type = "NORMAL"
        self.error("UNSUPPORTED_MAPPING", "Other")
        m.vector_type = "POINT"
        self.uv.outputs[0].type = "VALUE"
        self.error("UNSUPPORTED_MAPPING", "Other")
        self.root.links[0] = wire(m.outputs[0], m.inputs[0])
        self.error("UNSUPPORTED_MAPPING", "Other")

    def test_missing_slot_or_node(self):
        for key, bad in (("slot", 1), ("path", ["Missing"]), ("node", "Unknown")):
            self.texture = {"slot": 0, "node": "Atlas", key: bad}
            self.error("NOT_FOUND")
        self.texture = dict(slot=0, node="Atlas")
        self.owner.material_slots[0].material = None
        self.error("NOT_FOUND")

    def test_unavailable_size_projection_and_image_source(self):
        self.error("IMAGE_SIZE_MISMATCH", size=(64, 128))
        self.tex.projection = "BOX"
        self.error("UNSUPPORTED_MAPPING")
        self.tex.projection = "FLAT"
        self.image.source = "TILED"
        self.error("IMAGE_UNAVAILABLE")
        self.image.source = "FILE"
        self.image.has_data = False
        del self.image.size
        self.error("IMAGE_UNAVAILABLE")

    def test_muted_invalid_and_ambiguous_links(self):
        self.chain()
        self.root.links[0].is_muted = True
        self.error("UNSUPPORTED_MAPPING", "Other")
        self.tex.inputs[0].is_linked = False
        self.error("UNSUPPORTED_MAPPING")
        self.tex.inputs[0].is_linked = True
        self.root.links[0].is_muted = False
        self.root.links[0].is_valid = False
        self.error("UNSUPPORTED_MAPPING", "Other")
        self.root.links[0].is_valid = True
        self.root.links.append(wire(self.uv.outputs[0], self.tex.inputs[0]))
        self.error("UNSUPPORTED_MAPPING", "Other")

    def test_nonfinite_parameter(self):
        self.chain(mapping("Transform", scale=(1, float("nan"), 1)))
        self.error("UNSUPPORTED_MAPPING", "Other")

    def test_two_levels_of_group_inputs(self):
        inside = vector("Input", "GROUP_INPUT", outputs=["Coordinates"])
        child = tree(201, [inside, self.tex], [wire(inside.outputs[0], self.tex.inputs[0])])
        inner = vector("Nested", "GROUP", ["Coordinates"], node_tree=child)
        outside = vector("Input", "GROUP_INPUT", outputs=["Source"])
        parent = tree(202, [outside, inner], [wire(outside.outputs[0], inner.inputs[0])])
        outer = vector("Outer", "GROUP", ["Source"], node_tree=parent)
        self.root.nodes = [outer, self.uv]
        self.root.links = [wire(self.uv.outputs[0], outer.inputs[0])]
        self.texture["path"] = ["Outer", "Nested"]
        result = self.read("Other")
        self.assertEqual([s["path"] for s in result["steps"]],
                         [[], ["Outer"], ["Outer", "Nested"], ["Outer", "Nested"]])
        self.root.links.clear()
        self.error("UNSUPPORTED_MAPPING", "Other")

    def test_group_output_must_be_unique_and_active(self):
        outs = [vector(name, "GROUP_OUTPUT", ["Vector"], is_active_output=True)
                for name in ("A", "B")]
        child = tree(203, [self.uv, *outs], [wire(self.uv.outputs[0], n.inputs[0]) for n in outs])
        group = vector("Coordinates", "GROUP", outputs=["Vector"], node_tree=child)
        self.root.nodes = [group, self.tex]
        self.root.links = [wire(group.outputs[0], self.tex.inputs[0])]
        self.error("UNSUPPORTED_MAPPING", "Other")
        outs[1].is_active_output = False
        self.assertEqual(self.read("Other")["layer"], "Other")
        outs[0].is_active_output = False
        self.error("UNSUPPORTED_MAPPING", "Other")
