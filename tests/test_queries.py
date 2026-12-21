"""用少量合成 ID 和视图层标记离线检查查询语义。实机另测。"""

import sys
from types import SimpleNamespace as Record
import unittest
from unittest.mock import patch

import BlenderTools as bt


class LayerObjects(list):
    active = None


def block(name, uid, **attributes):
    return Record(name=name, session_uid=uid, library=None, override_library=None,
                  is_editable=True, is_evaluated=False, **attributes)


def geometry(uid, users):
    return block("Form", uid, users=users, is_editmode=False, vertices=range(3),
                 edges=range(3), polygons=range(1), loops=range(3), uv_layers=())


def instance(name, uid, data=None, *, selected=False, hidden=False):
    return block(name, uid, data=data, type="MESH" if data else "EMPTY", mode="OBJECT",
                 parent=None, users_collection=(), modifiers=(), constraints=(),
                 material_slots=(), hide_viewport=False, hide_render=False, hide_select=False,
                 select_get=lambda *, view_layer: selected,
                 visible_get=lambda *, view_layer: not hidden,
                 hide_get=lambda *, view_layer: hidden)


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.alpha = instance("Alpha", 1, geometry(11, users=3))
        self.beta = instance("Beta", 2, geometry(12, users=2), selected=True)
        self.hidden = instance("Hidden", 3, hidden=True)
        excluded = instance("Excluded", 4)
        # 层外对象没有可供当前层调用的选择与可见性方法。
        excluded.select_get = excluded.visible_get = excluded.hide_get = None
        outside = instance("Outside", 5, self.alpha.data)
        self.layer = LayerObjects([self.hidden, self.beta, self.alpha])
        self.layer.active = self.alpha
        group = block("Group", 21, objects=[self.alpha, self.beta])
        other = block("Other", 22, objects=[self.alpha])
        self.alpha.users_collection = (other, group)
        self.beta.users_collection = (group,)
        self.scene = block(
            "Scene", 30, objects=[excluded, *self.layer], frame_current=12, frame_subframe=0.5,
            collection=block("Root", 23, objects=[], children_recursive=[group, other]),
            render=Record(fps=24, fps_base=1.001, engine="ENGINE"),
            unit_settings=Record(system="METRIC", scale_length=0.01))
        self.context = Record(scene=self.scene, mode="OBJECT", workspace=None,
                              view_layer=Record(name="Layer", objects=self.layer))
        self.file = Record(objects=[outside, *self.scene.objects], filepath="",
                           is_saved=False, is_dirty=True)
        host = Record(context=self.context, data=self.file,
                      app=Record(background=True, version_string="5.1.2"))
        modules = patch.dict(sys.modules, {"bpy": host})
        modules.start()
        self.addCleanup(modules.stop)

    def data(self, reply):
        self.assertTrue(reply["ok"], reply)
        return reply["data"]

    def error(self, reply, code):
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"]["code"], code, reply)

    def test_metadata_and_missing_uv_do_not_copy_geometry(self):
        mesh = self.alpha.data
        layers = mesh.uv_layers = LayerObjects([Record(name="One"), Record(name="Two")])
        layers.active = layers[0]
        with patch("BlenderTools._geometry.MeshView.snapshot", side_effect=AssertionError):
            self.assertEqual(self.data(bt.uv(limit=1, fields=["layer_names"])),
                             {"layer_names": ["One"], "uv_layers": 2, "layers_truncated": True})
            self.assertEqual(self.data(bt.topology(fields=["uid"])), {"uid": 1})
            mesh.edges = [Record(use_seam=True)]
            self.assertEqual(self.data(bt.uv(fields=["marked_seams"]))["marked_seams"]["indices"], [0])
            layers.clear()
            layers.active = None
            self.assertIsNone(self.data(bt.uv(fields=["islands"]))["islands"])

    def test_scene_scopes_units_and_selection(self):
        scene = self.data(bt.scene())
        self.assertEqual((scene["file_objects"], scene["scene_objects"], scene["layer_objects"]),
                         (5, 4, 3))
        self.assertEqual(scene["types"], {"MESH": 2, "EMPTY": 2})
        self.assertEqual(scene["active"]["uid"], 1)
        self.assertEqual([o["uid"] for o in scene["selected"]], [2])
        self.assertEqual((scene["frame"], scene["subframe"], scene["scale"]), (12, 0.5, 0.01))
        self.assertAlmostEqual(scene["fps_effective"], 24000 / 1001)
        self.assertIsNone(scene["workspace"])
        self.assertFalse(scene["saved"])
        self.assertTrue(scene["dirty"])
        self.assertIsNone(scene["file_id"])

    def test_empty_layer_preserves_no_active(self):
        self.layer.clear()
        self.layer.active = None
        scene = self.data(bt.scene(fields=["active", "selected"]))
        self.assertEqual(scene, {"active": None, "selected": [], "selected_total": 0,
                                 "selected_truncated": False})
        self.assertEqual(self.data(bt.objects())["total"], 0)
        self.error(bt.mesh(), "NO_ACTIVE")
        self.assertIsNone(self.layer.active)

    def test_selection_is_bounded_and_sorted(self):
        self.alpha.select_get = lambda *, view_layer: True
        scene = self.data(bt.scene(limit=1, fields=["selected"]))
        self.assertEqual(scene["selected_total"], 2)
        self.assertTrue(scene["selected_truncated"])
        self.assertEqual([o["uid"] for o in scene["selected"]], [1])

    def test_deadline_while_gathering_sort_keys(self):
        accesses = []

        class SlowName:
            def __init__(self, uid):
                self.session_uid = uid

            @property
            def name(self):
                accesses.append(self.session_uid)
                return str(self.session_uid)

        self.layer[:] = [SlowName(i) for i in range(1, 31)]
        with patch("BlenderTools._core.monotonic", side_effect=lambda: float(len(accesses))):
            self.error(bt.objects(fields=["uid"], limit=1, timeout=2), "TIMEOUT")
        self.assertEqual(len(accesses), 2)

    def test_stable_pages_and_fields(self):
        first = self.data(bt.objects(limit=2, fields=["uid"]))
        self.assertEqual(first["items"], [{"uid": 1}, {"uid": 2}])
        self.assertEqual((first["total"], first["next_offset"], first["truncated"]), (3, 2, True))
        self.layer.reverse()
        last = self.data(bt.objects(offset=first["next_offset"], limit=2, fields=["uid"]))
        self.assertEqual(last["items"], [{"uid": 3}])
        self.assertIsNone(last["next_offset"])
        self.assertFalse(last["truncated"])
        past = self.data(bt.objects(offset=99))
        self.assertEqual((past["total"], past["items"], past["next_offset"]), (3, [], None))

    def test_filters_and_collection_membership(self):
        result = self.data(bt.objects(type="MESH", name="PH", collection="Group",
                                      selected=False, visible=True, fields=["collections"]))
        self.assertEqual(result["total"], 1)
        row = result["items"][0]
        self.assertEqual([c["name"] for c in row["collections"]], ["Group", "Other"])
        self.assertEqual(self.data(bt.objects(collection="Missing"))["items"], [])
        self.assertEqual(self.data(bt.objects(collection="Other", selected=True))["items"], [])

    def test_collection_summary_has_a_separate_limit(self):
        self.alpha.users_collection = tuple(block(f"Group{i:02}", 40 + i)
                                            for i in reversed(range(12)))
        row = self.data(bt.objects(name="Alpha", fields=["collections"]))["items"][0]
        self.assertEqual(row["collection_total"], 12)
        self.assertTrue(row["collections_truncated"])
        self.assertEqual([c["uid"] for c in row["collections"]], list(range(40, 50)))

    def test_layer_hidden_and_excluded_are_distinct(self):
        fields = ["uid", "visible", "selected", "hide_get", "hide_viewport", "in_view_layer"]
        rows = self.data(bt.objects(scope="SCENE", fields=fields))["items"]
        by_uid = {row["uid"]: row for row in rows}
        self.assertEqual(by_uid[3], dict(uid=3, visible=False, selected=False, hide_get=True,
                                         hide_viewport=False, in_view_layer=True))
        self.assertEqual(by_uid[4], dict(uid=4, visible=None, selected=None, hide_get=None,
                                         hide_viewport=False, in_view_layer=False))
        hidden = self.data(bt.objects(scope="SCENE", visible=False, fields=["uid"]))
        self.assertEqual(hidden["items"], [{"uid": 3}])

    def test_shared_data_includes_other_scenes_and_separates_id_users(self):
        mesh = self.data(bt.mesh(limit=1))
        self.assertEqual((mesh["source"], mesh["uid"], mesh["data_uid"]), ("ORIGINAL", 1, 11))
        self.assertEqual([mesh[k] for k in ("vertices", "edges", "polygons", "loops", "uv_layers")],
                         [3, 3, 1, 3, 0])
        self.assertTrue(mesh["shared"])
        self.assertEqual((mesh["users"], mesh["objects"]["total"]), (3, 2))
        self.assertEqual(mesh["objects"]["items"][0]["uid"], 1)
        second = self.data(bt.mesh(uid=1, offset=mesh["objects"]["next_offset"], limit=1))
        self.assertEqual(second["objects"]["items"][0]["uid"], 5)
        beta = self.data(bt.mesh(name="Beta"))
        self.assertEqual((beta["users"], beta["objects"]["total"]), (2, 1))
        self.assertFalse(beta["shared"])
        self.error(bt.mesh(name="Outside"), "NOT_FOUND")
        self.assertEqual(self.alpha.data.uv_layers, ())

    def test_same_name_in_library_requires_identity(self):
        self.beta.name = self.alpha.name
        self.beta.library = self.beta.data.library = block("Library", 91)
        self.beta.is_editable = self.beta.data.is_editable = False
        ambiguous = bt.mesh(name="Alpha")
        self.error(ambiguous, "AMBIGUOUS")
        candidates = ambiguous["error"]["details"]["candidates"]
        self.assertEqual([obj["uid"] for obj in candidates], [1, 2])
        mesh = self.data(bt.mesh(name="Alpha", uid=2,
                                 fields=["data_uid", "library_uid", "data_editable"]))
        self.assertEqual(mesh, {"data_uid": 12, "library_uid": 91, "data_editable": False})
        self.error(bt.mesh(name="Hidden", uid=1), "IDENTITY_MISMATCH")

    def test_repeated_collection_paths_and_duplicate_names(self):
        groups = self.scene.collection.children_recursive
        groups.append(groups[0])
        self.assertEqual(self.data(bt.objects(collection="Group"))["total"], 2)
        groups.append(block("Group", 90, objects=[]))
        groups[-1].library = block("Library", 91)
        self.error(bt.objects(collection="Group"), "AMBIGUOUS")

    def test_refresh_file_and_view_layer(self):
        self.file.filepath = "example.blend"
        self.file.is_saved = True
        first = self.data(bt.scene(fields=["file_id"]))["file_id"]
        self.assertTrue(first)
        self.assertNotIn(self.file.filepath, first)
        self.file.filepath = "another.blend"
        self.assertNotEqual(first, self.data(bt.scene(fields=["file_id"]))["file_id"])
        self.context.view_layer = None
        for query in (bt.scene, bt.objects, bt.mesh):
            with self.subTest(query=query.__name__):
                self.error(query(), "NO_CONTEXT")

    def test_reject_non_mesh_edit_and_evaluated_data(self):
        self.error(bt.mesh(uid=3), "NOT_MESH")
        self.context.mode = "EDIT_MESH"
        self.error(bt.mesh(), "WRONG_MODE")
        self.context.mode = "OBJECT"
        self.alpha.data.is_editmode = True
        self.error(bt.mesh(), "WRONG_MODE")
        self.alpha.data.is_editmode = False
        self.alpha.data.is_evaluated = True
        self.error(bt.mesh(), "EVALUATED")


if __name__ == "__main__":
    unittest.main()
