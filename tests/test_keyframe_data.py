"""双槽动作快照、独立副本和整条曲线回读的离线检查。"""

from copy import deepcopy
from types import SimpleNamespace as NS
import unittest

from BlenderTools._core import QueryError, time_budget
from BlenderTools._keyframe_data import patch_curve, points, snapshot
from test_fcurves import PATH, key


SELECTED = (-7, PATH, 2)


class Action(NS):
    def items(self):
        return self.properties.items()


class Keys(list):
    def add(self, count):
        self.extend(key(0.0, 0.0) for _ in range(count))

    def remove(self, point, *, fast):
        assert fast and point is self[-1]
        self.pop()


def motion():
    action = Action(name="Motion", session_uid=10, users=2, library=None, override_library=None, asset_data=None,
                    is_editable=True, is_evaluated=False, properties={}, pose_markers=[],
                    use_frame_range=False, frame_range=(1, 4), curve_frame_range=(1, 4), use_cyclic=False,
                    slots=[])
    bags = []
    for handle, name in ((-7, "First"), (8, "Second")):
        action.slots.append(NS(handle=handle, identifier="OB" + name, name_display=name,
                               target_id_type="OBJECT", active=handle == -7, select=False))
        group = NS(name="Hand", select=False, lock=False, mute=False, color_set="CUSTOM",
                   colors=NS(normal=[1, 0, 0], select=[0, 1, 0], active=[0, 0, 1]))
        keys = Keys([key(1, 0.5), key(4, 3)])
        keys[0].handle_right_type = "FREE"
        keys[1].handle_left_type = keys[1].handle_right_type = "AUTO_CLAMPED"
        curve = NS(id_data=action, keyframe_points=keys, data_path=PATH, array_index=2, extrapolation="LINEAR",
                   auto_smoothing="CONT_ACCEL", color_mode="CUSTOM", color=[1, 0, 0], hide=False, is_valid=True,
                   lock=False, mute=False, select=False, group=group, modifiers=[], sampled_points=[], driver=None,
                   update=lambda: None)
        bags.append(NS(slot_handle=handle, fcurves=[curve], groups=[group]))
    action.layers = [NS(name="Base", strips=[NS(type="KEYFRAME", channelbags=bags)])]
    return action


def bags(action):
    return action.layers[0].strips[0].channelbags


def curve(action, slot=0):
    return bags(action)[slot].fcurves[0]


def moved(point, delta):
    row = deepcopy(point)
    row["frame"] += delta
    for handle in ("handle_left", "handle_right"):
        row[handle][0] += delta
    return row


