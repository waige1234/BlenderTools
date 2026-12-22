"""用纯数值快照检验独立片段，物理误差不能由事后拟合消去。"""

from copy import deepcopy
import json
import unittest

from exchange_clip_measure import verify_clip
from test_exchange_compare import fixture, split
from test_exchange_scaled import sample


def clip(factory=fixture, **params):
    state = sample(factory, **params)
    state.update(fps=24, fps_base=1)
    for row, t in zip(state["samples"], (11, 11.5, 12), strict=True):
        row["frame"] = t

    def binding(shape):
        slot = dict(target_id_type="KEY" if shape else "OBJECT")
        row = dict(owner_kind="SHAPE_KEYS" if shape else "OBJECT", slot=slot, kind="ACTIVE",
                   disabled=False, muted=0, curves=1, keys=2, shape_curves=int(shape),
                   shape_keys=2*int(shape), key_range=[11., 12.], action=dict(name="Source"))
        return dict(action_total=1, active_total=1, items=[row])

    texture = dict(size=[2, 2], pixels=[0., 1., 0., 1.]*4, space="sRGB",
                   connections=[["BSDF_PRINCIPLED", "Base Color"]])
    return dict(snapshot=state, texture=[texture], materials=dict(items=[dict(connection="OUTPUT")]),
                rig_clips=binding(False), mesh_clips=binding(True))


