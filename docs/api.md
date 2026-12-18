# Python API

Import the supported names from `encap_kit`. The Kit operates on values and byte bundles. The caller chooses output paths and saves snapshots.

## Catalogue and scenario bundles

| Public name | Input and output |
| --- | --- |
| `Catalog` | Case records and data versions. The default has 33 CCCscp rows. |
| `CaseSpec` | A case ID, family, parameters, units, range, protocol section, and workbook address. |
| `get_catalog(family_ids=…)` | Select one or more families. Omit the argument for the default CCCscp catalogue. |
| `get_case(case_id=…)` or `get_case(official_address=…)` | Look up one case. Pass exactly one selector. A workbook address includes `workbook`, `sheet`, and `cell`. |
| `materialize(job, purpose=…, testbench_id=…, seed=…, versions=…)` | Return a dictionary from filename to bytes. Use `nominal` or `closed_loop`. A claimed job includes its frozen versions. Pass `versions` explicitly when rebuilding a saved matrix row. |
| `RunManifest` | Scenario identity, frozen versions, input hashes, role bindings, controller configuration, and runtime fields. |
| `render_distributions(catalog)` | Return ASAM parameter distributions and their scene payloads as a dictionary of relative filenames and bytes. |
| `render_test_cases(catalog)` | Return an Excel test definition index as bytes. |

## Evaluation

| Public name | Input and output |
| --- | --- |
| `Testbench` | Versioned snapshot with a seed, revision, ordered matrix, and job statuses. |
| `init_testbench(catalog, testbench_id=…, seed=…, case_ids=…)` | Freeze the selected cases into a new snapshot. |
| `next_job(state)` | Return the updated snapshot and the claimed job. A second call returns the same active job. Once all jobs finish, it returns `None` for the job. |
| `load_testbench(text)` | Parse and validate a previously saved snapshot. |
| `begin_kpi(manifest)` | Start an OSI accumulator for CCCscp, CCRs, CPNA, or CPNCO. Requires role IDs and the family's nominal evidence. Use the reference runner's specialised measurements for CCFtap and Road Edge. |
| `KpiAccumulator` | Immutable per-run OSI measurement state. |
| `step(acc, seq, ground_truth)` | Return updated state from a decoded OSI 3.5.0 GroundTruth frame. Start at sequence zero. Repeating identical frame bytes is allowed. |
| `JobMeasurements` | Terminal measurements supplied by the simulator adapter. Collision speeds use km/h, times use seconds, and signed distances use metres. Each native KPI carries its unit. |
| `stop_job(state, job_id, acc, end_reason, detail=…, evidence=…)` | Stop a job using its accumulator or terminal measurements. Save the returned state before raising a job error. |
| `StopResult` | Contains the new `state` and terminal `job`. Call `raise_for_error()` after saving the snapshot. |
| `JobStopError` | A recoverable per-job error with an error code and any missing KPI names. |
| `complete(state)` | Return an assessment once every selected job has reached a terminal state. |

## Predictions and reports

| Public name | Input and output |
| --- | --- |
| `rate_cccscp(case, speed_kmh, valid=…)` | Return the IVEX color from measured VUT impact speed. |
| `rate_ccrs(case, speed_kmh, valid=…, declared_color=…)` | Return the measured color and, when supplied, the separately applied declaration. Pass relative impact speed. |
| `rate_pedestrian(case, speed_kmh, valid=…)` | Return IVEX relative-impact results for CPNA and CPNCO. |
| `Assessment` | Terminal matrix, counts, per-case statuses, and evidence references. |
| `render_excel(assessment)` | Return an engineering workbook as bytes. |
| `render_ca_predictions(assessment, template)` | Return an IVEX-format workbook as bytes. Pass a pristine 5.4.10 template path. |
| `Checksums` | Schema for a mapping from relative file paths to SHA-256 digests. |
| `dumps_json(document)` and `loads_json(text)` | Read and write strict JSON. Duplicate keys and non-finite numbers are rejected. |

For a runnable example, see the [user guide](user-guide.md). The [protocol and measurement notes](specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md) explain case addresses and outcome interpretation.

Copyright (c) 2026 Xiao Pan. All rights reserved.
