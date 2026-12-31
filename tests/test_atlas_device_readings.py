"""同一批屏幕位置的设备可见性、层级残差与误报漏检。"""

import unittest

from BlenderTools._atlas_device_readings import compare_devices, validate_devices
from BlenderTools._core import QueryError, time_budget


def _sample(x, weight=1., level=1., status="PASS"):
    return dict(pixel=[x, 0], hit=weight > 0, weight=weight, lod=level,
                bleed=dict(status="FAIL", composite=dict(status=status)))


def _reading(x, weight=1., lod=1., **kwargs):
    return dict(pixel=[x, 0], weight=weight, lod=lod, **kwargs)


def _devices(*rows, maps=True):
    return validate_devices([dict(name="Test", samples=rows)], [(x, 0) for x in range(len(rows))],
                            (4, 8), object() if maps else None)


class DeviceReadings(unittest.TestCase):
    def test_empty_is_backward_compatible(self):
        result = validate_devices([], [(0, 0), (0, 0)], (1, 1), None)
        self.assertEqual(compare_devices(result, []), [])

    def test_identity_and_bounds(self):
        one = dict(name="A", samples=[_reading(0)])
        two = dict(name="B", samples=[_reading(0), _reading(1)])
        valid = [(0, 0)]
        for devices, probes in ((None, valid), ([one]*2, valid), ([dict(one, name=" ")], valid),
                                ([dict(one, extra=2)], valid), ([dict(one, samples=None)], valid),
                                ([dict(one, name=str(i)) for i in range(9)], valid), ([one], []),
                                ([two], valid*2), ([two], valid), ([two], [(0, 0), (7, 0)])):
            with self.subTest(devices=devices), self.assertRaises(QueryError) as caught:
                validate_devices(devices, probes, (8, 8), None)
            self.assertEqual(caught.exception.code, "INVALID_ARGUMENT")
        with self.assertRaises(QueryError):
            _devices(_reading(0), _reading(0))

    def test_reading_types(self):
        for args in (dict(pixel=(False, 0)), dict(pixel=[0., 0]), dict(pixel=None), dict(pixel=[[0], 0]),
                     dict(weight=1.01), dict(weight=-1), dict(weight=True), dict(weight=float("nan")),
                     dict(lod=4), dict(lod=-1), dict(lod=None), dict(lod=True), dict(lod=float("inf")),
                     dict(weight=0, lod=-1), dict(failed=1), dict(failed=None), dict(foo=1)):
            with self.subTest(args=args), self.assertRaises(QueryError):
                _devices(_reading(0) | args)
        with self.assertRaises(QueryError):
            _devices(_reading(0, failed=False), maps=False)
        with self.assertRaises(QueryError):
            _devices(dict(pixel=[0, 0], weight=1))

    def test_order_and_snapshot(self):
        a, b = _reading(0, .5, 1.25), _reading(1, .75, .75)
        probes = [[0, 0], [1, 0]]
        groups = [dict(name="A", samples=[b, a]), dict(name="B", samples=[_reading(0), _reading(1)])]
        frozen = validate_devices(groups, probes, (8, 4), None)
        a["lod"] = 0
        b["pixel"].clear()
        probes.reverse()
        groups.clear()
        first, second = compare_devices(frozen, [_sample(1), _sample(0)])
        self.assertEqual((first["name"], second["name"]), ("A", "B"))
        self.assertEqual(first["weight"], dict(count=2, range=[-.5, -.25], mean=-.375, max_abs=.5, pixel=[0, 0]))
        self.assertEqual(first["lod"], dict(count=2, range=[-.25, .25], mean=0, max_abs=.25, pixel=[0, 0]))
        self.assertEqual(second["weight"]["max_abs"], 0.)
        self.assertEqual(first["classification"]["unreported"], 2)

    def test_classification_denominators(self):
        # 四种混淆矩阵结果，以及无参考、未报告、模型未命中、设备未命中和双方未命中。
        devices = _devices(_reading(0, failed=False), _reading(1, failed=False),
                           _reading(2, failed=True), _reading(3, failed=True),
                           _reading(4, failed=False), _reading(5),
                           _reading(6, failed=True), _reading(7, 0., None), _reading(8, 0., None))
        result, = compare_devices(devices, [_sample(0), _sample(1, status="FAIL"),
                                            _sample(2), _sample(3, status="FAIL"),
                                            _sample(4, status="NO_REFERENCE"), _sample(5),
                                            _sample(6, 0.), _sample(7), _sample(8, 0.)])
        self.assertEqual(result["classification"],
                         dict(compared=4, missed=1, false_positives=1, true_positives=1, true_negatives=1,
                              unmatched=3, no_reference=1, unreported=1))
        self.assertEqual((result["model_visible"], result["device_visible"]), (7, 7))
        self.assertEqual(result["weight"]["count"], 9)
        self.assertEqual(result["lod"]["count"], 6)
        self.assertEqual(result["visibility_mismatches"], 2)
        self.assertEqual(result["mismatch_pixels"], [[6, 0], [7, 0]])

    def test_no_joint_visibility_or_missing_sample(self):
        devices = _devices(_reading(0, 0., None))
        result, = compare_devices(devices, [_sample(0)])
        self.assertEqual(result["lod"], dict(count=0, range=None, mean=None, max_abs=None, pixel=None))
        self.assertEqual(result["classification"]["compared"], 0)
        with self.assertRaises(QueryError) as caught:
            compare_devices(devices, [])
        self.assertEqual(caught.exception.code, "INVALID_RESULT")
        with self.assertRaises(QueryError) as caught, time_budget(1.e-30):
            compare_devices(devices, [_sample(0)])
        self.assertEqual(caught.exception.code, "TIMEOUT")


if __name__ == "__main__":
    unittest.main()
