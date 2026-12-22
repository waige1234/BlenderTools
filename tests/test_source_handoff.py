"""从公开预检到独立交接记录的参数、边界和失败保护。"""

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _source_handoff as handoff
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError
from BlenderTools._plans import digest
from test_source_refine import reference, sample


def options(**kwargs):
    return dict(dict(angle_rad=.02, position_m=.1, skin_m=.1, shape=.1, max_keys=16), **kwargs)


def fixture():
    plan = dict(adaptive=dict(fine=options(), loose=options(position_m=4., skin_m=4.)),
                reference=dict(shape_animated=True), clips=[dict(name="Test", start=11, end=12)])
    meta = dict(name="Test", format="GLB", files={"sample.glb": "a"*64}, fps=30, fps_base=1.001,
                subdivisions=8, start=11, end=12, parents=dict(R=None, L="R"),
                heads=dict(R=[2, 3, 4], L=[2, 4, 4]), tails=dict(L=[2, 5, 4]),
                lengths=dict(L=1.), shape_animated=True)
    return plan, dict(Test=dict(meta=meta, digest=digest(meta)))


def measured():
    return reference(), [sample(i, x=max(0, 1-abs(i-8)/8)) for i in range(129)]


class SourceHandoffTests(unittest.TestCase):
    def test_preflight_rejects_invalid_profiles_before_host(self):
        args = dict(format="GLB", clips=fixture()[0]["clips"], subdivisions=8)
        for value in (False, [], {}, {"!": options()}, dict(A=options(), a=options()),
                      {"a"+str(i): options() for i in range(5)}, dict(test={"shape": .1}),
                      *(dict(test=options(**x)) for x in (
                          dict(angle_rad=True), dict(angle_rad=3.15), dict(skin_m=float("inf")),
                          dict(position_m=0), dict(shape=1e-7), dict(shape=float("nan")),
                          dict(caption=5), dict(max_keys=True), dict(max_keys=257), dict(max_keys=-1)))):
            with self.subTest(value=value):
                result = bt.batch([dict(tool="scene"),
                                   dict(tool="plan_clip_exchange", args=dict(args, adaptive=value))])
                self.assertEqual(result["phase"], "preflight")
                self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")
        for n in (None, 1, 2, 4):
            result = bt.plan_clip_exchange(**dict(args, subdivisions=n), adaptive=dict(test=options()))
            self.assertEqual(result["error"]["code"], "INVALID_ARGUMENT")

    def test_shares_capture_and_keeps_plain_record(self):
        plan, native = fixture()
        original = deepcopy((plan, native))
        with patch.object(handoff, "capture", return_value=measured()) as capture:
            results = handoff.collect(None, None, None, None, None, plan)
        capture.assert_called_once()
        records = json.loads(json.dumps(handoff.attach(native, results)))
        self.assertEqual(original, (plan, native))
        self.assertNotIn("adaptive", _metadata(native["Test"]))
        self.assertFalse(_metadata(records["loose"]["Test"])["adaptive"]["samples"])
        data = _metadata(records["fine"]["Test"])["adaptive"]
        self.assertEqual(data["stats"]["inserted"], 1)
        point, = data["samples"]
        self.assertEqual(point, dict(frame=11.0625, shape=0., root=[3., 3, 4], rotations={"L": [1, 0, 0, 0]}))

    def test_rejects_rehashed_invalid_data(self):
        plan, native = fixture()
        with patch.object(handoff, "capture", return_value=measured()):
            records = handoff.attach(native, handoff.collect(None, None, None, None, None, plan))
        meta = records["fine"]["Test"]["meta"]
        for path, value in (((), None), (("root",), "L"), (("shape",), 1), (("stride",), 16.),
                            (("stats", "probes"), 128), (("stats", "inserted"), True),
                            (("stats", "triggers", "skin_m"), 99), (("stats", "after", "shape"), .2),
                            (("options", "max_keys"), 0), (("samples", 0, "frame"), 11.125),
                            (("samples", 0, "frame"), 11.01), (("samples", 0, "shape"), True),
                            (("samples", 0, "root"), [1, 2]), (("samples", 0, "rotations"), {}),
                            (("samples", 0, "rotations", "L"), [0, 0, 0, 0])):
            bad = deepcopy(meta)
            row = bad
            for key in ("adaptive", *path)[:-1]:
                row = row[key]
            row[("adaptive", *path)[-1]] = value
            with self.subTest(path=path), self.assertRaises(QueryError) as error:
                _metadata(dict(meta=bad, digest=digest(bad)))
            self.assertEqual(error.exception.code, "INVALID_HANDOFF")

    def test_unbound_shape_and_budget_abort(self):
        plan, _ = fixture()
        ref, samples = measured()
        with patch.object(handoff, "capture", return_value=(ref, samples)):
            for code in ("SOURCE_BUDGET", "UNSUPPORTED_SOURCE"):
                plan["adaptive"]["fine"]["max_keys"] = 0
                with self.assertRaises(QueryError) as error:
                    handoff.collect(None, None, None, None, None, plan)
                self.assertEqual(error.exception.code, code)
                plan["reference"]["shape_animated"] = False
                samples[1]["shape"] = .5
