"""透视设备对照。覆盖与风险分别统计，留出点不参与校准。"""

from importlib.util import find_spec
import unittest

from tools import _joint_analysis as audit


@unittest.skipUnless(find_spec("numpy"), "optional device probe")
class JointAudit(unittest.TestCase):
    def test_independent_product(self):
        import numpy as np
        alpha = np.array([1., 1., 0., 0., 1.])
        for second, expected in ((alpha, .5), (1.-alpha, 0.)):
            joint, independent = audit._weights(np, alpha, second, 1., .5)
            self.assertEqual(joint[1:].mean(), expected)
            self.assertEqual(independent, .25)

    def test_signed_cancellation_and_angle(self):
        import numpy as np
        values = np.array([20., -20., 0., 0.])
        angles = np.array([3., 5., 9., 12.])
        a, n, bad = audit._integrate(np, values, angles, np.array([1., 1., 0., 0.]))
        self.assertEqual((a, n, bad), (0., 5., False))
        a, n, bad = audit._integrate(np, values, angles, np.array([1., 1., .01, 0.]))
        self.assertEqual((a, n, bad), (0., 9., True))

    def test_sparse_and_held_out(self):
        import numpy as np
        for side in audit.scene._SIDES:
            probes = audit._probes(side)
            self.assertEqual(len(set(probes)), 32)
            model = np.ones((5, side, side))
            actual = model+.75
            for x, y in probes:
                actual[0, y, x] = 1.125
            count, grouped, local = audit._profiles(side, model, actual, model, model)
            self.assertEqual(count, 32)
            self.assertEqual(grouped.offset(1.), .125)
            self.assertAlmostEqual(local.offset_at(side/2, side/2, 1.), .125)
            count, _, local = audit._profiles(side, model, actual, 0.*model, model)
            self.assertEqual(count, 0)
            self.assertIsNone(local.offset_at(0., 0., 1.))


if __name__ == "__main__":
    unittest.main()
