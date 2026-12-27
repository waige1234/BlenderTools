"""导出材质依赖的离线边界，不构造 Blender 宿主或访问真实贴图。"""

import json
import os
from stat import S_IFDIR, S_IFREG
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from BlenderTools._core import QueryError, time_budget
from BlenderTools._exchange_materials import material_dependencies, material_report
from test_queries import block, geometry, instance


def image(uid, path=None, source="FILE", packed=False):
    return block(f"Image{uid}", uid, filepath=path if path is not None else f"//tex/{uid}.png",
                 source=source, packed_file=object() if packed else None, packed_files=[],
                 colorspace_settings=NS(name="sRGB"), alpha_mode="STRAIGHT", is_dirty=False)


def tex(value, name="Color"):
    return NS(type="TEX_IMAGE", name=name, image=value)


def output(active=True):
    return NS(type="OUTPUT_MATERIAL", is_active_output=active)


def link(node, dest, muted=False, valid=True):
    return NS(from_node=node, to_node=dest, is_muted=muted, is_valid=valid)


def tree(nodes, links, name="Tree"):
    return NS(name=name, nodes=nodes, links=links)


def slot(uid, graph, link="DATA"):
    return NS(material=block(f"Mat{uid}", uid, node_tree=graph), link=link)


class Materials(unittest.TestCase):
    def setUp(self):
        self.obj = instance("Body", 2, geometry(12, 1))
        self.host = NS(data=NS(filepath="//saved.blend"),
                       context=NS(scene=NS(objects=[self.obj]), view_layer=NS(objects=[])),
                       path=NS(abspath=Mock(return_value=os.path.abspath("albedo.png"))))
        modules = patch.dict(sys.modules, {"bpy": self.host})
        modules.start()
        self.addCleanup(modules.stop)

    def read(self, **args):
        result = material_dependencies(object_uid=2, **args)()
        json.dumps(result, allow_nan=False)
        return result

    def attach(self, *textures):
        out = output()
        self.obj.material_slots = [slot(4, tree([*textures, out], [link(n, out) for n in textures]))]

    def test_preflight_before_host_lookup(self):
        with patch("BlenderTools._exchange_materials._host") as host:
            for args in (dict(object_uid=None), dict(object_uid=False), dict(object_uid=0),
                         dict(limit=101), dict(limit=0), dict(offset=-1), dict(offset=True),
                         dict(check_files=1), dict(check_files=None)):
                with self.subTest(args=args), self.assertRaises(QueryError) as error:
                    material_dependencies(**dict({"object_uid": 2}, **args))
                self.assertEqual(error.exception.code, "INVALID_ARGUMENT")
            host.assert_not_called()
        with self.assertRaises(QueryError) as error:
            material_dependencies(object_uid=12)()
        self.assertEqual(error.exception.code, "NOT_FOUND")

    def test_no_slot_and_slots_without_images(self):
        self.assertFalse(self.read()["items"])
        self.obj.material_slots = [NS(material=None, link="DATA"), slot(5, None, "OBJECT")]
        r = self.read()
        self.assertEqual((r["slots"], r["total"], r["empty_slots"], r["materials"], r["images"]), (2, 2, 1, 1, 0))
        self.assertEqual(r["items"][1]["material"]["uid"], 5)
        self.assertEqual(r["items"][1]["link"], "OBJECT")
        self.assertEqual(r["warnings"], ["CHECK_MATERIALS", "EMPTY_MATERIAL_SLOT"])
        self.assertIsNone(r["items"][0]["image"])

    def test_old_summary_and_full_scope_paging_without_file_access(self):
        a = image(12)
        self.attach(tex(a), tex(a, "Another"), tex(image(13, packed=True)), tex(image(14, source="GENERATED")))
        self.obj.material_slots.append(self.obj.material_slots[0])
        with patch("os.stat", side_effect=AssertionError("不应触盘")):
            page = self.read(limit=1, offset=4)
            end = self.read(limit=1, offset=7)
            empty = self.read(offset=8)
            short = material_report(self.host, self.obj, limit=1)
        self.host.path.abspath.assert_not_called()
        self.assertEqual(short["total"], 1)
        self.assertEqual(short["examples"], [dict(name=a.name, uid=12, library_uid=None)])
        for key in ("images", "external", "generated", "packed", "references", "warnings", "blockers"):
            self.assertEqual(page[key], end[key])
            self.assertEqual(page[key], empty[key])
        self.assertEqual([page[k] for k in ("images", "external", "packed", "generated", "total")], [3, 1, 1, 1, 8])
        self.assertEqual((page["next_offset"], page["truncated"]), (5, True))
        self.assertEqual((end["next_offset"], end["truncated"], empty["items"]), (None, False, []))
        row = page["items"][0]
        self.assertEqual((row["slot"], row["image"]["status"], row["connection"]), (1, "UNCHECKED", "OUTPUT"))
        self.assertEqual(row["image"]["color_space"], "sRGB")
        self.assertEqual(end["items"][0]["image"]["status"], "GENERATED")

    def test_missing_external_on_later_page_and_per_image_stat(self):
        shared = image(21)
        self.attach(tex(image(11, packed=True)), tex(shared), tex(shared))
        with patch("os.stat", side_effect=FileNotFoundError) as stat:
            r = self.read(limit=1, check_files=True)
        stat.assert_called_once_with(self.host.path.abspath.return_value)
        self.assertEqual(r["items"][0]["image"]["status"], "PACKED")
        self.assertEqual((r["blockers"], r["missing"], r["external"]), (["MISSING_TEXTURE"], 1, 1))

    def test_library_path_and_single_file_status(self):
        self.host.data.filepath = ""
        source = image(41)
        source.library = block("Library", 700, filepath=os.path.abspath("linked.blend"))
        self.attach(tex(source))
        for mode, status in ((S_IFREG, "EXISTS"), (S_IFDIR, "NOT_FILE")):
            with patch("os.stat", return_value=NS(st_mode=mode)):
                r = self.read(check_files=True)
            self.host.path.abspath.assert_called_with(source.filepath, library=source.library)
            info = r["items"][0]["image"]
            self.assertEqual((info["library_uid"], info["status"], info["file"]), (700, status, "41.png"))
            self.assertEqual(bool(r["blockers"]), status == "NOT_FILE")
        with patch("os.stat", side_effect=PermissionError):
            r = self.read(check_files=True)
        self.assertEqual(r["missing"], 0)
        self.assertIn("UNRESOLVED_TEXTURE", r["warnings"])
        self.assertEqual(r["items"][0]["image"]["status"], "ACCESS_ERROR")

    def test_no_cwd_guess_or_probe_for_unsaved_relative_and_unspecified_paths(self):
        self.host.data.filepath = ""
        self.attach(tex(image(15)), tex(image(16, "tex/a.png")), tex(image(17, "")), tex(None))
        with patch("os.stat", side_effect=AssertionError):
            r = self.read(check_files=True)
        self.host.path.abspath.assert_not_called()
        self.assertEqual([row["image"]["status"] for row in r["items"][:3]],
                         ["UNSAVED_RELATIVE", "UNRESOLVED", "NO_PATH"])
        self.assertEqual((r["missing"], r["empty_nodes"]), (1, 1))
        self.assertTrue({"UNRESOLVED_TEXTURE", "EMPTY_TEXTURE_NODE"} <= set(r["warnings"]))

    def test_sequence_partial_tiles_dirty_image_and_filename_collision(self):
        tiles = image(22, "//tiles.<UDIM>.png", "TILED", packed=True)
        tiles.tiles = [NS(number=1001), NS(number=1002)]
        seq = image(23, "//frames001.png", "SEQUENCE")
        seq.is_dirty = True
        self.attach(tex(tiles), tex(seq), tex(image(24, "//other/frames001.PNG")))
        with patch("os.stat", return_value=NS(st_mode=S_IFREG)) as stat:
            r = self.read(check_files=True)
        stat.assert_called_once()
        self.assertEqual([i["image"]["status"] for i in r["items"]], ["TILED", "SEQUENCE", "EXISTS"])
        self.assertEqual((r["packed"], r["external"]), (0, 3))
        self.assertTrue({"DIRTY_IMAGE", "CHECK_IMAGE_SOURCE", "TEXTURE_NAME_COLLISION"} <= set(r["warnings"]))

    def tiled(self, packed=(), path="//Tiles.<UDIM>.png"):
        value = image(19, path, "TILED")
        value.tiles = [NS(number=1011), NS(number=1001)]
        value.packed_files = [NS(tile_number=t) for t in packed]
        self.attach(tex(value), tex(value))
        return value

    def test_partial_tiles_check_only_external_and_report_off_page(self):
        self.tiled([1001])
        with patch("os.stat", side_effect=FileNotFoundError) as stat:
            r = self.read(limit=1, tile_limit=1, check_files=True)
        stat.assert_called_once()
        self.host.path.abspath.assert_called_once_with("//Tiles.1011.png", library=None)
        tiles = r["items"][0]["image"]["tiles"]
        self.assertEqual((r["missing"], r["tile_total"], r["missing_tiles"]), (1, 2, 1))
        self.assertEqual((tiles["packed"], tiles["next_offset"], tiles["missing"]), (1, 1, 1))
        self.assertEqual(tiles["items"], [dict(number=1001, file="Tiles.1001.png", status="PACKED")])
        self.assertEqual(r["blockers"], ["MISSING_TEXTURE"])

    def test_uvtile_indices_and_no_disk_by_default(self):
        image = self.tiled(path="//Tiles.<UVTILE>.png")
        image.tiles.append(NS(number=1020))
        with patch("os.stat", side_effect=AssertionError):
            r = self.read(tile_offset=1, tile_limit=2)
        tiles = r["items"][0]["image"]["tiles"]
        self.assertEqual([t["file"] for t in tiles["items"]], ["Tiles.u1_v2.png", "Tiles.u10_v2.png"])
        self.assertEqual((tiles["unchecked"], tiles["next_offset"]), (3, None))

    def test_ambiguous_packs_are_not_complete(self):
        for packed in ([1001, 1001], [1001, 1002], [1001, 1011, 1001], [1001, None]):
            self.tiled(packed)
            with patch("os.stat", side_effect=AssertionError):
                r = self.read(check_files=True)
            self.assertEqual((r["packed"], r["external"], r["missing"]), (0, 1, 0))
            self.assertIn("UNRESOLVED_TEXTURE", r["warnings"])
        self.tiled([1011, 1001])
        with patch("os.stat", side_effect=AssertionError):
            r = self.read(check_files=True)
        self.assertEqual((r["packed"], r["external"]), (1, 0))
        self.assertEqual(r["items"][0]["image"]["tiles"]["packed"], 2)

    def test_ambiguous_template_and_multiview_do_not_invent_paths(self):
        for path in ("//1001.png", "//<UDIM>/test.png", "//a.<UDIM>.<UVTILE>.png", ""):
            self.tiled(path=path)
            with patch("os.stat", side_effect=AssertionError):
                r = self.read(check_files=True)
            self.assertIn("UNRESOLVED_TEXTURE", r["warnings"])
            self.assertFalse(r["blockers"])
        self.tiled([1001, 1011]).use_multiview = True
        self.assertFalse(self.read()["packed"])

    def test_tile_validation(self):
        for kwargs in (dict(tile_offset=-1), dict(tile_limit=False), dict(tile_offset=1.5),
                       dict(tile_limit=0), dict(tile_limit=101)):
            with self.assertRaises(QueryError):
                self.read(**kwargs)

    def test_targets_only_active_links_and_bounded_detail(self):
        node, out = tex(image(14)), output()
        links = [link(node, out) for _ in range(9)]
        for i, edge in enumerate(links):
            edge.to_socket = NS(identifier=str(i))
            edge.from_socket = NS(identifier="Color")
        self.obj.material_slots = [slot(5, tree([node, out], [link(node, out, muted=True), *links]))]
        row, = self.read()["items"]
        self.assertEqual((row["target_total"], len(row["targets"])), (9, 8))
        self.assertEqual(row["targets"][7], dict(output="Color", input="7", type="OUTPUT_MATERIAL", connected=True))

    def test_group_reuse_and_cycle_without_recursive_expansion(self):
        inner, final = tex(image(30)), NS(type="GROUP_OUTPUT", is_active_output=True)
        graph = tree([inner, final], [link(inner, final)], "Group")
        branch = NS(type="GROUP", node_tree=graph)
        graph.nodes.append(branch)
        out = output()
        duplicate = NS(type="GROUP", node_tree=graph)
        self.obj.material_slots = [slot(5, tree([branch, duplicate, out], [link(duplicate, out)]))]
        with patch("os.stat", side_effect=FileNotFoundError):
            r = self.read(check_files=True)
        self.assertEqual((r["total"], r["images"], r["missing"]), (1, 1, 1))
        self.assertEqual((r["items"][0]["connection"], r["items"][0]["tree"]), ("POSSIBLE", "Group"))
        self.assertIn("MISSING_TEXTURE", r["warnings"])
        self.assertFalse(r["blockers"])

    def test_inactive_output_or_muted_invalid_link_is_not_a_blocker(self):
        a, b, c, d = [tex(image(i)) for i in range(20, 24)]
        d.mute = True
        out, other = output(), output(False)
        self.obj.material_slots = [slot(5, tree([a, b, c, d, out, other], [
            link(a, other), link(b, out, muted=True), link(c, out, valid=False), link(d, out)]))]
        with patch("os.stat", side_effect=FileNotFoundError):
            r = self.read(check_files=True)
        self.assertEqual((r["unused"], r["blockers"], r["missing"]), (4, [], 4))
        self.assertIn("UNUSED_TEXTURE", r["warnings"])

    def test_direct_path_takes_precedence_over_uncertain_path(self):
        direct, shader, out = tex(image(43)), NS(type="BSDF_PRINCIPLED", mute=True), output()
        self.obj.material_slots = [slot(5, tree([direct, shader, out], [
            link(direct, out), link(direct, shader), link(shader, out)]))]
        self.assertEqual(self.read()["items"][0]["connection"], "OUTPUT")

    def test_cancellation_while_scanning_muted_network(self):
        self.attach(tex(image(30)))
        with patch("BlenderTools._core.monotonic", side_effect=[0, 0, 0, 1]):
            with time_budget(.5), self.assertRaises(QueryError) as error:
                self.read()
        self.assertEqual(error.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
