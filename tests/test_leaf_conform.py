"""叶骨端点预检、受控副本修改及中断恢复，不依赖 bpy。"""

from copy import deepcopy
import json
from math import dist
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools import _leaf_conform as leaf
from BlenderTools._core import QueryError


class Bones(list):
    def __getitem__(self, key):
        return next(b for b in self if b.name == key)


class Bone:
    def __init__(self, name, head, tail, parent=None):
        self.name, self.parent = name, parent
        self.head_local, self.tail_local = head, tail
        self.use_connect, self.use_deform = bool(parent), True
        self.matrix_local = [[1, 0, 0, head[0]], [0, 1, 0, head[1]], [0, 0, 1, head[2]], [0, 0, 0, 1]]

    @property
    def length(self):
        return dist(self.tail_local, self.head_local)

    @length.setter
    def length(self, value):
        ratio = value/self.length
        self.tail_local = tuple(a+(b-a)*ratio for a, b in zip(self.head_local, self.tail_local))


class Blocks(list):
    def get(self, name):
        return next((b for b in self if b.name == name), None)

    def remove(self, block, *, do_unlink):
        if do_unlink or block.users:
            raise AssertionError("unexpected unlink")
        super().remove(block)


class Block:
    library = override_library = None
    is_editable = True
    use_fake_user = use_extra_user = is_editmode = False

    def __init__(self, name, uid, collection):
        self.name, self.session_uid, self.collection = name, uid, collection
        self.users, self.selected = 0, False
        self._data = None
        collection.append(self)

    def as_pointer(self):
        return id(self)

    @property
    def data(self):
        return self._data

    @data.setter
    def data(self, data):
        if self._data:
            self._data.users -= 1
        self._data = data
        data.users += 1

    def copy(self):
        other = Block(self.name+".001", 4, self.collection)
        other.edit_bones = other.bones = deepcopy(self.bones)
        return other

    def select_get(self, *, view_layer):
        return self.selected

    def select_set(self, state, *, view_layer):
        self.selected = state