class KeyframeDataTests(unittest.TestCase):
    def setUp(self):
        self.source = motion()
        self.copy = deepcopy(self.source)
        self.copy.name, self.copy.session_uid, self.copy.users = "Independent", 11, 0
        self.c = curve(self.copy)
        self.original = points(self.c)

    def error(self, code, func, *args):
        with self.assertRaises(QueryError) as raised:
            func(*args)
        self.assertEqual(raised.exception.code, code)

    def test_identity_derived_range_and_manual_settings(self):
        before, blockers = snapshot(self.source)
        self.assertEqual(blockers, [])
        self.copy.frame_range, self.copy.curve_frame_range = (-5, 20), (-5, 20)
        self.assertEqual(snapshot(self.copy), (before, []))
        self.copy.use_frame_range = True
        manual = snapshot(self.copy)
        self.assertNotEqual(manual[0], before)
        self.copy.frame_range = (-5, 21)
        self.assertNotEqual(snapshot(self.copy), manual)
        self.copy.use_frame_range = False
        self.copy.use_cyclic = True
        self.assertNotEqual(snapshot(self.copy)[0], before)

    def test_exclusions_are_scoped_to_keys_of_one_slot(self):
        ignore = {SELECTED}
        protected = snapshot(self.copy, exclude=ignore)
        self.c.keyframe_points[1].select_right_handle = True
        self.assertNotEqual(snapshot(self.source), snapshot(self.copy))
        self.assertEqual(protected, snapshot(self.copy, ignore))
        for obj, field, value in (
            (curve(self.copy, 1).keyframe_points[1], "handle_left_type", "VECTOR"),
            (curve(self.copy, 1).keyframe_points[0], "select_control_point", True),
            (curve(self.copy, 1).keyframe_points[0], "period", 9.0),
            (self.copy.slots[1], "active", True), (self.copy.layers[0], "name", "Renamed"),
            (self.c.group, "lock", True), (self.c.group.colors, "active", [1, 1, 1]),
            (self.c, "auto_smoothing", "NONE"), (self.c, "extrapolation", "CONSTANT"),
            (self.c, "color", [0, 1, 0]), (self.c, "array_index", 1),
        ):
            with self.subTest(field=field):
                old = getattr(obj, field)
                setattr(obj, field, value)
                self.assertNotEqual(snapshot(self.copy, ignore), protected)
                setattr(obj, field, old)
        self.copy.slots.reverse()
        self.assertNotEqual(snapshot(self.copy, ignore), protected)

    def test_blockers_cover_other_slot_and_uneditable_layouts(self):
        other = curve(self.copy, 1)
        other.modifiers.append(NS(type="CYCLES"))
        other.sampled_points.append(NS(co=(1, 2)))
        other.driver = NS()
        self.copy.properties["marker"] = 2
        self.copy.asset_data = NS()
        self.copy.pose_markers = [NS(name="A", frame=2, select=False, camera=None)]
        self.copy.layers[0].strips.append(NS(type="UNKNOWN"))
        bags(self.copy)[0].fcurves.append(self.c)
        bags(self.copy)[1].slot_handle = 3
        _, blockers = snapshot(self.copy, {SELECTED})
        self.assertEqual(set(blockers), {"FCURVE_MODIFIERS", "SAMPLED_POINTS", "FCURVE_DRIVER",
                                         "ACTION_PROPERTIES", "ACTION_ASSET", "ACTION_MARKERS",
                                         "ACTION_LAYOUT", "DUPLICATE_CURVE", "INVALID_SLOT"})
        self.source.layers.clear()
        self.assertEqual(snapshot(self.source)[1], ["ACTION_LAYOUT"])

    def test_grow_and_shrink_with_free_handles_and_recalculated_auto(self):
        first, last = self.original
        plan = [first, moved(first, 1.25), last]
        baseline = snapshot(self.source)

        def update():
            self.c.keyframe_points[-1].handle_left = (3.25, 2.5)
            self.c.keyframe_points[-1].handle_right = (4.25, 3.5)

        self.c.update = update
        written = patch_curve(self.c, plan)
        self.assertEqual(written, points(self.c))
        self.assertEqual(written[:2], plan[:2])
        self.assertEqual(written[1]["handle_left"], [1.75, -0.5])
        self.assertEqual(written[1]["handle_right"], [3.25, 2.5])
        self.assertNotEqual(written[2]["handle_left"], last["handle_left"])
        self.assertEqual(self.original, points(curve(self.source)))
        self.assertEqual(snapshot(self.source), baseline)
        self.assertNotEqual(snapshot(self.copy), baseline)
        self.assertEqual(snapshot(self.copy, {SELECTED}), snapshot(self.source, {SELECTED}))
        self.c.update = lambda: None
        self.assertEqual(patch_curve(self.c, self.original), self.original)
        self.assertEqual(snapshot(self.copy), baseline)

    def test_every_written_key_is_verified_after_update(self):
        for prop, value in (("co", (1.5, 2)), ("select_left_handle", False), ("handle_right", (8, 9)),
                            ("interpolation", "LINEAR"), ("easing", "EASE_OUT"), ("type", "KEYFRAME"),
                            ("amplitude", 7), ("back", 8), ("period", 9), ("handle_left_type", "AUTO")):
            with self.subTest(prop=prop):
                self.c.update = lambda: setattr(self.c.keyframe_points[0], prop, value)
                self.error("CHANGE_MISMATCH", patch_curve, self.c, self.original)
        self.c.update = self.c.keyframe_points.pop
        self.error("CHANGE_MISMATCH", patch_curve, self.c, self.original)

    def test_prewrite_checks_do_not_modify_live_or_invalid_curves(self):
        before = snapshot(self.source)
        plan = [moved(self.original[0], 2)]
        self.error("CHANGE_MISMATCH", patch_curve, curve(self.source), plan)
        self.assertEqual(snapshot(self.source), before)
        for attr, value in (("is_evaluated", True), ("library", NS()), ("override_library", NS()),
                            ("is_editable", False)):
            old = getattr(self.copy, attr)
            setattr(self.copy, attr, value)
            self.error("CHANGE_MISMATCH", patch_curve, self.c, plan)
            setattr(self.copy, attr, old)
        for invalid in (list(reversed(plan + self.original)), [plan[0], plan[0]], [{}],
                        [dict(plan[0], frame=float("nan"))], [dict(plan[0], handle_left=[0])]):
            self.error("INVALID_RESULT", patch_curve, self.c, invalid)
        self.assertEqual(points(self.c), self.original)
        with time_budget(1e-12):
            self.error("TIMEOUT", patch_curve, self.c, plan)
        self.assertEqual(points(self.c), self.original)
        self.c.keyframe_points[0].handle_left = (float("inf"), 0)
        self.error("INVALID_RESULT", points, self.c)
