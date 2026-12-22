"""接收端校时的网格、静音轨道、多槽复制与冲突补偿。"""

from copy import deepcopy
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools import _action_conform as conform
from BlenderTools._core import QueryError
from BlenderTools._keyframe_data import points, snapshot
from test_fcurves import key
from test_keyframe_data import bags, curve, motion


def _meta(fmt="USD", **fields):
    return dict(dict(start=11, end=19, fps=30, fps_base=1.001, format=fmt, subdivisions=4,
                     shape_animated=True), **fields)


def _owner(uid, kind, act, index):
    slot = act.slots[index]
    slot.target_id_type = kind
    anim = NS(action=act, action_slot_handle=slot.handle, action_slot=slot, action_influence=1.,
              action_blend_type="REPLACE", action_tweak_storage=None, drivers=[], use_tweak_mode=False,
              nla_tracks=[NS(mute=True, is_solo=False)], last_slot_identifier=slot.identifier)
    return NS(session_uid=uid, name=kind, as_pointer=lambda: uid, id_type=kind, animation_data=anim,
              is_evaluated=False, is_editable=True, library=None, override_library=None, update_tag=lambda: None)


def _sample():
    act = motion()
    act.as_pointer = lambda: 10
    act.update_tag = lambda: None
    act.use_fake_user = act.use_extra_user = False
    rig = _owner(1, "OBJECT", act, 0)
    rig.users_scene = [NS(render=NS(fps=24, fps_base=1.))]
    mesh = NS(name="Mesh", session_uid=3, as_pointer=lambda: 3, data=NS(shape_keys=_owner(2, "KEY", act, 1)))
    for i in (0, 1):
        c = curve(act, i)
        if i:
            c.data_path = 'key_blocks["Rise"].value'
            c.array_index = 0
        c.keyframe_points[:] = [key(t, i+t/100) for t in range(44, 77)]
        for p in c.keyframe_points:
            p.interpolation = "LINEAR"
    return rig, mesh, act


class GridTests(unittest.TestCase):
    def test_import_clocks_and_absolute_seconds(self):
        rig = _sample()[0]
        render = rig.users_scene[0].render
        render.fps, render.fps_base = 30, 1.001
        for fmt, frequency in (("USD", 120/1.001), ("FBX", 30), ("GLTF", 30*1.001), ("GLB", 30*1.001)):
            with self.subTest(fmt=fmt):
                g = conform._grid(rig, _meta(fmt), 24)
                self.assertAlmostEqual(g["received_rate"], frequency)
                self.assertAlmostEqual(g["target_range"][0], 11*1.001*24/30)
                self.assertAlmostEqual(g["target_range"][1], 19*1.001*24/30)
                self.assertEqual(g["count"], 33)
                self.assertAlmostEqual(g["target_step"], .2002)

    def test_grid_and_handle_times(self):
        rig, mesh, act = _sample()
        report = conform.action_plan(rig, mesh, _meta(), 24)
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual((report["actions"], report["curves"], report["keys"]), (1, 2, 66))
        c = curve(act)
        expected = points(c)
        rows = conform._retime(points(c), report)
        self.assertEqual(len(rows), len(expected))
        self.assertEqual(points(c), expected)
        for old, new in zip(expected, rows):
            self.assertEqual(old["value"], new["value"])
            self.assertAlmostEqual(new["frame"], old["frame"]*.2002, places=5)
            for handle in ("handle_left", "handle_right"):
                self.assertAlmostEqual(new[handle][0], old[handle][0]*.2002, places=5)
                self.assertEqual(new[handle][1], old[handle][1])

    def test_reject_missing_shifted_duplicate_and_reversed(self):
        for change in (lambda p: p.pop(3), lambda p: p.reverse(), lambda p: p.insert(4, p[3]),
                       lambda p: setattr(p[10], "co", (54.02, 0.5))):
            rig, mesh, act = _sample()
            change(curve(act, 1).keyframe_points)
            with self.assertRaises(QueryError) as caught:
                conform.action_plan(rig, mesh, _meta(), 24)
            self.assertEqual(caught.exception.code, "CLIP_GRID")

    def test_only_verified_constant_channels_can_skip_samples(self):
        rig, mesh, act = _sample()
        c = deepcopy(curve(act))
        c.id_data = act
        c.array_index = 0
        c.keyframe_points[:] = [key(44, 0.), key(76, 0.)]
        bags(act)[0].fcurves.append(c)
        with self.assertRaises(QueryError):
            conform.action_plan(rig, mesh, _meta(), 24)
        c.keyframe_points[0].interpolation = "LINEAR"
        report = conform.action_plan(rig, mesh, _meta(), 24)
        self.assertEqual(report["keys"], 68)
        c.keyframe_points[0].co = (44.1, 0.)
        with self.assertRaises(QueryError):
            conform.action_plan(rig, mesh, _meta(), 24)

    def test_absent_shape_and_active_nla(self):
        rig, mesh, _ = _sample()
        mesh.data.shape_keys = None
        with self.assertRaises(QueryError):
            conform.action_plan(rig, mesh, _meta(), 24)
        report = conform.action_plan(rig, mesh, _meta(shape_animated=False), 24)
        self.assertEqual(report["curves"], 1)
        rig.animation_data.nla_tracks[0].mute = False
        with self.assertRaises(QueryError):
            conform.action_plan(rig, mesh, _meta(shape_animated=False), 24)

    def test_partial_shape_record_and_invalid_time(self):
        rig, mesh, act = _sample()
        for meta, rate in ((_meta(shape_animated=False), 24), (_meta(), 1e-8), (_meta(), float("inf")),
                           (_meta(start=20), 24), (_meta(subdivisions=3), 24)):
            with self.assertRaises(QueryError):
                conform.action_plan(rig, mesh, meta, rate)
        curve(act).lock = True
        with self.assertRaises(QueryError):
            conform.action_plan(rig, mesh, _meta(), 24)