class LeafConformTests(unittest.TestCase):
    def setUp(self):
        objects, self.blocks = Blocks(), Blocks()
        self.rig, self.control = Block("Rig", 1, objects), Block("Control", 2, objects)
        self.control.selected, objects.active = True, self.control
        # 平移不能混入换算，斜向轴 (3, 4) 在非均匀缩放下长 10。
        self.rig.matrix_world = [[2, 0, 0, 99], [0, 2, 0, -10], [0, 0, .5, 1], [0, 0, 0, 1]]
        self.original = self.rig.data = Block("Rest", 3, self.blocks)
        root = Bone("Root", (0, 0, 0), (0, 1, 0))
        self.original.bones = Bones([root, Bone("Tip", (0, 1, 0), (0, 1, 2), root),
                                     Bone("Side", (0, 1, 0), (3, 5, 0), root)])
        layer = NS(objects=objects, update=lambda: None)
        self.context = NS(view_layer=layer, mode="OBJECT")
        data = NS(armatures=self.blocks, filepath="", is_saved=False,
                  user_map=lambda subset: {d: {o for o in objects if o.data == d} for d in subset})
        def change(*, mode):
            rig = layer.objects.active
            self.assertIs(rig, self.rig)
            self.assertTrue(rig.selected)
            self.assertFalse(self.control.selected)
            self.assertIsNot(rig.data, self.original)
            rig.data.is_editmode = mode == "EDIT"
            self.context.mode = "EDIT_ARMATURE" if mode == "EDIT" else "OBJECT"
            return {"FINISHED"}
        change.poll = lambda: True
        self.bpy = NS(app=NS(background=True), context=self.context, data=data, ops=NS(object=NS(mode_set=change)))
        self.request = {"Tip": .01625, "Side": .0625}

    def copy(self):
        return leaf.LeafCopy(self.bpy, self.rig, .01, self.request)

    def assert_selection(self):
        self.assertIs(self.context.view_layer.objects.active, self.control)
        self.assertTrue(self.control.selected)
        self.assertFalse(self.rig.selected)
        self.assertEqual(self.context.mode, "OBJECT")

    def assert_original(self):
        self.assert_selection()
        self.assertIs(self.rig.data, self.original)
        self.assertEqual(self.blocks, [self.original])
        self.assertEqual(self.original.users, 1)
        self.assertEqual(self.original.bones["Side"].tail_local, (3, 5, 0))
        self.assertEqual(self.original.bones["Tip"].tail_local, (0, 1, 2))

    def test_correct_and_restore_distinct_leaf_lengths(self):
        plan = leaf.leaf_plan(self.rig, .01, self.request)
        self.assertEqual(json.loads(json.dumps(plan, allow_nan=False)), plan)
        self.assertEqual([p["name"] for p in plan["changes"]], ["Side", "Tip"])
        for row, expected in zip(plan["changes"], (3.125, 3.25)):
            self.assertAlmostEqual(row["local_length"], expected)
        self.assert_original()
        tx = self.copy()
        tx.apply()
        tx.verify()
        self.assertIsNot(self.rig.data, self.original)
        self.assertEqual(self.original.users, 0)
        self.assertEqual(self.rig.data.bones["Side"].tail_local, (1.875, 3.5, 0))
        self.assertEqual(self.rig.data.bones["Root"].length, 1.)
        self.assertEqual(leaf.leaf_plan(self.rig, .01, self.request)["changes"], [])
        self.assert_selection()
        tx.restore()
        self.assert_original()
        tx.restore()

    def test_noop_does_not_copy(self):
        tx = leaf.LeafCopy(self.bpy, self.rig, .01, {"Tip": .01, "Side": .1})
        tx.apply()
        tx.verify()
        self.assertIsNone(tx.copy)
        tx.restore()
        self.assert_original()

    def test_bad_or_incomplete_leaf_map(self):
        for lengths in ({}, {"Tip": 1}, dict(self.request, Root=.1), dict(self.request, Side=0),
                        dict(self.request, Tip=float("nan")), dict(self.request, Tip=True)):
            with self.assertRaises(QueryError):
                leaf.leaf_plan(self.rig, .01, lengths)
        self.rig.matrix_world[2][2] = 0.
        with self.assertRaises(QueryError):
            leaf.leaf_plan(self.rig, .01, self.request)
        self.assert_original()

    def test_mode_poll_refusal_releases_unused_copy(self):
        self.bpy.ops.object.mode_set.poll = lambda: False
        with self.assertRaises(QueryError) as failure:
            self.copy().apply()
        self.assertEqual(failure.exception.code, "CHANGE_FAILED")
        self.assert_original()

    def test_partial_edit_compensates(self):
        def write(bone, length):
            if bone.name == "Tip":
                raise QueryError("TIMEOUT", "injected")
            assign(bone, length)
        assign = Bone.length.fset
        with patch.object(Bone, "length", Bone.length.setter(write)), self.assertRaises(QueryError) as failure:
            self.copy().apply()
        self.assertEqual(failure.exception.code, "TIMEOUT")
        self.assert_original()

    def test_preserve_changed_copy_or_original_and_shared_use(self):
        tx = self.copy()
        tx.apply()
        copy = self.rig.data
        for block, attr, value in ((self.original, "name", "renamed"), (copy, "users", 2),
                                   (copy.bones["Root"], "use_deform", False),
                                   (self.original.bones["Side"], "tail_local", (3, 8, 0))):
            old = getattr(block, attr)
            setattr(block, attr, value)
            with self.assertRaises(QueryError) as failure:
                tx.restore()
            self.assertEqual(failure.exception.code, "RESTORE_CONFLICT")
            self.assertIs(self.rig.data, copy)
            self.assertEqual(len(self.blocks), 2)
            setattr(block, attr, old)
        tx.restore()
        self.assert_original()
