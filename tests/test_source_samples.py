"""源探测的场景边界、求值读数与切帧补偿。无需 bpy。"""

from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from BlenderTools import _source_samples as source
from BlenderTools._core import QueryError, check_time, time_budget


class Collection(list):
    def get(self, name):
        return next((x for x in self if x.name == name), None)

    def keys(self):
        return [x.name for x in self]

    def __getitem__(self, key):
        return self.get(key) if isinstance(key, str) else super().__getitem__(key)


class Identity:
    is_orthogonal_axis_vectors = True

    def __matmul__(self, other):
        return other

    def to_3x3(self):
        return self

    def determinant(self):
        return 1.

    def to_scale(self):
        return (1., 1., 1.)

    def to_quaternion(self):
        return self

    def inverted(self):
        return self

    def normalized(self):
        return (1., 0., 0., 0.)


def block(**options):
    return NS(library=None, override_library=None, is_editable=True, users=1, is_evaluated=False, **options)


class SourceSamples(TestCase):
    def setUp(self):
        self.times = []
        world = Identity()
        root = NS(name="Root", parent=None, head_local=(0, 2, 0), tail_local=(0, 3, 0))
        tip = NS(name="Tip", parent=root, head_local=(0, 3, 0), tail_local=(0, 4, 0))
        for b in (root, tip):
            b.length, b.use_deform, b.bbone_segments, b.matrix_local = 1., True, 1, world
        rig = self.rig = block(type="ARMATURE", name="Rig", session_uid=1, mode="OBJECT", parent=None,
                               data=block(bones=[root, tip], pose_position="POSE"), matrix_world=world)
        mod = NS(type="ARMATURE", object=rig, use_vertex_groups=True, show_viewport=True, show_render=True,
                 use_bone_envelopes=False, use_deform_preserve_volume=False, use_multi_modifier=False,
                 vertex_group="")
        v = NS(index=0, co=(0, 3, 0), groups=[NS(group=0, weight=.25), NS(group=1, weight=.75)])
        mesh = self.mesh = block(type="MESH", name="Skin", session_uid=2, mode="OBJECT", parent=rig,
                                 parent_type="OBJECT", matrix_world=world, modifiers=[mod],
                                 vertex_groups=[NS(name=b.name) for b in (root, tip)],
                                 data=block(vertices=[v], shape_keys=None), show_only_shape_key=False)
        rig.select_get = mesh.select_get = lambda **kw: True
        self.scene = block(frame_current=3, frame_subframe=.375, frame_current_final=3.375, frame_start=1,
                           frame_end=19, unit_settings=NS(system="METRIC", scale_length=.01),
                           render=NS(frame_map_old=100, frame_map_new=100), frame_set=self.set_frame)
        objects = Collection([rig, mesh])
        objects.active = rig
        self.layer = NS(objects=objects, update=Mock(side_effect=check_time))
        context = NS(scene=self.scene, view_layer=self.layer, mode="OBJECT", evaluated_depsgraph_get=object)
        self.bpy = NS(app=NS(background=True), data=NS(is_saved=False, filepath=""), context=context)

        def evaluate_rig(graph):
            t = self.scene.frame_current_final
            bones = Collection(NS(name=b.name, bone=b, matrix=world, head=(t, b.head_local[1], 0),
                                  tail=(t, b.tail_local[1], 0)) for b in (root, tip))
            return NS(original=rig, is_evaluated=True, matrix_world=world, pose=NS(bones=bones),
                      data=NS(original=rig.data))

        rig.evaluated_get = evaluate_rig
        mesh.evaluated_get = lambda graph: NS(original=mesh, is_evaluated=True, matrix_world=world,
                                              data=NS(vertices=[NS(co=(self.scene.frame_current_final, 3, 0))]))

    def set_frame(self, frame, *, subframe):
        self.times.append(frame+subframe)
        self.scene.frame_current, self.scene.frame_subframe = frame, subframe
        self.scene.frame_current_final = frame+subframe

    def capture(self, start=11, end=12, stride=16):
        return source.capture(self.bpy, self.scene, self.layer, self.rig, self.mesh, dict(start=start, end=end),
                              stride)

    def extra(self, frames, ref, prior_count=129, start=11):
        return source.capture_extra(self.bpy, self.scene, self.layer, self.rig, self.mesh,
                                    dict(start=start, end=start+1), frames, ref, prior_count)

    def test_irregular_frames_require_representable_midpoints_before_capture(self):
        ref = source._reference(self.scene, self.rig, self.mesh)
        def probe(frames):
            return source.capture_extra(self.bpy, self.scene, self.layer, self.rig, self.mesh,
                                        dict(start=11, end=12), frames, ref, 129, irregular=True)
        with self.assertRaises(QueryError) as ex:
            probe([11+7/32768, 11+7/4096+2**-21])
        self.assertEqual(ex.exception.code, "FRAME_PRECISION")
        self.assertFalse(self.times)
        frames = [11+7/32768, 11+7/4096, 11+21/8192]
        self.assertEqual([r["frame"] for r in probe(frames)], frames)
        self.assertEqual(self.times, frames+[3.375])

    def test_local_times_mixed_density_and_recovery(self):
        ref, rows = self.capture()
        self.times.clear()
        frames = [11+1/2048, 11+1/1024, 11+3/2048, 11+5/256, 12-1/512]
        result = self.extra(frames, ref, len(rows))
        self.assertEqual(self.times, frames+[3.375])
        self.assertEqual([x["frame"] for x in result], frames)
        for t, row in zip(frames, result, strict=True):
            self.assertEqual(row["root"], [t*.01, .02, 0.])
            self.assertEqual(row["vertices"], [[t*.01, .03, 0.]])
        self.assertEqual(self.scene.frame_current_final, 3.375)

    def test_local_invalid_frames_rejected_before_time_change(self):
        ref = source._reference(self.scene, self.rig, self.mesh)
        t = 11+1/2048
        for frames in (None, [], [t, t], [t+1/2048, t], [11.], [12.], [True], [11+1/128],
                       [t, t+1/4096], [float("nan")], [float("inf")], [t+1.]):
            with self.subTest(frames=frames), self.assertRaises(QueryError) as ex:
                self.extra(frames, ref)
            self.assertEqual(ex.exception.code, "INVALID_ARGUMENT")
        for prior in (128, True, 129.):
            with self.subTest(prior=prior), self.assertRaises(QueryError) as ex:
                self.extra([t], ref, prior)
            self.assertEqual(ex.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(QueryError):
            self.extra([19+1/256], ref, start=19)
        self.assertFalse(self.times)

    def test_local_combined_budget_and_single_precision(self):
        ref = source._reference(self.scene, self.rig, self.mesh)
        with self.assertRaises(QueryError) as ex:
            self.extra([11+1/256], ref, prior_count=32769)
        self.assertEqual(ex.exception.code, "SOURCE_SAMPLE_LIMIT")
        self.assertEqual(ex.exception.details["samples"], 32770)
        with self.assertRaises(QueryError) as ex:
            source._extra_grid(self.scene, dict(start=11, end=12), [11+1/256], 1000, 2, 994)
        self.assertEqual(ex.exception.code, "SOURCE_SAMPLE_LIMIT")
        self.scene.frame_end = 8193
        with self.assertRaises(QueryError) as ex:
            self.extra([8192+1/2048], ref, start=8192)
        self.assertEqual(ex.exception.code, "FRAME_PRECISION")
        self.assertFalse(self.times)
        self.extra([8192+1/1024], ref, start=8192)
        self.assertEqual(self.times, [8192+1/1024, 3.375])

    def test_local_reference_checked_before_and_after(self):
        ref = source._reference(self.scene, self.rig, self.mesh)
        v = self.mesh.data.vertices[0]
        frames = [11+1/2048]
        with patch.object(v, "co", (0, 4, 0)), self.assertRaises(QueryError) as ex:
            self.extra(frames, ref)
        self.assertEqual(ex.exception.code, "STALE_PLAN")
        self.assertFalse(self.times)
        self.layer.update.side_effect = lambda: setattr(v, "co", (0, 5, 0))
        with self.assertRaises(QueryError) as ex:
            self.extra(frames, ref)
        self.assertEqual(ex.exception.code, "RESTORE_CONFLICT")
        self.assertEqual(self.times, frames+[3.375])
        self.assertEqual(v.co, (0, 5, 0))

    def test_local_timeout_during_probe_restores_original_subframe(self):
        ref = source._reference(self.scene, self.rig, self.mesh)
        with patch("BlenderTools._core.monotonic", return_value=1.) as timer:
            def expire(graph):
                timer.return_value = 20.
                check_time()
            self.mesh.evaluated_get = expire
            with time_budget(10), self.assertRaises(QueryError) as ex:
                self.extra([11+1/2048, 11+1/1024], ref)
            self.assertEqual(ex.exception.code, "TIMEOUT")
        self.assertEqual(self.times, [11+1/2048, 3.375])
        self.layer.update.assert_called_once_with()

    def test_closed_scene_time_grid_and_evaluated_geometry_in_metres(self):
        ref, samples = self.capture()
        expected = [11+i/128 for i in range(129)]
        self.assertEqual(ref["vertices"], [[0., .03, 0.]])
        self.assertEqual(ref["morph"], ref["vertices"])
        self.assertEqual(ref["weights"], [{"Root": .25, "Tip": .75}])
        self.assertEqual([s["frame"] for s in samples], expected)
        self.assertEqual(self.times, expected+[3.375])
        self.layer.update.assert_called_once_with()
        for row in samples:
            x = row["frame"]*.01
            self.assertEqual(row["root"], [x, .02, 0.])
            self.assertEqual(row["tails"]["Tip"], [x, .04, 0.])
            self.assertEqual(row["rotations"]["Tip"], [1., 0., 0., 0.])
            self.assertEqual(row["vertices"], [[x, .03, 0.]])
            self.assertEqual(row["shape"], 0.)

    def test_shape_from_graph_and_mask_refusal(self):
        basis = NS(data=[NS(co=(0, 3, 0))])
        key = NS(relative_key=basis, data=[NS(co=(1, 3, 0))], vertex_group="Root", mute=False, value=0.)
        self.mesh.data.shape_keys = block(reference_key=basis, key_blocks=[basis, key], use_relative=True,
                                          evaluated_get=lambda graph: NS(key_blocks=[basis, NS(value=.625)]))
        with self.assertRaises(QueryError):
            self.capture()
        self.assertFalse(self.times)
        key.vertex_group = ""
        ref, samples = self.capture(stride=1)
        self.assertEqual(ref["morph"], [[.01, .03, 0.]])
        self.assertEqual(samples[1]["shape"], .625)
        self.assertEqual(key.value, 0.)

    def test_unsupported_source_refused_before_changing_time(self):
        for target, name, value in (
                (self.bpy.app, "background", False), (self.bpy.data, "is_saved", True),
                (self.bpy.data, "filepath", "example.blend"), (self.bpy.context, "mode", "EDIT_MESH"),
                (self.mesh.data, "users", 2), (self.rig.data, "users", 2), (self.mesh, "library", object()),
                (self.rig.data.bones[1], "parent", None), (self.rig.data.bones[1], "bbone_segments", 2),
                (self.mesh.modifiers[0], "use_deform_preserve_volume", True),
                (self.mesh.data.vertices[0].groups[0], "weight", .2),
                (self.scene.render, "frame_map_old", 99)):
            with self.subTest(name=name), patch.object(target, name, value), self.assertRaises(QueryError):
                self.capture()
        self.assertFalse(self.times)

    def test_time_precision_range_and_work_limits(self):
        self.scene.frame_end = 1048574
        for start, end, stride in ((True, 5, 1), (5, 5, 1), (1, 5, 3), (1, 5, True),
                                   (1, 258, 16), (131072, 131073, 16)):
            with self.subTest(start=start, end=end, stride=stride), self.assertRaises(QueryError):
                self.capture(start, end, stride)
        with self.assertRaises(QueryError) as ex:
            source._grid(self.scene, dict(start=1, end=9), 16, bones=2, vertices=1000)
        self.assertEqual(ex.exception.code, "SOURCE_SAMPLE_LIMIT")
        self.assertFalse(self.times)

    def test_timeout_during_evaluation_restores_even_after_deadline(self):
        with patch("BlenderTools._core.monotonic", return_value=1.) as timer:
            def expire(graph):
                timer.return_value = 20.
                check_time()
            self.mesh.evaluated_get = expire
            with time_budget(10), self.assertRaises(QueryError) as ex:
                self.capture()
            self.assertEqual(ex.exception.code, "TIMEOUT")
        self.assertEqual(self.times, [11., 3.375])
        self.layer.update.assert_called_once_with()

    def test_partial_frame_change_restored(self):
        def interrupted(frame, *, subframe):
            self.set_frame(frame, subframe=subframe)
            if frame == 11:
                raise RuntimeError("interrupted")
        self.scene.frame_set = interrupted
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.capture()
        self.assertEqual(self.times, [11., 3.375])

    def test_leaf_translation_rejected_and_original_time_restored(self):
        original = self.rig.evaluated_get

        def translated(graph):
            result = original(graph)
            result.pose.bones["Tip"].head = (11., 4., 0.)
            return result

        self.rig.evaluated_get = translated
        with self.assertRaises(QueryError) as ex:
            self.capture()
        self.assertEqual(ex.exception.code, "UNSUPPORTED_SOURCE")
        self.assertEqual(ex.exception.details, {"frame": 11., "bone": "Tip"})
        self.assertEqual(self.times, [11., 3.375])

    def test_evaluation_time_mismatch_and_failed_recovery_reported(self):
        def shifted(frame, *, subframe):
            self.set_frame(frame, subframe=subframe)
            self.scene.frame_current_final += .125

        self.scene.frame_set = shifted
        with self.assertRaises(QueryError) as ex:
            self.capture()
        self.assertEqual(ex.exception.code, "RESTORE_CONFLICT")
        self.assertEqual(self.times, [11., 3.375])

    def test_external_time_change_is_not_overwritten(self):
        def change_time(graph):
            self.set_frame(17, subframe=.5)
            raise RuntimeError("external")
        self.mesh.evaluated_get = change_time
        with self.assertRaises(QueryError) as ex:
            self.capture()
        self.assertEqual(ex.exception.code, "RESTORE_CONFLICT")
        self.assertEqual(self.times, [11., 17.5])

    def test_changed_active_object_reported_after_time_restored(self):
        self.layer.update.side_effect = lambda: setattr(self.layer.objects, "active", self.mesh)
        with self.assertRaises(QueryError) as ex:
            self.capture(stride=1)
        self.assertEqual(ex.exception.code, "RESTORE_CONFLICT")
        self.assertEqual(self.times[-1], 3.375)
        self.assertIs(self.layer.objects.active, self.mesh)