class ClipMeasureTests(unittest.TestCase):
    def test_original_frames_reordered_vertices_and_renamed_actions(self):
        a, b = clip(), clip(split, scale=1, factor=.01)
        for label in ("rig_clips", "mesh_clips"):
            b[label]["items"][0]["action"]["name"] = "Scene"
        before = deepcopy((a, b))
        p = verify_clip(a, b, 11, 12)
        self.assertFalse(p["issues"])
        self.assertEqual((p["frames"], p["subframes"]), (3, 1))
        self.assertAlmostEqual(p["source_diagonal_m"], 5**.5/100)
        self.assertAlmostEqual(p["physical_ratio"], 1)
        self.assertAlmostEqual(p["direction_deg"], 0)
        self.assertEqual(p["peaks"]["vertices"]["count"], 15)
        self.assertTrue(p["texture"] and p["rig_active"] and p["shape_active"])
        self.assertEqual(json.loads(json.dumps(p, allow_nan=False)), p)
        self.assertEqual((a, b), before)

    def test_unscaled_or_rotated_coordinates_fail_at_receiver(self):
        a, b = clip(), clip(scale=1, rotated=True)
        p = verify_clip(a, b, 11, 12, corrected=False)
        self.assertEqual(p["axes"], ["X", "-Z", "Y"])
        self.assertAlmostEqual(p["physical_ratio"], 100)
        self.assertAlmostEqual(p["direction_deg"], 90)
        self.assertAlmostEqual(p["root_max"], .99)
        self.assertGreater(p["morph_max"], 1)
        self.assertGreater(p["skin_max"], 1)
        with self.assertRaisesRegex(RuntimeError, "SIZE, DIRECTION"):
            verify_clip(a, b, 11, 12)

    def test_static_mirror_detects_lateral_flip_with_root_axis_unchanged(self):
        a, b = clip(), clip(mirror=True)
        p = verify_clip(a, b, 11, 12, corrected=False)
        self.assertAlmostEqual(p["physical_ratio"], 1)
        self.assertAlmostEqual(p["direction_deg"], 180)
        with self.assertRaisesRegex(RuntimeError, "DIRECTION"):
            verify_clip(a, b, 11, 12)

    def test_errors_on_subframes_do_not_change_static_correspondence(self):
        b = clip()
        middle = b["snapshot"]["samples"][1]
        middle["shape"] = .2
        middle["vertices"][3][1] += .1
        middle["tail"][1] += .2
        p = verify_clip(clip(), b, 11, 12, corrected=False)
        self.assertEqual(p["direction_deg"], 0)
        self.assertEqual(p["peaks"]["vertices"]["frame"], 11.5)
        self.assertEqual(p["peaks"]["vertices"]["index"], 3)
        self.assertEqual(p["peaks"]["vertices"]["violations"], 1)
        self.assertAlmostEqual(p["skin_max"], .001)
        self.assertAlmostEqual(p["shape_max"], .55)
        self.assertAlmostEqual(p["tail_max"], .002)
        with self.assertRaisesRegex(RuntimeError, "MOTION_SHAPE"):
            verify_clip(clip(), b, 11, 12)

    def test_real_shape_required_even_if_action_exists(self):
        b = clip()
        b["snapshot"]["morph"] = None
        b["snapshot"]["samples"][0]["shape"] = None
        p = verify_clip(clip(), b, 11, 12, corrected=False)
        self.assertIsNone(p["morph_max"])
        self.assertEqual(p["peaks"]["shape"]["count"], 2)
        with self.assertRaisesRegex(RuntimeError, "MISSING_MORPH"):
            verify_clip(clip(), b, 11, 12)

    def test_wrong_active_slots_muted_or_untrimmed_animation(self):
        for side, overrides in (
                ("rig_clips", dict(disabled=True)), ("rig_clips", dict(slot=None)),
                ("rig_clips", dict(slot=dict(target_id_type="KEY"))),
                ("rig_clips", dict(key_range=[1, 12])),
                ("mesh_clips", dict(key_range=[11, 19])), ("mesh_clips", dict(shape_curves=0)),
                ("mesh_clips", dict(muted=1)), ("mesh_clips", dict(kind="NLA"))):
            with self.subTest(owner=side, overrides=overrides), self.assertRaises(RuntimeError):
                b = clip()
                b[side]["items"][0].update(**overrides)
                verify_clip(clip(), b, 11, 12)

    def test_changed_topology_uv_weights_binding_or_frame_rate(self):
        for issue, edit in (
                ("TOPOLOGY", lambda x: x["faces"][0].reverse()),
                ("UV", lambda x: x["uv"][0][0].__setitem__(1, .02)),
                ("WEIGHTS", lambda x: x["weights"][0].update(Root=.75)),
                ("BINDING", lambda x: x.update(bound=False)),
                ("FPS", lambda x: x.update(fps_base=1.001))):
            with self.subTest(issue=issue), self.assertRaisesRegex(RuntimeError, issue):
                b = clip()
                edit(b["snapshot"])
                verify_clip(clip(), b, 11, 12)

    def test_missing_texture_or_color_connection(self):
        for edit in (lambda b: b["texture"].clear(),
                     lambda b: b["texture"][0]["pixels"].__setitem__(0, .5),
                     lambda b: b["texture"][0].update(space="Non-Color"),
                     lambda b: b["texture"][0].update(connections=[]),
                     lambda b: b["materials"]["items"][0].update(connection="UNUSED")):
            b = clip()
            edit(b)
            self.assertFalse(verify_clip(clip(), b, 11, 12, corrected=False)["texture"])
            with self.assertRaisesRegex(RuntimeError, "TEXTURE"):
                verify_clip(clip(), b, 11, 12)

    def test_no_time_slip_even_in_measurement_mode(self):
        for start, end in ((True, 12), (11., 12), (12, 11), (11, 11), (11, 13)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                verify_clip(clip(), clip(), start, end, corrected=False)
        for edit in (lambda x: x["samples"].pop(1),
                     lambda x: x["samples"][1].update(frame=11.6),
                     lambda x: x["weights"][0].update(Root=float("nan")),
                     lambda x: x.update(scale=float("inf"))):
            b = clip()
            edit(b["snapshot"])
            with self.assertRaises(ValueError):
                verify_clip(clip(), b, 11, 12, corrected=False)


if __name__ == "__main__":
    unittest.main()
