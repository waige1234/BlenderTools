"""不依赖 bpy 的材质归属、实例展开和插口图测试。"""

import json
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools._shader_graph import Graph


def block(uid, **kwargs):
    return NS(session_uid=uid, name=str(uid), library=None, override_library=None,
              is_editable=True, users=1, is_missing=False, **kwargs)


def node(name, kind, inputs=(), outputs=(), **kw):
    n = NS(name=name, type=kind, mute=False, label="", internal_links=[], **kw)
    def pins(ids, side):
        return [NS(name="Color", identifier=i, is_output=side, node=n, is_linked=False,
                   enabled=True, is_unavailable=False, bl_idname="NodeSocketColor", type="RGBA") for i in ids]
    n.inputs, n.outputs = pins(inputs, False), pins(outputs, True)
    return n


def output(target="ALL"):
    return node(target, "OUTPUT_MATERIAL", ["surface"], is_active_output=True, target=target)


def wire(a, b, *, valid=True, mute=False):
    a.is_linked = b.is_linked = True
    return NS(from_socket=a, to_socket=b, is_valid=valid, is_muted=mute)


def tree(uid, nodes, links=()):
    return block(uid, nodes=nodes, links=list(links), bl_idname="ShaderNodeTree")


class Queries(unittest.TestCase):
    def setUp(self):
        self.a = node("A", "RGB", outputs=["color"])
        self.b = node("B", "RGB", outputs=["color"])
        self.out = output()
        self.tree = tree(11, [self.a, self.b, self.out])
        self.mat = block(12, node_tree=self.tree)
        self.file = NS(materials=[self.mat], objects=[], node_groups=[])
        self.scene = NS(objects=[])
        self.layer = NS(objects=[])
        host = NS(data=self.file, context=NS(scene=self.scene, view_layer=self.layer))
        mock = patch.dict(sys.modules, bpy=host)
        mock.start()
        self.addCleanup(mock.stop)

    def slots(self):
        mesh = block(15, materials=[self.mat, None], polygons=[NS(material_index=i) for i in (0, 0, 1, 2)],
                     is_editmode=False)
        def obj(uid, link, first):
            return block(uid, type="MESH", data=mesh, active_material_index=0,
                         material_slots=[NS(link=link, material=first), NS(link="OBJECT", material=self.mat)])
        a, b = obj(1, "DATA", self.mat), obj(2, "OBJECT", None)
        self.file.objects = [b, a]
        self.scene.objects = self.layer.objects = [a]
        return mesh

    def get(self, name, **kw):
        r = bt.call(name, **kw)
        self.assertTrue(r["ok"], r)
        json.dumps(r, allow_nan=False)
        return r["data"]

    def test_slot_owner_and_edit_scope(self):
        mesh = self.slots()
        rows = self.get("material_slots", object_uid=1)
        self.assertEqual([s["owner"]["uid"] for s in rows["items"]], [15, 1])
        self.assertEqual([s["faces"] for s in rows["items"]], [2, 1])
        self.assertEqual(rows["faces_without_slot"], 1)
        mesh.is_editmode = True
        self.assertIsNone(self.get("material_slots", object_uid=1)["items"][0]["faces"])
        self.assertEqual(bt.material_slots(object_uid=2)["error"]["code"], "NOT_FOUND")

    def test_file_users_and_empty_override(self):
        self.slots()
        r = self.get("material_users", material_uid=12)
        self.assertEqual([r[k] for k in ("total", "effective_objects", "effective_slots", "data_slots", "overridden")],
                         [4, 2, 3, 1, 1])
        page = self.get("material_users", material_uid=12, offset=2, limit=1)
        self.assertEqual(page["next_offset"], 3)
        self.assertEqual(page["items"], r["items"][2:3])
        row, = page["items"]
        self.assertIsNone(row["material"])
        self.assertTrue(row["backing"])
        self.assertFalse(row["effective"] or row["in_scene"] or row["in_view_layer"])

    def test_preflight(self):
        for tool, args in (("material_slots", dict(object_uid=False)),
                           ("material_users", dict(material_uid=1, offset=-1)),
                           ("shader_instances", dict(group_uid=1, max_depth=33)),
                           ("shader_nodes", dict(material_uid=1, check_files=1)),
                           ("shader_nodes", dict(material_uid=1, target="WORKBENCH")),
                           ("shader_nodes", dict(material_uid=1, limit=True)),
                           ("shader_sockets", dict(material_uid=1, node="A", direction="BAD")),
                           ("shader_sockets", dict(material_uid=1, node="A", path="a")),
                           ("shader_sockets", dict(material_uid=1, node="A", identifier=""))):
            r = bt.batch([dict(tool="scene"), dict(tool=tool, args=args)])
            self.assertEqual((r["phase"], r["completed"], r["error"]["code"]),
                             ("preflight", 0, "INVALID_ARGUMENT"))

    def test_null_tree_and_stale_path(self):
        self.mat.node_tree = None
        r = self.get("shader_nodes", material_uid=12)
        self.assertEqual(r["total"], 0)
        self.assertFalse(r["graph"]["complete"])
        self.assertEqual(bt.shader_sockets(material_uid=12, path=["x"], node="A")["error"]["code"], "NOT_FOUND")
        self.assertEqual(bt.material_users(material_uid=1)["error"]["code"], "NOT_FOUND")

    def test_engine_target_and_inactive_node(self):
        cycles = output("CYCLES")
        self.tree.nodes.append(cycles)
        self.tree.links.extend([wire(self.a.outputs[0], self.out.inputs[0]),
                                wire(self.b.outputs[0], cycles.inputs[0])])
        for target, name in (("CYCLES", "B"), ("EEVEE", "A"), ("ALL", "A")):
            r = self.get("shader_nodes", material_uid=12, node_type="RGB", target=target)
            self.assertEqual([v["name"] for v in r["items"] if v["connection"] == "OUTPUT"], [name])
        cycles.is_active_output = False
        self.assertEqual(self.get("shader_nodes", material_uid=12)["graph"]["output"], "ALL")

    def test_invalid_muted_and_disabled_link(self):
        for expected in ("INVALID", "MUTED", "DISABLED"):
            self.a.outputs[0].enabled = expected != "DISABLED"
            self.tree.links = [wire(self.a.outputs[0], self.out.inputs[0], valid=expected != "INVALID",
                                    mute=expected == "MUTED")]
            row, = self.get("shader_sockets", material_uid=12, node="A")["items"]
            self.assertEqual((row["state"], row["connection"]), (expected, "UNUSED"))

    def test_bypass_ignores_non_routed_input(self):
        mix = node("M", "MIX", ["a", "b"], ["out"])
        self.tree.nodes.append(mix)
        self.tree.links.extend([wire(self.a.outputs[0], mix.inputs[0]), wire(self.b.outputs[0], mix.inputs[1]),
                                wire(mix.outputs[0], self.out.inputs[0])])
        def states():
            return [s["connection"] for s in self.get("shader_nodes", material_uid=12, node_type="RGB")["items"]]
        self.assertEqual(states(), ["POSSIBLE", "POSSIBLE"])
        mix.mute = True
        mix.internal_links = [wire(mix.inputs[1], mix.outputs[0])]
        self.assertEqual(states(), ["UNUSED", "OUTPUT"])

    def group(self):
        # 内外次序不同且名称相同，只能按 identifier 穿过边界。
        out = node("Output", "GROUP_OUTPUT", ["Y", "X"], is_active_output=True)
        incoming = node("Input", "GROUP_INPUT", outputs=["v"])
        group = tree(13, [incoming, out], [wire(incoming.outputs[0], out.inputs[0])])
        left, right = [node(n, "GROUP", ["v"], ["X", "Y"], node_tree=group) for n in ("left", "right")]
        self.tree.nodes.extend([left, right])
        self.tree.links.extend([wire(self.a.outputs[0], left.inputs[0]), wire(self.b.outputs[0], right.inputs[0]),
                                wire(right.outputs[1], self.out.inputs[0])])
        self.file.node_groups.append(group)
        return group, left, right

    def test_group_instance_paths_and_socket_identifiers(self):
        group, left, right = self.group()
        page = self.get("shader_instances", group_uid=13, limit=1)
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        self.assertEqual(page["items"][0]["path"], ["left"])
        r = self.get("shader_nodes", material_uid=12, node_type="RGB")
        self.assertEqual([v["connection"] for v in r["items"]], ["UNUSED", "OUTPUT"])
        for name, state in (("right", "OUTPUT"), ("left", "UNUSED")):
            r = self.get("shader_sockets", material_uid=12, node="Output", path=[name], identifier="Y")
            self.assertEqual((r["sockets"], r["total"]), (1, 2))
            self.assertTrue(all(s["connection"] == state for s in r["items"]))
            edge, = [s for s in r["items"] if s["kind"] == "INTERFACE"]
            self.assertEqual((edge["peer"]["node"], edge["peer"]["identifier"]), (name, "Y"))

    def test_missing_cycle_and_depth(self):
        group, left, right = self.group()
        shallow = self.get("shader_nodes", material_uid=12, max_depth=0)
        self.assertIn("DEPTH_LIMIT", shallow["graph"]["warnings"])
        self.assertEqual(shallow["items"][1]["connection"], "UNKNOWN")
        left.node_tree = None
        right.node_tree = self.tree
        r = self.get("shader_nodes", material_uid=12)
        for key in ("MISSING_NODE_GROUP", "GROUP_CYCLE"):
            self.assertIn(key, r["graph"]["warnings"])

    def test_ambiguous_interface(self):
        group, left, right = self.group()
        right.outputs[0].identifier = "Y"
        r = self.get("shader_nodes", material_uid=12)
        self.assertIn("INTERFACE_MISMATCH", r["graph"]["warnings"])
        self.assertEqual(r["items"][1]["connection"], "UNKNOWN")

    def test_empty_and_unlinked_socket_page(self):
        r = self.get("shader_sockets", material_uid=12, node="A", direction="INPUT")
        self.assertEqual((r["total"], r["items"]), (0, []))
        r = self.get("shader_sockets", material_uid=12, node="A", direction="OUTPUT")
        self.assertIsNone(r["items"][0]["peer"])

    def test_group_output_missing(self):
        group, *_ = self.group()
        group.nodes[1].is_active_output = False
        self.assertIn("GROUP_OUTPUT_UNRESOLVED", Graph(self.tree, 1, "ALL").warnings)
