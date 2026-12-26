"""离线构造分槽动作，检查真实键与连续段的归属及受限包络。"""

import unittest
from types import SimpleNamespace as NS

from BlenderTools import _corner_ownership as owner, _clip_envelopes as envelopes
from BlenderTools._core import QueryError


def curve(index, keys):
    return NS(data_path="path", array_index=index, is_valid=True, mute=False, modifiers=[], sampled_points=[],
              keyframe_points=[NS(co=p, interpolation="LINEAR") for p in keys])


class Ownership(unittest.TestCase):
    def setUp(self):
        self.c = curve(0, [(1., 0.), (1.25, 1.), (2., 0.), (2.125, 1.), (2.25, 0.)])
        self.bag = NS(slot_handle=7, fcurves=[self.c])
        other = NS(slot_handle=3, fcurves=[curve(0, [(1.125, 100.)])])
        slot = NS(handle=7, target_id_type="OBJECT", identifier="OBBound")
        action = NS(name="Bound", session_uid=21, library=None, slots=[NS(handle=3), slot],
                    layers=[NS(name="L", strips=[NS(channelbags=[other, self.bag])])])
        self.binding = NS(action=action, action_slot=slot)
        self.row = dict(action=owner._ref(action), slot=owner._slot(self.binding))
        self.handoff = dict(meta=dict(name="A", start=1, end=3, adaptive=dict(options=dict(neighbors="WINDOW"))),
                            digest="x")

    def report(self):
        pose = owner._scan(self.binding, self.row, {"path": "Arm"}, 1, 3, None)
        return dict(name="A", scene_range=[1, 3], pose=pose, scale=1.,
                    **owner._classify(pose["channels"], 1, 3))

    def test_other_slot_does_not_claim_sample(self):
        result = self.report()
        channel, = result["pose"]["channels"]
        self.assertEqual(channel["linear"], [1.125])
        self.assertEqual(channel["holds"], [1.25])
        self.assertEqual(result["pulse_centers"], [2.125])
        self.assertEqual(owner.resolve(owner.bind(result, self.handoff), self.handoff),
                         (1., [2.125], result["corner_frames"]))

    def test_different_components_conflict(self):
        self.bag.fcurves.append(curve(1, [(1., 0.), (1.125, 1.), (1.25, 1.)]))
        result = self.report()
        self.assertEqual(result["conflicts"], [dict(bone="Arm", frame=1.125)])
        with self.assertRaises(QueryError):
            owner.resolve(owner.bind(result, self.handoff), self.handoff)

    def test_missing_bracket_is_not_linear(self):
        self.bag.fcurves.append(curve(1, [(1.25, 1.), (3., 0.)]))
        result = self.report()
        self.assertEqual(result["pose"]["channels"][1]["linear"], [])
        self.assertTrue(result["conflicts"])

    def test_stale_binding(self):
        self.binding.action_slot.handle = 3
        with self.assertRaises(QueryError):
            self.report()

    def test_unsupported_curves(self):
        for field, bad in (("mute", True), ("is_valid", False), ("modifiers", [1]), ("sampled_points", [1]),
                           ("data_path", "other")):
            old = getattr(self.c, field)
            setattr(self.c, field, bad)
            with self.assertRaises(QueryError):
                self.report()
            setattr(self.c, field, old)
        self.c.keyframe_points[1].interpolation = "BEZIER"
        with self.assertRaises(QueryError):
            self.report()

    def test_duplicate_curve_or_time(self):
        self.bag.fcurves.append(self.c)
        with self.assertRaises(QueryError):
            self.report()
        self.bag.fcurves.pop()
        self.c.keyframe_points.reverse()
        with self.assertRaises(QueryError):
            self.report()

    def test_cross_clip_and_changed_assignment(self):
        r = owner.bind(self.report(), self.handoff)
        with self.assertRaises(QueryError):
            owner.resolve(r, dict(self.handoff, digest="y"))
        r["report"]["corner_frames"][0]["linear"] = []
        with self.assertRaises(QueryError):
            owner.resolve(r, self.handoff)

    def test_pack_preserves_order_endpoints_and_plateau(self):
        spans = [(1., 2., 0., -1.), (1., 4., 1., 3.), (2., 4., 2., 2.), (1.9, 2.1, 0., 3.)]
        self.assertEqual(envelopes.pack(spans), [[1., 4., [[1., -1.], [2., 3.], [4., 2.]]],
                                                  [1.9, 2.1, [[1.9, 3.]]]])
        with self.assertRaises(QueryError):
            envelopes.pack([spans[0], spans[2]])
