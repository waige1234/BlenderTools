"""以独立的接收端中点误差检验预警定位和截断时的分类。"""

from copy import deepcopy
import json
import unittest

from exchange_platform_metrics import compare
from exchange_side_metrics import midpoint_changes


_LIMITS = dict(angle_rad=1., position_m=1., skin_m=1., shape=1.)


def _report(*examples):
    return dict(count=len(examples), examples=list(examples), truncated=False)


def _range(a, b, *keys):
    row = dict(scene_range=[a, b], midpoint=(a+b)/2)
    if keys:
        row["metrics"] = list(keys)
    return row


def _sample():
    middle = [1.25, 1.75, 2.5, 3.5, 4.5, 5.5]
    data = {t: dict(angle_rad=0., root_m=0., tail_m=0., skin_m=0., shape=0.) for t in middle}
    data[1.75]["skin_m"] = 5.
    data[2.5]["tail_m"] = 2.
    data[3.5]["angle_rad"] = 3.
    paired = {key: deepcopy(data) for key in ("audit", "correct", "protect")}
    paired["correct"][1.25].update(shape=1.5, skin_m=2.)
    paired["correct"][1.75]["skin_m"] = 4.
    paired["correct"][2.5]["root_m"] = 1.5
    paired["correct"][3.5]["angle_rad"] = 4.
    paired["correct"][4.5]["root_m"] = 2.
    paired["protect"][3.5]["angle_rad"] = 4.
    paired["protect"][5.5]["shape"] = 1.1
    clock = dict(platform=_report(_range(1, 2), _range(3, 4)))
    clip = dict(timing_risk=clock, start=1, end=6)
    report = _report(_range(4, 5, "shape"), _range(1, 1.5, "shape", "skin_m"), _range(5, 6, "shape"))
    return clip, report, middle, paired, _LIMITS.copy()


class PlatformMetricsTests(unittest.TestCase):
    def test_shape_has_its_own_clock_and_risk_must_match_stored_times(self):
        a, b = 14., 14.+1/4096
        mid = (a+b)/2
        area = dict(_range(a, b), target_range=[a*2, b*2])
        alert = dict(area, side="LEFT", owner="shape", scene_frame=b, source_radius=.0001,
                     target_radius=.00005, edge=b-.0001, clearance=b-mid-.0001-.00005, reason="EDGE_OVERLAP")
        plan = dict(_report(alert), source_rate=30., target_rate=60., basis="INITIAL_GRID",
                    warnings=["PLATFORM_MIDPOINT_RISK"])
        clip = dict(start=a, end=b, scale=2., timing_risk=dict(source_rate=30., target_rate=60., platform=plan))
        item = dict(area, metrics=["shape"], worst="shape", limit=1., before=0., corrected=2., protected=.5,
                    evaluated=mid*2, target_keys=[a*2, b*2], nearest_gap=1/4096, snap=False, factor=2.)
        report = dict(_report(item), basis="TARGET_MODEL", midpoints=1, snap_count=0,
                      warnings=["CORRECTION_MIDPOINT_RISK"])
        paired = {k: {mid: dict(angle_rad=0., root_m=0., tail_m=0., skin_m=0., shape=v)}
                  for k, v in (("audit", 0.), ("correct", 2.), ("protect", .5))}
        args = clip, report, [mid], paired, _LIMITS
        self.assertEqual(compare(*args)["handoff"]["tp"], 1)
        for row, change in ((alert, dict(owner="pose")), (alert, dict(side="RIGHT")), (item, dict(snap=True)),
                            (item, dict(evaluated=mid)), (item, dict(target_range=[a, b])), (item, dict(factor=1.))):
            prior = row.copy()
            row.update(change)
            with self.assertRaises(ValueError):
                compare(*args)
            row.update(prior)

    def test_subdivision_and_multiple_metrics(self):
        args = _sample()
        before = deepcopy(args)
        result = compare(*args)
        self.assertEqual(before, args)
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        self.assertEqual((result["frames"], result["actual"]), (6, 3))
        plan = result["preflight"]
        self.assertEqual((plan["intervals"], plan["subdivided"], plan["predicted"]), (2, 1, 3))
        self.assertEqual((plan["tp"], plan["fp_examples"], plan["fn_examples"], plan["tn"]),
                         (2, [1.75], [4.5], 2))
        final = result["handoff"]
        self.assertEqual((final["tp"], final["fp_examples"], final["fn_examples"], final["tn"]),
                         (2, [5.5], [3.5], 2))
        metrics = result["metrics"]
        self.assertEqual(metrics["shape"]["handoff"]["fp_examples"], [4.5, 5.5])
        self.assertEqual(metrics["position_m"]["handoff"]["fn_examples"], [4.5])
        self.assertEqual(metrics["skin_m"]["actual"], 1)
        self.assertEqual(result["protection"], dict(avoided=2, residual=1, introduced=1,
                                                    violations=2, prior=3, remaining=4))
        # 第 2.5 帧根位置恶化，但仍小于骨尾的既有超差。分项口径额外记录这处变化。
        _, _, mid, paired, limits = args
        for label in ("correct", "protect"):
            raw = midpoint_changes(paired["audit"], paired[label], mid, limits)
            self.assertEqual(result["separate"][label], raw["violations"])
        self.assertEqual(result["separate"]["correct"], 4)

    def test_truncated_report_does_not_infer_negatives(self):
        clip, report, middle, paired, options = _sample()
        clip["timing_risk"]["platform"] = _report()
        report.update(count=4, truncated=True)
        result = compare(clip, report, middle, paired, options)
        self.assertEqual(result["preflight"]["fn"], 3)
        final = result["handoff"]
        self.assertEqual((final["tp"], final["fp"], final["unknown"]), (2, 1, 3))
        self.assertIsNone(final["fn"])
        self.assertIsNone(final["tn"])
        self.assertIsNone(final["fn_examples"])
        self.assertIsNone(result["metrics"]["position_m"]["handoff"]["fn"])

    def test_no_evidence_of_regression_is_not_absolute_accuracy(self):
        clip, _, mid, paired, options = _sample()
        paired["correct"] = paired["protect"] = paired["audit"]
        result = compare(clip, _report(), mid, paired, options)
        self.assertEqual(result["handoff"]["tn"], len(mid))
        self.assertEqual(result["protection"]["violations"], 0)
        self.assertEqual(result["protection"]["remaining"], 3)

    def test_reject_malformed_or_incomplete_evidence(self):
        for mutate in (lambda c, r, m, p, o: m.pop(),
                       lambda c, r, m, p, o: p["protect"].pop(m[0]),
                       lambda c, r, m, p, o: p["audit"][m[1]].update(root_m=-1.),
                       lambda c, r, m, p, o: p["correct"][m[0]].update(skin_m=float("nan")),
                       lambda c, r, m, p, o: o.update(position_m=False),
                       lambda c, r, m, p, o: r.update(count=10),
                       lambda c, r, m, p, o: r.update(truncated=0),
                       lambda c, r, m, p, o: r["examples"][0].update(midpoint=4.6),
                       lambda c, r, m, p, o: r["examples"][1].update(_range(1, 2)),
                       lambda c, r, m, p, o: r["examples"][0].update(metrics=["tail_m"]),
                       lambda c, r, m, p, o: r["examples"][1].update(_range(4, 5)),
                       lambda c, r, m, p, o: c["timing_risk"].update(platform=_report(_range(1.25, 2)))):
            args = _sample()
            mutate(*args)
            with self.assertRaises(ValueError):
                compare(*args)
