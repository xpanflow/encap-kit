# Install and generate a scenario

Use Python 3.12 or later. To install from a checkout, run `python -m pip install .`. To install a built wheel, pass the path to the `.whl` file instead. You can generate the files from any working directory.

Use the [illustrated scenario gallery](scenario-gallery.md) to compare the six supported families and find a representative workbook cell.

## Generate a CCCscp scenario

This CCCscp example has a 20 km/h test car and a 70 km/h target crossing at an intersection. The following example generates a nominal bundle for an uncontrolled run and a closed-loop bundle configured for the reference driver.

```python
from pathlib import Path

from encap_kit import get_catalog, init_testbench, materialize, next_job

case_id = "frontal.CCCscp.53edd7ceccde4e20"
catalog = get_catalog()
testbench = init_testbench(catalog, testbench_id="i71", seed=1, case_ids=[case_id])
testbench, job = next_job(testbench)
assert job is not None

for purpose in ("nominal", "closed_loop"):
    directory = Path("i71") / purpose
    directory.mkdir(parents=True, exist_ok=False)
    files = materialize(job, purpose=purpose, testbench_id=testbench["testbench_id"], seed=testbench["seed"])
    for filename, content in files.items():
        (directory / filename).write_bytes(content)
```

Each output directory contains an OpenSCENARIO file, an OpenDRIVE map, and a JSON manifest. Keep the scenario and map together because the scenario references the map by relative path. The manifest records the case ID, parameters, simulation configuration, and input checksums.

`get_catalog()` returns the default 33 CCCscp rows. Pass family IDs explicitly to select other supported families. A job returned by `next_job()` carries the frozen versions for the whole testbench. Its bundle uses those versions so measurements can be submitted to the matching testbench. If you rebuild a saved matrix row, pass the saved `versions` as a keyword argument. See the [data catalogue](../data/README.md) for the distinction between source coverage and implemented cases.

## Connect your simulator

Use the nominal bundle to verify the scenario setup. Load the closed-loop bundle for the measured run. Keep OSI frames in sequence, starting at time zero. Record the actual VUT and target IDs and the measured nominal alignment in the closed-loop manifest before calling `begin_kpi()`. The [Python API](api.md) describes the required bindings and measurement units.

Use `step()` to collect OSI frames, or pass terminal `JobMeasurements` from your own adapter. Call `stop_job()`, save its returned snapshot, and then call `raise_for_error()` if you want to handle a failed case. Use `next_job()` to continue the remaining cases. For Road Edge and CCFtap, see the specialized geometry and measurements in the [reference runner](../examples/esmini/README.md).

## Read the results

`complete()` produces an assessment after every case has finished. `render_excel()` turns it into a workbook with case addresses, measurements, and errors. `render_ca_predictions()` writes measured colors into a clean IVEX 5.4.10 template. Generate the template locally as described in the [esmini example](../examples/esmini/README.md).

A prediction describes the tested simulation and controller. A missing KPI is recorded as a technical failure, with the corresponding prediction blank. A valid CCFtap protocol gap also leaves its prediction blank and retains the engineering measurements. See the [case mapping](specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md) for the original workbook addresses.

Copyright (c) 2026 Xiao Pan. All rights reserved.
