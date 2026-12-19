# ENCAP Kit - Virtual Testing Kit for Euro NCAP 2026 

[简体中文](README.zh-CN.md)

ENCAP Kit is a Python toolkit for Euro NCAP 2026 virtual testing. Generate scenarios, calculate KPIs from simulation recordings, and trace Excel results back to the test inputs. Try the local esmini example or explore recorded runs online.

## ▶️ Explore CCCscp

A test car at 20 km/h and a target car at 70 km/h approach the same intersection on crossing paths. On the site, you can step through the recorded reference run and see where the cars first touch. [Replay CCCscp](https://encap.xpan.dev/evidence/?cell=I71)

[![CCCscp replay paused at first contact, showing the car positions, speed trace, and impact measurements](docs/images/website-replay.png)](https://encap.xpan.dev/evidence/?cell=I71)

Run the same setup with External AEB and change the response delay. At 0.55 s the car stops clear. At 1.15 s it hits the target at 16.15 km/h. [Reproduce the comparison](examples/esmini/README.md#compare-external-aeb)

- 🗺️ See all six families in the [scenario gallery](docs/scenario-gallery.md) or the [interactive explorer](https://encap.xpan.dev/scenarios/).
- 🎛️ Compare recorded presets in the [simulation lab](https://encap.xpan.dev/lab/). Invited users can set the initial speed and AEB delay and run a new simulation. The [esmini example](examples/esmini/README.md#run-an-experiment-at-a-different-speed) runs locally.
- 🌐 [Project website](https://encap.xpan.dev) · [Protocol library](https://encap.xpan.dev/protocols/)

## How it works

1. **Set up the case.** The Kit reads the matrix row and generates an OpenSCENARIO file, an OpenDRIVE map, and a manifest. For crossing cases, it calculates where to start each car so the two reference points arrive at the conflict at the intended time. [Scenario equations](docs/specs/EuroNCAP-2026-Mathematical-Spec.md)
2. **Measure the run.** The esmini example saves a nominal pass to check the setup and a closed-loop pass to evaluate the controller. The Kit reads OSI ground truth to calculate KPIs and uses IVEX 5.4.10 for the prediction color. [Python API](docs/api.md)
3. **Trace the result.** The case ID connects the inputs, saved run, and Excel result. Replay the saved evidence to recalculate the KPIs. [Protocol and workbook mapping](docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md)

The six-family regression runs **237 cases in 474 simulations**. Excel contains 233 predictions. Four CCFtap cells stay blank pending confirmation of the protocol checkpoint, with their engineering measurements preserved. [Validation results](docs/validation.md)

## 🐍 Run it locally

From a checkout, use Python 3.12 or later.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -c 'from encap_kit import get_catalog; print(len(get_catalog()["cases"]))'
```

The command prints `33`, the size of the default CCCscp catalogue. You can also install a built wheel with `python -m pip install /path/to/encap_kit-0.1.0-py3-none-any.whl`.

- [Generate a scenario and connect your simulator](docs/user-guide.md)
- [Run esmini, export Excel, and try a custom speed](examples/esmini/README.md)
- [Build and test the package](docs/development.md)
- [License and sources](THIRD_PARTY_NOTICES.md)

Copyright (c) 2026 Xiao Pan. All rights reserved.
