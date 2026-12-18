# Install and generate a scenario

Use Python 3.12 or later. To install from a checkout, run `python -m pip install .`. To install a built wheel, pass the path to the `.whl` file instead. You can generate the files from any working directory.

## Generate I71

I71 is a CCCscp test in which two vehicles cross at an intersection. The following example generates a nominal bundle for an uncontrolled run and a closed-loop bundle configured for the reference driver.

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

Copyright (c) 2026 Xiao Pan. All rights reserved.
