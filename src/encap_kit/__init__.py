# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Public interfaces for the ENCAP Kit's caller-owned evaluation lifecycle."""

from .contracts import (
    Assessment,
    CaseSpec,
    Catalog,
    Checksums,
    JobMeasurements,
    RunManifest,
    Testbench,
    dumps_json,
    loads_json,
)
from .lifecycle import (
    JobStopError,
    StopResult,
    complete,
    init_testbench,
    load_testbench,
    next_job,
    stop_job,
)
from .metrics.osi import KpiAccumulator, begin_kpi, step
from .rating import rate_cccscp, rate_ccrs, rate_pedestrian
from .report import render_ca_predictions, render_excel
from .scenarios.catalog import get_case, get_catalog, materialize
from .scenarios.distributions import render_distributions, render_test_cases

__all__ = [
    "Assessment", "CaseSpec", "Catalog", "Checksums", "JobMeasurements", "JobStopError",
    "KpiAccumulator", "RunManifest", "StopResult", "Testbench", "begin_kpi", "complete", "dumps_json", "get_case", "get_catalog", "init_testbench",
    "load_testbench", "loads_json", "materialize", "next_job", "rate_cccscp", "rate_ccrs", "rate_pedestrian", "render_ca_predictions",
    "render_distributions", "render_excel", "render_test_cases", "step", "stop_job",
]
