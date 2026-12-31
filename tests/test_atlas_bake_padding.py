"""正边距只用于多对象图集。复核数量与覆盖不符时，不允许续交。"""

from pathlib import Path
import unittest
from unittest.mock import patch

import BlenderTools as bt
from BlenderTools import _atlas_bake as backend, _atlas_margin, _atlas_plan, _bake_execute as execute
from BlenderTools import _uv_self_overlap
from BlenderTools._core import QueryError


class AtlasPaddingTests(unittest.TestCase):
    def test_margin_range(self):
        for value in (None, True, -1, 1., "1", 65):
            reply = bt.plan_bake_execution(object_uids=[1, 2], output_dir="out", margin_px=value)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")
        for options in ({}, dict(bake_type="NORMAL", source_uids=[2])):
            reply = bt.plan_bake_execution(object_uid=1, output_dir="out", margin_px=1, **options)
            self.assertEqual(reply["error"]["code"], "INVALID_ARGUMENT")

    def test_default_and_upper_bound(self):
        with patch.dict("sys.modules", bpy=None):
            for owners, value in ((dict(object_uid=1), 0), (dict(object_uids=[1, 2]), 0),
                                  (dict(object_uids=[1, 2]), 64)):
                reply = bt.plan_bake_execution(**owners, output_dir="out", margin_px=value)
                self.assertEqual(reply["error"]["code"], "NO_HOST")

    def test_self_report(self):
        report = dict(uv=dict(target="Atlas"), slots={}, images=[dict(uid=2)],
                      warnings=[], bake_type="AO", projection=dict(uv_overlap=dict(complete=True, known_total=0)))
        plan = dict(report=report, args=dict(object_uid=1), blockers=[], guard="checked")
        for complete, total, reasons in ((True, 1, ["ATLAS_SELF_OVERLAP"]),
                                         (False, 0, ["ATLAS_SELF_INCOMPLETE"]), (True, 0, [])):
            payload = dict(complete=complete, known_total=total)
            with patch.object(_uv_self_overlap, "uv_self_overlaps", return_value=lambda: payload) as check:
                row = _atlas_plan._member(plan, "EVALUATED")
            check.assert_called_once_with(uid=1, source="EVALUATED", layer="Atlas", limit=5)
            self.assertEqual(row["blockers"], reasons)
            self.assertEqual(row["self_overlap"], payload)

    def test_stage_verifies_ownership(self):
        path, owners = Path("atlas.png"), bytearray([1, 0, 0, 2])
        for count, valid in ((2, True), (1, False)):
            report = dict(status="PASS", complete=True, contaminated_pixels=0, checked_pixels=count)
            data = dict(padding=dict(padded_pixels=2))
            record = dict(atlas_owners=owners, margin_px=1, images=[dict(size=[4, 1])], atlas_result=data)
            with patch.object(backend.delivery, "checked_atlas_path", return_value=path) as verify, \
                    patch.object(_atlas_margin, "inspect_stage", return_value=report) as inspect:
                if valid:
                    backend.inspect_stage(record)
                    self.assertEqual(verify.call_count, 2)
                    self.assertEqual(data["edge_check"], report)
                else:
                    with self.assertRaises(QueryError) as caught:
                        backend.inspect_stage(record)
                    self.assertEqual(caught.exception.code, "ATLAS_EDGE_CHECK_FAILED")
                inspect.assert_called_once_with(path, owners, None, 4, 1, 1)
                self.assertNotIn("atlas_owners", record)

    def test_bad_stage_never_publishes(self):
        record = dict(margin_px=1, atlas=True, phase="BAKE", started=True, events=[], members=[{}],
                      layout=dict(directory="out", filenames=["atlas.png"]), delivered=[], stamp="sample")
        problem = QueryError("ATLAS_EDGE_CONTAMINATION", "污染", report=dict(contaminated_pixels=1))
        with patch.object(backend, "verify"), patch.object(backend, "restore") as restore, \
                patch.object(backend, "inspect_stage", side_effect=problem), \
                patch.object(execute, "_host", return_value=(None, None, None)), \
                patch.object(execute._projection, "scene_for"), patch.object(execute.copies, "targets"), \
                patch.object(execute.delivery, "stage"), patch.object(execute.files, "release_empty", return_value=True), \
                patch.object(execute, "_publish") as publish:
            with self.assertRaises(QueryError) as caught:
                execute._finish(record)
        restore.assert_called_once_with(record)
        publish.assert_not_called()
        details = caught.exception.details
        self.assertNotIn("resume", details)
        self.assertTrue(details["restored"])
        self.assertEqual(details["edge_check"]["contaminated_pixels"], 1)
