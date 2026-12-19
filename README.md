# ENCAP Kit

[简体中文](README.zh-CN.md)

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

## 🌐 Explore online

Visit [encap.xpan.dev](https://encap.xpan.dev) to see how the tests are set up and what happened in the recorded reference runs.

- 🗺️ Browse the six supported scenario families and explore the [protocol library](https://encap.xpan.dev/protocols/). [Scenario explorer](https://encap.xpan.dev/scenarios/)
- ▶️ Pick a workbook cell, replay a recorded esmini run, and inspect its speed trace, impact time, and KPIs. [Evidence and replay](https://encap.xpan.dev/evidence/?cell=I71)
- 🎛️ Compare recorded presets for different speeds and AEB delays. Invited users can submit new runs with their own settings. For local runs, use the [esmini example](examples/esmini/README.md#run-an-experiment-at-a-different-speed). [Simulation lab](https://encap.xpan.dev/lab/)

[![I71 closed-loop replay at first contact, with the speed chart and impact measurements](docs/images/website-replay.png)](https://encap.xpan.dev/evidence/?cell=I71)

*Recorded I71 reference run. First contact occurs at 12 s, at 20 km/h.*

## 📚 Documentation

- 📘 [User guide](docs/user-guide.md) and [Python API](docs/api.md)
- 🗺️ [Illustrated scenario gallery](docs/scenario-gallery.md)
- 🧪 [esmini, External AEB, and custom speeds](examples/esmini/README.md)
- 📋 [Protocol traceability](docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md) and [validation results](docs/validation.md)
- 🛠️ [Development guide](docs/development.md) and [license and sources](THIRD_PARTY_NOTICES.md)

Copyright (c) 2026 Xiao Pan. All rights reserved.
