# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Check workbook layout and rating errors with the installed Kit."""

from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

from encap_kit import JobMeasurements, complete, get_catalog, init_testbench, next_job, render_excel, stop_job
from encap_kit.rating import rate_road_edge


class ReportAcceptance(unittest.TestCase):
    def test_ccrs_only_and_with_turn_use_the_ccrs_sheet(self):
        for families in (["frontal.CCRs"], ["frontal.CCRs", "frontal.CCFtap"], ["frontal.CCRs", "lane.RoadEdge"]):
            with self.subTest(families=families):
                catalog = get_catalog(family_ids=families)
                cases = [next(case for case in catalog["cases"] if case["family_id"] == family) for family in families]
                state = init_testbench(catalog, testbench_id="report", seed=1, case_ids=[case["case_id"] for case in cases])
                for _ in families:
                    state, job = next_job(state)
                    state = stop_job(state, job["job_id"], JobMeasurements(), "simulation_failed").state
                workbook = load_workbook(BytesIO(render_excel(complete(state))))
                try:
                    self.assertIn("CCRs 评估矩阵", workbook.sheetnames)
                    self.assertNotIn("评估矩阵", workbook.sheetnames)
                finally:
                    workbook.close()

    def test_road_edge_upstream_missing_color_has_case_context(self):
        case = get_catalog(family_ids=["lane.RoadEdge"])["cases"][0]
        with patch("euroncap_rating_2026.crash_avoidance.matrix_processing.ComputedTestPoint",
                   return_value=SimpleNamespace(measured_color=None)):
            with self.assertRaisesRegex(ValueError, "IVEX returned no supported Road Edge measured color") as caught:
                rate_road_edge(case, 0.1, 0.2, ldw_half=False)
            self.assertIn(case["case_id"], str(caught.exception))


if __name__ == "__main__":
    unittest.main()
