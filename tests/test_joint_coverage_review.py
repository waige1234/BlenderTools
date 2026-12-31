"""独立子位置积分的已知解和实机回执防误判。"""

import unittest

from tools.review_atlas_joint_coverage import _integrate, _inside, _transmit, _weights, review


class JointReference(unittest.TestCase):
    def test_correlated_and_opposite_masks(self):
        opaque = (1., 0., 0.)
        clear = (1., 1., 1.)
        modes = ("CLIP", "CLIP")
        self.assertEqual(_integrate([opaque, clear], opaque, modes), (0., .25, .5))
        opposite = [(1., 0., 1.), (1., 1., 0.)]
        self.assertEqual(_integrate(opposite, opposite[0], modes), (0., .25, 0.))

    def test_continuous_transmission(self):
        self.assertEqual(_transmit(.5/.7, "CLIP"), 1.)
        self.assertAlmostEqual(_transmit(.5, "BLEND"), .65)
        values = [(1., .5, .5), (1., 1., 1.)]
        self.assertEqual(_integrate(values, values[0], ("BLEND", "BLEND")), (.25, .25, .625))

    def test_joint_geometry_with_missed_center(self):
        self.assertTrue(_inside(0., 0., 4))
        self.assertFalse(_inside(0., 4., 4))
        rows = _weights(("silhouette", 48, "TRILINEAR"))
        self.assertEqual(rows["center"], rows["independent"])
        self.assertEqual(rows["center"][88, 64], 0.)
        self.assertEqual(rows["joint"][88, 64], .25)
        self.assertEqual(rows["joint"][88, 39], 1/16)
        self.assertEqual(sum(rows["joint"].values()), 48**2)
        self.assertEqual(sum(0 < w < 1 for w in rows["joint"].values()), 192)

    def test_old_extension_and_joint_edge(self):
        values = [(1., 1., 0.), (1., 1., 1.)]
        self.assertEqual(_integrate(values, values[0], ("CLIP", "CLIP"), 1.), (0., 1., .5))

    def test_invalid_identity_or_restore(self):
        record = dict(target_uid=1, panel_uid=2, extra_uid=2, layer_uids=[4, 5, 6, 7],
                      pid=1, version="5", build="x", restored=False)
        with self.assertRaises(RuntimeError):
            review(None, record)
        record["extra_uid"] = 3
        with self.assertRaises(RuntimeError):
            review(None, record)


if __name__ == "__main__":
    unittest.main()
