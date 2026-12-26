"""补采的存键时刻与实测值分开检查，校时原键和非目标通道保持逐项相等。"""

from copy import deepcopy
from math import floor
import unittest

import exchange_adaptive_keys as review


class AdaptiveKeyTests(unittest.TestCase):
    def test_clock_and_world_pose_read_at_written_key(self):
        source = 30/1.0010000467300415
        t = 14+25/131072
        at = review._single(t/source*240)
        request = t*(240/source)
        host = review._single(floor(request)+review._single(request-floor(request)))
        rotation = [1., 0., 0., 0.]
        sample = dict(frame=t, root=[.05, 0., 0.], rotations=dict(Tip=rotation, Side=rotation), shape=.5)
        adaptive = dict(stats=dict(neighbors=dict(target_rate=240.)), samples=[sample])
        row = dict(frame=t, received_frame=request, evaluated_frame=host, root=[5., 0., 0.],
                   pose={k: dict(rotation=rotation) for k in sample["rotations"]}, shape=.5)
        snap = dict(scale=.01, samples=[row], fps=240, fps_base=1.)
        current = {review._SHAPE: {at: .5}}

        def verify(snapshot=snap, frame=at):
            review._measured(snapshot, current, adaptive, [frame], source_rate=source)

        verify()
        for change in (dict(received_frame=host), dict(evaluated_frame=host+.00001),
                       dict(root=[5.1, 0., 0.]), dict(shape=.499),
                       dict(pose=dict(row["pose"], Side=dict(rotation=[0., 0., 0., 1.])))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(dict(snap, samples=[dict(row, **change)]))
        with self.assertRaisesRegex(ValueError, "时钟"):
            verify(frame=at+.0002)
        with self.assertRaisesRegex(ValueError, "帧率"):
            verify(dict(snap, fps=120))

    def test_exact_target_channels_and_original_keys(self):
        other = ("rig", 'pose.bones["Root"].scale', 0)
        base = {c: {1.: 0., 2.: 0.} for c in (*review._TARGETS, other)}
        for axis in (review._SIDE[0], review._keys._TIP[0]):
            base[axis] = {1.: 1., 2.: 1.}
        current = {c: {1.: d[1.], 1.25: d[1.], 2.: d[2.]} for c, d in base.items()}
        del current[other][1.25]
        timing = dict(owners=[dict(slot_handle=1), dict(slot_handle=2)])

        def inspect(channels):
            return review._schedule(base, channels, [1.25], timing)

        self.assertEqual(len(inspect(current)), 12)
        for target in (*review._TARGETS, other):
            for t in (1., 1.25):
                changed = deepcopy(current)
                if t == 1.25 and target != other:
                    del changed[target][t]
                else:
                    changed[target][t] = .001
                with self.subTest(target=target, t=t), self.assertRaises(ValueError):
                    inspect(changed)
