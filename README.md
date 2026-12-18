# ENCAP Kit

ENCAP Kit generates Euro NCAP 2026 virtual test scenarios, calculates KPIs, and produces engineering Excel reports. Install the Python package to use it with your simulator, or run the local esmini example to see a complete test.

## Quick start

From a checkout, use Python 3.12 or later.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -c 'from encap_kit import get_catalog; print(len(get_catalog()["cases"]))'
```

The command prints `33`, the size of the default CCCscp catalogue. You can also install a built wheel with `python -m pip install /path/to/encap_kit-0.1.0-py3-none-any.whl`.

The source catalogue contains 1,281 rows. The Kit runs 237 rows across six families. The reference regression produces 233 predictions. Four CCFtap rows without a verified protocol checkpoint have measurements and empty prediction cells.

- [User guide](docs/user-guide.md)
- [Python API](docs/api.md)
- [esmini, External AEB, and custom speeds](examples/esmini/README.md)
- [Protocol traceability](docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md)
- [Technical validation results](docs/validation.md)
- [Development guide](docs/development.md)
- [License and sources](THIRD_PARTY_NOTICES.md)
- [Project site and interactive examples](https://encap.xpan.dev)
- [中文说明](README.zh-CN.md)

Copyright (c) 2026 Xiao Pan. All rights reserved.
