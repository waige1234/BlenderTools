"""只用固定读数选择平台过渡，保留中点和两组错位复核网格。"""

from copy import deepcopy
import unittest
from unittest.mock import patch

from BlenderTools import _source_handoff as handoff, _source_neighbors as neighbors
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError
from BlenderTools._plans import digest
from test_source_neighbors import _records, _motion, _LEFT, _KEYS, _WIDTH, _LIMITS
from test_source_refine import sample


def _plateau(t):
    # 反向双倍条带的姿势平台。后半段缓坡在紧预算下也会竞争名额。
    x = next((k for k in (_LEFT, *_KEYS) if abs(t-k) <= .0002), t)
    travel = max(0., 1-abs(x-_LEFT-_WIDTH)/_WIDTH)
    if t > 11.375:
        a = (t-11)*8
        if abs(a-round(a)) <= .0002*8:
            a = round(a)
        travel = abs(a % 2-1)*2
    return sample((t-11)*128, x=travel)


class EdgeTests(unittest.TestCase):
    def test_standalone_matches_six_with_no_reuse_of_odd_grids(self):
        modes = neighbors.MODES[:6]
        full, seen = _records(modes=modes, rate=240.)
        one, single = _records(modes=("EDGE",), rate=240.)
        old, prior = _records(modes=modes[:-1], rate=240.)
        self.assertEqual(full, old | one)
        self.assertEqual(full, _records(modes=modes[::-1], rate=240.)[0])
        self.assertEqual(seen, single)
        self.assertGreater(len(seen), len(prior))
        self.assertTrue(all(t*65536 % 2 != 1 and t*262144 % 2 != 1 for t in seen-prior))
        for group in (modes, modes[:-1], ("EDGE",)):
            args = {m: dict(_LIMITS, neighbors=m) for m in group}
            self.assertEqual(handoff.profiles(args, 8), args)
        data = one["EDGE"]["adaptive"]
        self.assertEqual(data["stats"]["neighbors"]["total"], len(seen))
        self.assertEqual(data["samples"], _records(len(seen), ("EDGE",), rate=240.)[0]["EDGE"]["adaptive"]["samples"])
        with self.assertRaises(QueryError) as error:
            _records(len(seen)-1, ("EDGE",), rate=240.)
        self.assertEqual(error.exception.code, "SOURCE_SAMPLE_LIMIT")

    def test_short_transition_keeps_mids_and_ignores_holdout(self):
        for rate, scale in ((240., 1.), (240., .5), (120., 1.)):
            rows, _ = _records(modes=("SELECT", "EDGE"), rate=rate, scale=scale)
            a, b = (rows[m]["adaptive"] for m in ("SELECT", "EDGE"))
            info = b["stats"]["neighbors"]
            self.assertEqual(info["limit"], len(a["samples"]))
            self.assertLessEqual(len(b["samples"]), info["limit"])
            self.assertEqual(info["shifts"], [])
            self.assertTrue(info["guard"]["after"]["within"] and b["stats"]["independent"]["within"])
            if scale == .5 or rate == 120:
                self.assertEqual(a["samples"], b["samples"])
                continue
            times = {p["frame"] for p in b["samples"]}
            self.assertTrue({_LEFT+i/32768 for i in (2.75, 4)} <= times)
            self.assertFalse({_LEFT+i/32768 for i in (3, 3.5, 7)} & times)

            def tamper(t):
                return dict(_motion(t+_WIDTH if t == _LEFT+3/32768 else t), frame=t)

            with patch("test_source_neighbors._motion", tamper):
                changed = _records(modes=("EDGE",), rate=rate)[0]["EDGE"]["adaptive"]
            self.assertEqual(b["samples"], changed["samples"])
            self.assertNotEqual(info["guard"]["holdout"], changed["stats"]["neighbors"]["guard"]["holdout"])

    @patch("test_source_neighbors._motion", _plateau)
    def test_symmetric_bridge_changes_width_with_clock(self):
        for rate, width in ((60., 2.75), (120., 2.25), (240., 2.)):
            risks = {}
            rows, _ = _records(modes=("EDGE", "SELECT"), rate=rate, scale=2.)
            single = _records(modes=("EDGE",), rate=rate, scale=2., risks=risks)[0]
            a, b = (rows[m]["adaptive"] for m in ("SELECT", "EDGE"))
            self.assertEqual(single["EDGE"], rows["EDGE"])
            info = b["stats"]["neighbors"]
            self.assertEqual(info["limit"], len(a["samples"]))
            self.assertEqual(risks["Test"]["protected"], len(b["samples"]))
            self.assertLessEqual(len(b["samples"]), info["limit"])
            self.assertTrue(info["guard"]["after"]["within"] and b["stats"]["independent"]["within"])
            self.assertLess(info["peak"]["skin_m"], a["stats"]["neighbors"]["peak"]["skin_m"])
            self.assertEqual(len(info["shifts"]), 4)
            self.assertEqual(info["shifts"][0], [_LEFT+(7+width)/32768, _LEFT+14/32768])
            keyed = {r["frame"]: r for r in b["samples"]}
            self.assertTrue(set(_KEYS) <= keyed.keys())
            self.assertNotIn(_LEFT+7/32768, keyed)
            for v, origin in info["shifts"]:
                self.assertEqual(dict(keyed[v], frame=origin), keyed[origin])
                self.assertNotEqual(keyed[v]["root"], _plateau(v)["root"])

    @patch("test_source_neighbors._motion", _plateau)
    def test_budget_and_rehashed_pair_tampering(self):
        with patch.dict(_LIMITS, max_keys=4):
            rows, _ = _records(modes=("EDGE", "SELECT"), rate=240., scale=2.)
            self.assertEqual(rows["EDGE"]["adaptive"]["samples"], rows["SELECT"]["adaptive"]["samples"])
        original = _records(modes=("EDGE",), rate=240., scale=2.)[0]["EDGE"]
        for change in ("missing", "duplicate", "value", "limit", "order", "unpaired"):
            meta = deepcopy(original)
            data = meta["adaptive"]
            info = data["stats"]["neighbors"]
            pairs = info["shifts"]
            if change == "missing":
                pairs.clear()
            elif change == "duplicate":
                pairs[1][1] = pairs[0][1]
            elif change == "value":
                next(r for r in data["samples"] if r["frame"] == pairs[0][0])["root"][0] += .01
            elif change == "limit":
                info["limit"] = len(data["samples"])-1
            elif change == "order":
                pairs.reverse()
            else:
                pairs[0][0] = _LEFT+8/32768
            with self.subTest(change=change), self.assertRaises(QueryError) as error:
                _metadata(dict(meta=meta, digest=digest(meta)))
            self.assertEqual(error.exception.code, "INVALID_HANDOFF")