class CopiesTests(unittest.TestCase):
    def setUp(self):
        self.rig, self.mesh, self.source = _sample()
        self.owners = [self.rig, self.mesh.data.shape_keys]
        self.created = []
        self.source.copy = lambda: self.duplicate(self.source)
        self.actions = {self.source.name: self.source}
        self.objects = {obj.name: obj for obj in (self.rig, self.mesh)}
        self.bpy = NS(data=NS(actions=self.actions), context=NS(view_layer=NS(objects=self.objects)))
        for name, method in (("_users", self.users), ("_dispose", self.dispose), ("isolated", self.isolated)):
            mock = patch.object(conform, name, method)
            mock.start()
            self.addCleanup(mock.stop)
        self.operation = conform.ActionCopies(self.bpy, self.rig, self.mesh, _meta(), 24)
        self.signature = snapshot(self.source)

    def duplicate(self, source):
        obj = deepcopy(source)
        obj.name, obj.users, obj.session_uid = source.name+".001", 0, source.session_uid+1
        obj.as_pointer = lambda: source.as_pointer()+1
        self.actions[obj.name] = obj
        self.created.append(obj)
        return obj

    def users(self, bpy, action):
        owners = [conform._identity(o) for o in self.owners if o.animation_data.action is action]
        return len(owners), owners

    def isolated(self, bpy, action):
        self.assertEqual(self.users(bpy, action)[0], 0)

    def dispose(self, bpy, action, identity):
        self.isolated(bpy, action)
        self.assertEqual(conform.action_id(action), identity)
        self.assertIs(self.actions.pop(action.name), action)
        self.created.remove(action)

    def original(self):
        for owner in self.owners:
            self.assertIs(owner.animation_data.action, self.source)
        self.assertFalse(self.created)
        self.assertEqual(snapshot(self.source), self.signature)

    def test_one_copy_two_slots_and_restore(self):
        self.operation.apply()
        copy, = self.created
        for i, owner in enumerate(self.owners):
            self.assertIs(owner.animation_data.action, copy)
            self.assertEqual(owner.animation_data.action_slot_handle, self.source.slots[i].handle)
            self.assertAlmostEqual(curve(copy, i).keyframe_points[0].co[0], 8.8088, places=5)
        self.assertEqual(snapshot(self.source), self.signature)
        self.operation.verify()
        self.operation.restore()
        self.original()

    def test_reacquire_owners_and_actions_across_calls(self):
        self.operation.apply()
        self.objects, self.actions = deepcopy((self.objects, self.actions))
        self.bpy.context.view_layer.objects = self.objects
        self.bpy.data.actions = self.actions
        self.rig, self.mesh = self.objects[self.rig.name], self.objects[self.mesh.name]
        self.owners = [self.rig, self.mesh.data.shape_keys]
        self.source = self.actions[self.source.name]
        self.created = [self.actions[self.created[0].name]]
        self.operation.verify()
        self.operation.restore()
        self.original()

    def test_missing_or_replaced_ids_block_before_either_rebind(self):
        self.operation.apply()
        copy, = self.created
        for collection, obj in ((self.actions, self.source), (self.actions, copy), (self.objects, self.mesh)):
            del collection[obj.name]
            with self.assertRaises(QueryError) as caught:
                self.operation.restore()
            self.assertEqual(caught.exception.code, "RESTORE_CONFLICT")
            replacement = deepcopy(obj)
            replacement.session_uid += 99
            collection[obj.name] = replacement
            with self.assertRaises(QueryError):
                self.operation.restore()
            collection[obj.name] = obj
        for owner in self.owners:
            self.assertIs(owner.animation_data.action, copy)
        self.operation.restore()
        self.original()

    def test_deleted_rna_and_edited_unbound_original(self):
        self.operation.apply()
        with patch.object(self.operation, "_current", side_effect=ReferenceError("removed")):
            with self.assertRaises(QueryError) as caught:
                self.operation.restore()
            self.assertEqual(caught.exception.code, "RESTORE_CONFLICT")
        point = curve(self.source, 1).keyframe_points[2]
        old = point.handle_left
        point.handle_left = (1., 2.)
        with self.assertRaises(QueryError):
            self.operation.restore()
        for owner in self.owners:
            self.assertIs(owner.animation_data.action, self.created[0])
        point.handle_left = old
        self.operation.restore()
        self.original()

    def test_external_edit_and_unknown_user_block_restoration(self):
        self.operation.apply()
        copy, = self.created
        point = curve(copy).keyframe_points[0]
        old = point.co
        point.co = (1, 2)
        with self.assertRaises(QueryError):
            self.operation.restore()
        point.co = old
        self.owners.append(_owner(3, "OBJECT", copy, 0))
        with self.assertRaises(QueryError):
            self.operation.restore()
        self.owners.pop()
        self.operation.restore()
        self.original()

    def test_partial_attach_rolls_back_both_slots(self):
        original = conform._attach

        def interrupt(owner, action, handle):
            original(owner, action, handle)
            if owner is self.owners[1] and action is not self.source:
                raise RuntimeError("interrupt")

        with patch.object(conform, "_attach", interrupt), self.assertRaisesRegex(RuntimeError, "interrupt"):
            self.operation.apply()
        self.original()

    def test_two_actions_keep_other_slots_and_compensate_incomplete_binding(self):
        shape = deepcopy(self.source)
        shape.name, shape.session_uid = "Shape", 12
        shape.as_pointer = lambda: 12
        shape.copy = lambda: self.duplicate(shape)
        self.actions[shape.name] = shape
        original = conform._attach
        original(self.owners[1], shape, shape.slots[1].handle)
        operation = conform.ActionCopies(self.bpy, self.rig, self.mesh, _meta(), 24)
        before = snapshot(shape)

        def interrupt(owner, action, handle):
            if owner is self.owners[1] and action is not shape:
                owner.animation_data.action = action
                owner.animation_data.action_slot = None
                owner.animation_data.last_slot_identifier = "Interrupted"
                raise RuntimeError("interrupt")
            original(owner, action, handle)

        with patch.object(conform, "_attach", interrupt), self.assertRaisesRegex(RuntimeError, "interrupt"):
            operation.apply()
        self.assertFalse(self.created)
        self.assertIs(self.owners[0].animation_data.action, self.source)
        self.assertIs(self.owners[1].animation_data.action, shape)
        self.assertEqual(self.owners[1].animation_data.last_slot_identifier, shape.slots[1].identifier)
        operation.apply()
        rig_copy, shape_copy = self.created
        self.assertEqual(points(curve(rig_copy, 1)), points(curve(self.source, 1)))
        self.assertEqual(points(curve(shape_copy)), points(curve(shape)))
        operation.restore()
        self.assertFalse(self.created)
        self.assertEqual(snapshot(shape), before)
        self.assertEqual(snapshot(self.source), self.signature)

    def test_preparation_failure_removes_only_the_copy(self):
        with patch.object(conform, "patch_curve", side_effect=RuntimeError("write")), self.assertRaises(RuntimeError):
            self.operation.apply()
        self.original()
