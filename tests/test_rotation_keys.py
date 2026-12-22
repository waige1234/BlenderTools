"""独立复读校时时刻、四轴插入和非目标保护。"""

from copy import deepcopy
from math import cos, pi, sin
from struct import pack, unpack
import unittest

from exchange_rotation_keys import verify_keys


def _single(x):
    return unpack("f", pack("f", x))[0]


def sample():
    # 同一片段在两个时钟下各有 65 个键。首个间隔沿四维正交的两个向量转动。
    step = .2502500116825104
    timing = dict(count=65, curves=6, keys=6*65, received_range=[88., 152.], received_step=1.,
                  target_range=[88*step, 152*step], target_step=step)
    target = [_single((88+i)*step) for i in range(65)]

    def values(t):
        a = min(t, 1.)*pi/6
        return [.8*cos(a), .6*cos(a), -.6*sin(a), .8*sin(a), t/64, 1-t/64]

    channels = [("rig", 'pose.bones["Tip"].rotation_quaternion', i) for i in range(4)]
    channels += [("rig", 'pose.bones["Root"].location', 0), ("shape", 'key_blocks["Rise"].value', 0)]
    base = [dict(owner=owner, path=path, index=i,
                 keys=[[frame, _single(values(j)[k]), "LINEAR"] for j, frame in enumerate(target)])
            for k, (owner, path, i) in enumerate(channels)]
    original = deepcopy(base)
    for row in original:
        for j, key in enumerate(row["keys"]):
            key[0] = 88.+j
    current = deepcopy(base)
    for j in range(1, 8):
        frame = _single(target[0]+j/8*(target[1]-target[0]))
        t = (frame-target[0])/(target[1]-target[0])
        for k in range(4):
            current[k]["keys"].insert(j, [frame, _single(values(t)[k]), "LINEAR"])
    timing["rotation"] = dict(inserted=7, scalar_keys=28)
    return original, base, current, timing


class RotationKeysTests(unittest.TestCase):
    def test_three_levels_measured_by_stored_time(self):
        original, base, current, timing = sample()
        current.reverse()
        before = deepcopy((original, base, current, timing))
        result = verify_keys(original, base, current, timing)
        self.assertEqual(result["original"], 390)
        self.assertEqual(result["scalar_keys"], 28)
        self.assertEqual(result["inserted"], 7)
        self.assertLess(result["max_rad"], 2e-7)
        self.assertEqual(before, (original, base, current, timing))

    def test_reference_and_loose_tolerance(self):
        original, base, current, timing = sample()
        expected = dict(inserted=0, scalar_keys=0, original=390, max_rad=0.)
        timing.pop("rotation")
        self.assertEqual(verify_keys(original, base, base, timing), expected)
        with self.assertRaises(ValueError):
            verify_keys(original, base, current, timing)
        timing.update(rotation=dict(inserted=0, scalar_keys=0))
        self.assertEqual(verify_keys(original, base, base, timing), expected)

    def test_report_and_identity_mismatch(self):
        original, base, current, timing = sample()
        for change in (dict(count=66), dict(curves=7), dict(keys=418), dict(target_step=.25),
                       dict(rotation=dict(inserted=7, scalar_keys=28, depth=2)),
                       dict(rotation=dict(inserted=6, scalar_keys=28)), dict(rotation=dict(inserted=7, scalar_keys=26))):
            with self.assertRaises(ValueError):
                verify_keys(original, base, current, dict(timing, **change))
        for change in (lambda x: x.pop(), lambda x: x.pop(0), lambda x: x.append(x[0]),
                       lambda x: x[0].update(index=4), lambda x: x[4].update(owner="shape")):
            wrong = deepcopy(current)
            change(wrong)
            with self.assertRaises(ValueError):
                verify_keys(original, base, wrong, timing)

    def test_preserve_pose_shape_root_and_each_axis(self):
        for table, channel, index, field, delta in ((0, 0, 0, 0, .001), (1, 1, 0, 0, 1e-6),
                                                    (2, 1, 0, 0, 1e-6), (2, 2, 9, 1, .0001),
                                                    (0, 4, 1, 1, .01), (2, 4, 1, 1, .01), (2, 5, 2, 1, .01),
                                                    (2, 3, 2, 0, 1e-6), (2, 0, 2, 1, float("nan"))):
            args = sample()
            args[table][channel]["keys"][index][field] += delta
            with self.assertRaises(ValueError):
                verify_keys(*args)
        args = sample()
        args[2][0]["keys"][2][2] = "BEZIER"
        with self.assertRaises(ValueError):
            verify_keys(*args)
        for change in (lambda x: x[3]["keys"].pop(1),
                       lambda x: x[4]["keys"].insert(1, x[0]["keys"][1])):
            args = sample()
            change(args[2])
            with self.assertRaises(ValueError):
                verify_keys(*args)

    def test_missing_parent_midpoint_despite_matching_counts(self):
        original, base, current, timing = sample()
        for row in current[:4]:
            row["keys"].pop(4)
        timing["rotation"].update(inserted=6, scalar_keys=24)
        with self.assertRaisesRegex(ValueError, "中点"):
            verify_keys(original, base, current, timing)

    def test_reject_sign_flip_wrong_orientation_norm_and_off_grid(self):
        for change in ("sign", "swap", "scale", "off_grid", "outside"):
            args = sample()
            rows = [c["keys"] for c in args[2][:4]]
            if change == "swap":
                rows[0][1][1], rows[1][1][1] = rows[1][1][1], rows[0][1][1]
            for row in rows:
                if change == "sign":
                    row[1][1] *= -1
                if change == "scale":
                    row[1][1] *= 1.01
                if change == "off_grid":
                    row[1][0] += .001
                if change == "outside":
                    point = row.pop(1)
                    point[0] = row[-1][0]+.03125
                    row.append(point)
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_keys(*args)
