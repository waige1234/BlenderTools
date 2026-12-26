"""在共同源预算下选点，独立留出点只参与定稿后的复核。"""

from copy import deepcopy
import unittest
from unittest.mock import patch

from BlenderTools import _source_handoff as handoff, _source_neighbors as neighbors
from BlenderTools._clip_conform import _metadata
from BlenderTools._core import QueryError
from BlenderTools._plans import digest
from BlenderTools._source_selection import _crosses_edge, optimize
from test_source_neighbors import _KEYS, _LEFT, _LIMITS, _motion, _records


class SelectionTests(unittest.TestCase):
    def test_shared_collection_and_profile_order(self):
        modes = neighbors.MODES[:5]
        all_rows, seen = _records(modes=modes, rate=120.)
        alone, single = _records(modes=("SELECT",), rate=120.)
        other, common = _records(modes=modes[:-1], rate=120.)
        self.assertEqual(all_rows, other | alone)
        self.assertEqual(all_rows, _records(modes=modes[::-1], rate=120.)[0])
        self.assertEqual(single, seen)
        self.assertEqual(len(seen-common), 16)
        self.assertTrue(all(t*65536 % 2 != 1 for t in seen-common))
        exact = _records(len(seen), ("SELECT",), rate=120.)[0]
        self.assertEqual(alone["SELECT"]["adaptive"]["samples"], exact["SELECT"]["adaptive"]["samples"])
        self.assertEqual(exact["SELECT"]["adaptive"]["stats"]["hints"]["limit"], len(seen))
        with self.assertRaises(QueryError) as exc:
            _records(len(seen)-1, ("SELECT",), rate=120.)
        self.assertEqual(exc.exception.code, "SOURCE_SAMPLE_LIMIT")

    def test_profile_count_is_limited_to_full_set(self):
        full = {k.lower(): dict(_LIMITS, neighbors=k) for k in neighbors.MODES}
        self.assertEqual(handoff.profiles(full, 8), full)
        for changed in (dict(full, select=full["correct"]), dict(full, more=full["select"]),
                        dict(full, select=dict(full["select"], max_keys=15))):
            with self.assertRaises(QueryError):
                handoff.profiles(changed, 8)

    def test_selection_clock_guard_and_budget(self):
        for rate in (30., 60., 120., 240.):
            with self.subTest(rate=rate):
                records, _ = _records(modes=("PROTECT", "SELECT"), rate=rate)
                prior, chosen = (records[k]["adaptive"] for k in ("PROTECT", "SELECT"))
                times = {r["frame"] for r in chosen["samples"]}
                self.assertLessEqual(len(times), len(prior["samples"]))
                self.assertTrue(set(_KEYS) <= times)
                self.assertNotIn(_LEFT+7/32768, times)
                self.assertNotIn(_LEFT+3.25/32768, times)
                info = chosen["stats"]["neighbors"]
                self.assertTrue(info["guard"]["after"]["within"])
                self.assertEqual(info["guard"]["before"], prior["stats"]["neighbors"]["guard"]["before"])
                if rate >= 120:
                    self.assertIn(_LEFT+2.25/32768, times)
                    self.assertLess(info["guard"]["holdout"]["peak"]["shape"],
                                    prior["stats"]["neighbors"]["guard"]["holdout"]["peak"]["shape"])
                if rate == 30:
                    self.assertEqual(prior["samples"], chosen["samples"])

    def test_short_platform_preserves_protect_keys_but_audits_extra_points(self):
        with patch("BlenderTools._source_selection.optimize", side_effect=AssertionError("no inner sample")):
            rows, _ = _records(modes=("PROTECT", "SELECT"), rate=240., scale=.5)
        prior, result = (rows[k]["adaptive"] for k in ("PROTECT", "SELECT"))
        self.assertEqual(prior["samples"], result["samples"])
        self.assertEqual(prior["stats"]["neighbors"]["guard"], result["stats"]["neighbors"]["guard"])
        self.assertGreater(result["stats"]["neighbors"]["total"], prior["stats"]["neighbors"]["total"])

    def test_no_selection_from_holdout_or_cross_profile_feedback(self):
        risk = {}
        stored, _ = _records(modes=("SELECT",), rate=120., risks=risk)
        a = stored["SELECT"]["adaptive"]
        self.assertEqual(risk["Test"]["protected"], len(a["samples"]))
        at = _LEFT+3/32768

        def shifted(t):
            return dict(_motion(t+7/4096 if t == at else t), frame=t)

        with patch("test_source_neighbors._motion", shifted):
            b = _records(modes=("SELECT",), rate=120.)[0]["SELECT"]["adaptive"]
            with self.assertRaises(QueryError) as exc:
                _records(modes=("SELECT",), rate=120., strict=True, risks={})
        self.assertEqual(exc.exception.code, "SOURCE_RESIDUAL")
        self.assertEqual(a["samples"], b["samples"])
        self.assertEqual(a["stats"]["independent"], b["stats"]["independent"])
        self.assertNotEqual(a["stats"]["neighbors"]["guard"]["holdout"],
                            b["stats"]["neighbors"]["guard"]["holdout"])

    def test_cannot_relabel_or_omit_cost_after_rehash(self):
        original = _records(modes=("SELECT",), rate=120.)[0]["SELECT"]
        for field in ("omit", "mode", "count"):
            bad = deepcopy(original)
            adaptive = bad["adaptive"]
            info = adaptive["stats"]["neighbors"]
            if field == "omit":
                info["total"] -= 1
                info["count"] -= 1
            elif field == "mode":
                info["mode"] = adaptive["options"]["neighbors"] = "PROTECT"
            else:
                info["guard"]["holdout"]["count"] -= 1
            with self.assertRaises(QueryError) as exc:
                _metadata(dict(meta=bad, digest=digest(bad)))
            self.assertEqual(exc.exception.code, "INVALID_HANDOFF")

    def test_new_keys_cannot_cover_projected_platform_edge(self):
        class Fit:
            stored = [0., .00079, .00081, None, .1]

        self.assertFalse(_crosses_edge(Fit, 1, 0, 4, {.0005, .0009}))
        self.assertTrue(_crosses_edge(Fit, 2, 0, 4, {.0005, .0009}))
        self.assertTrue(_crosses_edge(Fit, 3, 0, 4, {.0009}))

    def test_global_budget_can_trade_slots_without_adding_keys(self):
        class Fit:
            pass

        def proposals(fit, a, b, original, limit, radii):
            self.assertEqual(limit, 2)
            if a == 0:
                return {1: (0., original), 0: (-2., ())}
            return {1: (0., original), 2: (-10., (5, 6))}

        with patch("BlenderTools._source_selection._choices", proposals):
            result = optimize(Fit, [0, 4, 8], [0, 2, 4, 7, 8], 2., .5)
        self.assertEqual(result, [0, 4, 5, 6, 8])
