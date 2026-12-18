# Contributing to ENCAP Kit

Open an issue or pull request with the test case, expected result, and relevant version. Preserve existing case IDs, parameter units, and workbook addresses unless the source requirement changes. Describe the affected rows when changing an input.

For local development, use `python -m pip install -e .`. Keep the source assets in the checkout. Run the source tests before opening a pull request.

```bash
PYTHONPATH=src python3 -m unittest discover -s tests/unit -v
```

Include the source and license for any new assets. Contributions follow the license for their file type. Keep the original copyright notices and years. See the [license scope](THIRD_PARTY_NOTICES.md).

See the [development guide](docs/development.md) for wheel, documentation, and esmini checks.

Copyright (c) 2026 Xiao Pan. All rights reserved.
