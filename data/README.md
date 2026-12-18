# Test parameters and scenario inputs

| File | What it contains |
| --- | --- |
| [Crash Avoidance matrix](2026/EuroNCAP-2026-case-grid.jsonl) | 1,209 test rows with stable case IDs, parameter values, and source workbook addresses. |
| [ACC matrix](2026/EuroNCAP-2026-acc-grid.jsonl) | 72 test rows for adaptive cruise control. |
| [Coverage catalogue](2026/EuroNCAP-2026-coverage.yaml) | Protocol sources and coverage by scenario family. |
| [Template mapping](2026/EuroNCAP-2026-Scenario-Templates.yaml) | Maps test families to scenario templates and road layouts. |
| [Generation requirements](2026/EuroNCAP-2026-Generation-Requirements.yaml) | Records coordinate conventions, parameter equations, and expected behavior. |

The wheel includes the Crash Avoidance matrix, template mapping, and generation requirements. Its implemented catalogue covers 237 rows. The default catalogue selects CCCscp and returns 33 rows. The ACC matrix is available as source data.

The original requirements retain source paths from the baseline project. Those references document provenance. Scenario generation uses the installed package resources. See the [map and scenario assets](../assets/README.md) and [license scope](../THIRD_PARTY_NOTICES.md).

Copyright (c) 2026 Xiao Pan. All rights reserved.
