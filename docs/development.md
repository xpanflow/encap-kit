# Develop and test ENCAP Kit

Use Python 3.12 or later. Run source-oriented checks from the repository root. Read the [contribution guide](../CONTRIBUTING.md) for asset attribution and compatibility conventions.

```bash
python -m pip install -e .
python -m unittest discover -s tests/unit -v
python tools/check_documentation.py
```

Scenario inputs live in [assets](../assets/README.md) and [data](../data/README.md). `MANIFEST.in` lists the input files included in a wheel. To change a case, update its source row, preserve its units and workbook mapping, and check the nominal run and the output report. Record changes to timing and geometry in the [measurement notes](specs/EuroNCAP-2026-Mathematical-Spec.md).

## Check an installed distribution

```bash
python -m pip install build
python -m build --outdir dist
python tools/check_distribution.py dist/encap_kit-*.tar.gz dist/encap_kit-*.whl
python -m venv /tmp/encap-installed
/tmp/encap-installed/bin/python -m pip install -c tools/kit-constraints.txt dist/encap_kit-*.whl
/tmp/encap-installed/bin/python tools/run_acceptance.py
```

The runner starts each test from a temporary working directory. It checks catalogue identities, portable bundles, lifecycle, report layout, and both quick starts. To check a single installed package, use a fresh distribution output directory with one source archive and one wheel.

## Check the reference simulation

Install the [esmini dependencies](../examples/esmini/README.md) in the wheel environment, then run the public acceptance entry point.

```bash
/tmp/encap-installed/bin/python -m pip install -r examples/esmini/requirements.txt
/tmp/encap-installed/bin/python tools/run_acceptance.py --esmini
```

The esmini tests use the locked binary and validate report output, replay, and evidence integrity. They exercise six families, External AEB, custom speeds, and interrupted jobs using fresh local output directories.

## Run the validation workflow locally

The [GitHub Actions workflow](../.github/workflows/validation.yml) runs the quick checks for pull requests and pushes to main. Run it manually to check the full R08 matrix. Version tags also run the full check.

On Linux x86_64 with the esmini system libraries installed, choose a new output directory outside the checkout.

```bash
bash tools/ci_checks.sh quick /tmp/encap-quick
bash tools/ci_checks.sh r08 /tmp/encap-r08
```

The full check also runs the esmini acceptance tests, including interruption recovery and evidence tampering. It verifies all 237 cases, compares both sets of input assets per case, and reads back the two Excel reports. KPI values are compared to the reference measurements with a small numerical tolerance. Case identities, assets, prediction values, and fills are compared exactly. To replay a prior sealed project, append `--historical-project /path/to/project` to the full command.

The workflow uploads only the full check's `summary.json`. The output directory keeps the locally generated workbooks, manifest, and captures for diagnosis. See the [technical results](validation.md) for the reference counts.

Copyright (c) 2026 Xiao Pan. All rights reserved.
