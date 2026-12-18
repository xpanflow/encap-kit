# Trace a case to its protocol

Use the full `case_id` as the key. It links a source row to a generated run, its measurements, and the original prediction address. Read the [source catalogue](../../data/README.md) for the distinction between listed and runnable cases.

1. Find the case ID in the [crash avoidance matrix](../../data/2026/EuroNCAP-2026-case-grid.jsonl) or [ACC matrix](../../data/2026/EuroNCAP-2026-acc-grid.jsonl). Read the `family_id`, `variant`, `range`, `parameters`, and `source_section`. Frontal rows record the printed protocol page when available.
2. Open the applicable protocol from the [publisher's index](https://www.euroncap.com/protocols/) or the [pinned link catalogue](../../references/euroncap/2026/protocols/manifest.json). For Frontal v1.2 the PDF viewer page is the printed matrix page plus 2.
3. For an implemented case, look up the workbook, sheet, and cell using `get_case(case_id=…)`. The source uses `ca_template.xlsx` for Crash Avoidance and `sd_template.xlsx` for the ACC reference matrix. Cells such as G5 can repeat on different sheets.
4. Match the same ID and input versions in the scenario manifest, assessment, and export. A nominal capture checks the setup. The closed-loop capture provides the engineering measurements. A valid avoidance has no impact time. Technical failures and the four CCFtap protocol gaps leave prediction cells empty.

## Reference cases

All six examples use `ca_template.xlsx`.

| Family | Case ID | Workbook cell | Protocol |
| --- | --- | --- | --- |
| CCCscp | `frontal.CCCscp.53edd7ceccde4e20` | FC - Car & PTW pred. / I71 | [Frontal v1.2 §3.1.3.1](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Frontal_Collisions_v1_2_220d87e28a.pdf#page=38) |
| CCRs | `frontal.CCRs.0bc550f5e16c1577` | FC - Car & PTW pred. / G5 | [Frontal v1.2 §3.1.1.1](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Frontal_Collisions_v1_2_220d87e28a.pdf#page=31) |
| CPNA | `frontal.CPNA.e5899d4b64107df0` | FC - Ped & Cyc pred. / I74 | [Frontal v1.2 §3.2.3.1](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Frontal_Collisions_v1_2_220d87e28a.pdf#page=54) |
| CPNCO | `frontal.CPNCO.ee15434813c0efdd` | FC - Ped & Cyc pred. / H110 | [Frontal v1.2 §3.2.3.1](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Frontal_Collisions_v1_2_220d87e28a.pdf#page=56) |
| CCFtap | `frontal.CCFtap.b5189952353851aa` | FC - Car & PTW pred. / E64 | [Frontal v1.2 §3.1.2.1](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Frontal_Collisions_v1_2_220d87e28a.pdf#page=35) |
| Road Edge | `lane.RoadEdge.49fd864fd3c108ad` | LDC - Single Veh pred. / D5 | [Lane v1.2 §3.1.3 and Appendix A](https://cdn.euroncap.com/cars/assets/Euro_NCAP_Protocol_Crash_Avoidance_Lane_Departure_Collisions_v1_2_4c2613beca.pdf) |

For a sortable index of every implemented row, use `render_test_cases(catalog)` or the [esmini definitions command](../../examples/esmini/README.md). The source matrices contain the additional catalogue records and their parameter tuples. The [measurement notes](EuroNCAP-2026-Mathematical-Spec.md) explain the reference points and timing.

Copyright (c) 2026 Xiao Pan. All rights reserved.
