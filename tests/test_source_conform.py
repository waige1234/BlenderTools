"""补采姿势跨静止轴、场景单位和绝对时钟的换算及保护。"""

from copy import deepcopy
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from BlenderTools import _action_conform as conform
from BlenderTools._core import QueryError
from BlenderTools._keyframe_data import points, snapshot
from test_action_conform import _RotationCurve, _SortedKeys, _meta, _sample
from test_fcurves import key
from test_keyframe_data import bags, curve


class _World:
    def __matmul__(self, local):
        # 0.01 倍缩放并平移，模拟导入器保留的对象级变换。
        return [[v*.01 for v in row] + [i+2] for i, row in enumerate(local)] + [[0, 0, 0, 1]]


def _pose(name, parent=None, *, rotated=True):
    axes = [[0, -1, 0], [1, 0, 0], [0, 0, 1]] if rotated else [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    return NS(name=name, parent=parent, path_from_id=lambda prop: f'pose.bones["{name}"].{prop}',
              bone=NS(matrix_local=axes, use_local_location=True), constraints=[], rotation_mode="QUATERNION",
              lock_rotation_w=False, lock_rotation=[False]*3, lock_location=[False]*3,
              scale=[1.]*3, location=[0.]*3, rotation_quaternion=[1., 0., 0., 0.])


def _curve(template, path, i, value):
    c = _RotationCurve(**vars(template))
    c.data_path, c.array_index = path, i
    c.keyframe_points = _SortedKeys()
    for t in range(88, 121):
        point = key(t, value)
        point.interpolation = "LINEAR"
        c.keyframe_points.append(point)
    return c


def _point(t):
    q = [.75**.5, .5, 0., 0.]
    return dict(frame=t, root=[.0198, .0301, .0403], shape=.7,
                rotations={"Leaf": [-v for v in q], "Side": q})


class SourceConformTests(unittest.TestCase):
    def setUp(self):
        self.rig, self.mesh, self.act = _sample()
        rig = self.rig
        rig.users_scene[0].unit_settings = NS(scale_length=.01)
        rig.scale, rig.location = [.01]*3, [2., 3., 4.]
        rig.rotation_euler, rig.rotation_quaternion = [0.]*3, [1., 0., 0., 0.]
        rig.matrix_world = _World()
        rig.data = NS(pose_position="POSE")
        self.root = _pose("Root")
        self.leaf = _pose("Leaf", self.root)
        side = _pose("Side", self.root, rotated=False)
        rig.pose = NS(bones=[self.root, self.leaf, side])
        template = curve(self.act)
        self.curves = [_curve(template, self.root.path_from_id("location"), i, 0.) for i in range(3)]
        for bone in (self.leaf, side):
            self.curves.extend(_curve(template, bone.path_from_id("rotation_quaternion"), i, float(i == 0))
                               for i in (3, 1, 2, 0))
        self.curves.append(_curve(template, "scale", 1, .01))
        bags(self.act)[0].fcurves = self.curves
        keys = self.mesh.data.shape_keys
        keys.reference_key = NS(name="Basis")
        self.block = NS(lock_shape=False, mute=False, slider_min=0., slider_max=1.,
                        relative_key=keys.reference_key, vertex_group="",
                        path_from_id=lambda prop: 'key_blocks["Rise"].'+prop)
        keys.key_blocks, keys.use_relative = [keys.reference_key, self.block], True
        self.mesh.show_only_shape_key = False
        self.shape = _curve(curve(self.act, 1), self.block.path_from_id("value"), 0, 0.)
        bags(self.act)[1].fcurves = [self.shape]
        self.samples = [_point(11+1/128), _point(11+5/128), _point(14+7/16)]
        self.meta = _meta(end=15, subdivisions=8, adaptive=dict(root="Root", shape=True,
                                                               samples=self.samples, stride=16))

    def plan(self, rate=60, rotation=None):
        return conform._analyze(self.rig, self.mesh, self.meta, rate, rotation)

    def test_world_units_axis_sign_and_synchronized_seconds(self):
        original = snapshot(self.act)
        plan, _, groups = self.plan()
        self.assertEqual(snapshot(self.act), original)
        report = plan["adaptive"]
        self.assertEqual((report["inserted"], report["scalar_keys"]), (3, 36))
        self.assertEqual(report, self.plan()[0]["adaptive"])
        extras = groups[self.act.session_uid]["additions"]
        self.assertEqual(len(extras), 12)
        times = [conform._single(p["frame"]*2.002) for p in self.samples]
        for path, slot, values in (
            (self.root.path_from_id("location"), -7, [1., 2., 3.]),
            (self.leaf.path_from_id("rotation_quaternion"), -7, [.75**.5, 0., -.5, 0.]),
            (self.rig.pose.bones[2].path_from_id("rotation_quaternion"), -7, [.75**.5, .5, 0., 0.]),
            (self.shape.data_path, 8, [.7]),
        ):
            for i, expected in enumerate(values):
                column = extras[slot, path, i]
                self.assertEqual(list(column), times)
                for value in column.values():
                    self.assertAlmostEqual(value, expected)
        self.samples[0]["shape"] = .5
        self.assertNotEqual(report["digest"], self.plan()[0]["adaptive"]["digest"])

    def test_copy_preserves_baseline_and_unused_slot(self):
        self.meta["shape_animated"] = self.meta["adaptive"]["shape"] = False
        self.mesh.data.shape_keys = None
        for p in self.samples:
            p["shape"] = 0.
        original = snapshot(self.act)
        report, _, groups = self.plan()
        self.assertEqual(report["adaptive"]["scalar_keys"], 33)
        group = groups[self.act.session_uid]
        duplicate = deepcopy(self.act)
        duplicate.session_uid, duplicate.users = 11, 0
        self.act.copy = lambda: duplicate
        with patch.object(conform, "isolated"):
            copy = conform._prepare(None, self.act, group)
        self.assertEqual(snapshot(self.act), original)
        self.assertEqual(points(curve(copy, 1)), points(self.shape))
        for c in bags(copy)[0].fcurves:
            expected = group["changes"][-7, c.data_path, c.array_index]
            retained = {r["frame"] for r in expected}
            self.assertEqual([r for r in points(c) if r["frame"] in retained], expected)
            self.assertEqual(len(c.keyframe_points), 33 if c.data_path == "scale" else 36)

    def test_empty_samples_and_mutually_exclusive_correction(self):
        self.samples.clear()
        plan, _, groups = self.plan()
        self.assertEqual(plan["adaptive"]["scalar_keys"], 0)
        self.assertEqual(groups[self.act.session_uid]["additions"], {})
        with self.assertRaises(QueryError) as error:
            self.plan(rotation=dict(tolerance=.01, max_keys=32, max_depth=2))
        self.assertEqual(error.exception.code, "INVALID_ARGUMENT")

    def test_unsupported_binding_or_curve(self):
        for obj, attr, value in (
            (self.rig.data, "pose_position", "REST"), (self.root, "lock_location", [True]*3),
            (self.root.bone, "use_local_location", False), (self.leaf, "lock_rotation_w", True),
            (self.leaf, "rotation_mode", "XYZ"), (self.leaf, "parent", None),
            (self.leaf, "scale", [1., 1., 1.1]), (self.leaf, "location", [0., .2, 0.]),
            (self.leaf.bone, "matrix_local", [[1, 0, 0], [0, 1, 0], [0, 0, -1]]),
            (self.curves[2], "lock", True), (self.curves[0], "data_path", "rotation_euler"),
            (self.curves[4], "array_index", 8), (self.curves[-1].keyframe_points[-1], "co", (120, .1)),
            (self.curves[1].keyframe_points[3], "interpolation", "BEZIER"),
            (self.shape.keyframe_points[3], "interpolation", "CONSTANT"),
            (self.shape, "data_path", 'key_blocks["Other"].value'),
            (self.block, "lock_shape", True), (self.block, "mute", True),
            (self.block, "relative_key", NS(name="Other")), (self.block, "vertex_group", "Mask"),
            (self.mesh.data.shape_keys, "reference_key", NS(name="Other")),
            (self.mesh, "show_only_shape_key", True), (self.block, "slider_max", .5),
        ):
            with self.subTest(field=attr), patch.object(obj, attr, value), self.assertRaises(QueryError):
                self.plan()

    def test_static_bezier_and_discontinuous_rotation_in_unprobed_interval(self):
        static = self.curves[-1].keyframe_points[8]
        static.handle_right_type = "FREE"
        static.handle_right = [96.3, 200.]
        with patch.object(static, "interpolation", "BEZIER"), self.assertRaises(QueryError) as caught:
            self.plan()
        self.assertEqual(caught.exception.code, "ADAPTIVE_CHANNELS")
        self.curves[6].keyframe_points[24].co = (112, -1.)
        with self.assertRaises(QueryError) as caught:
            self.plan()
        self.assertEqual(caught.exception.code, "ADAPTIVE_ROTATION")

    def test_invalid_samples_time_precision_and_rotation(self):
        for field, value in (("frame", 11.), ("frame", 11.125), ("frame", 11+1/256), ("frame", 11+5/128),
                             ("frame", 11+7/128), ("root", [0., 0., float("nan")]), ("shape", float("inf")),
                             ("rotations", {}), ("rotations", dict(Leaf=[0., 0., 0., 0.], Side=[1., 0., 0., 0.]))):
            with self.subTest(field=field, value=value), patch.dict(self.samples[0], {field: value}):
                with self.assertRaises(QueryError):
                    self.plan()
        with self.assertRaises(QueryError) as caught:
            self.plan(rate=.1)
        self.assertEqual(caught.exception.code, "FRAME_PRECISION")
        self.curves[6].keyframe_points[1].co = (89, -1.)
        with self.assertRaises(QueryError) as caught:
            self.plan()
        self.assertEqual(caught.exception.code, "ADAPTIVE_ROTATION")
