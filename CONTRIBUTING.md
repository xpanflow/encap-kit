# Contributing to ENCAP Kit

Open an issue or pull request with the test case, expected result, and relevant version. Preserve existing case IDs, parameter units, and workbook addresses unless the source requirement changes. Describe the affected rows when changing an input.

For local development, use `python -m pip install -e .`. Keep the source assets in the checkout. Run the source tests before opening a pull request.

```bash
PYTHONPATH=src python3 -m unittest discover -s tests/unit -v
```

Include the source and license for any new assets. Contributions follow the license for their file type. Keep the original copyright notices and years. See the [license scope](THIRD_PARTY_NOTICES.md).

## Check a distribution

Install the build frontend with `python -m pip install build`, then build from the repository root.

```bash
python -m build
python tools/check_distribution.py dist/encap_kit-*.tar.gz dist/encap_kit-*.whl
```

Install that wheel in a separate virtual environment. From a working directory outside the checkout, run `tests/acceptance/test_kit_scenarios.py`, `tests/acceptance/test_kit_lifecycle.py`, and `tests/acceptance/test_kit_reports.py` with that environment's Python. Pass each test file by its full path.

## Check the esmini examples

Install the wheel and the [reference example dependencies](examples/esmini/README.md) in a Linux x86_64 environment. Run `tests/acceptance/test_esmini_example.py` with that environment's Python. This test starts esmini, replays I71 and two external AEB runs, and checks that a truncated OSI stream leaves the next job runnable.

Copyright (c) 2026 Xiao Pan. All rights reserved.
