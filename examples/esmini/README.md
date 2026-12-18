# Run the esmini reference examples

These examples run ENCAP Kit scenarios on Linux x86_64 with Python 3.12 or later. They use the installed Kit for scenario generation, KPI calculation, and reports. The first run downloads esmini 3.11.0 build 6481 and checks the archive, executable, and shared library against the version lock in the Kit wheel. The reference runner uses OSI 3.5.0.

Install the Kit wheel first. On Ubuntu, install the simulator's system libraries and then install the example's Python dependency.

```bash
sudo apt-get install libgl1 libx11-6 libxrandr2 libxinerama1 libfontconfig1
python -m pip install -r examples/esmini/requirements.txt
```

The cache defaults to `$XDG_CACHE_HOME/encap-kit/esmini` or `~/.cache/encap-kit/esmini`. Set `ENCAP_ESMINI_CACHE` to choose another writable directory. A verified cache can be used without downloading the simulator again.

## Run I71 and export a report

In a checkout, open `examples/esmini`. If you downloaded just the example, open the directory that contains `encap_runner`.

```bash
work=$(mktemp -d)
project=$(python -m encap_runner.scheduler run \
  --case-id frontal.CCCscp.53edd7ceccde4e20 --output-root "$work/reference")
python -m encap_runner.scheduler verify "$project"
python -m encap_runner.scheduler replay "$project"
python -m encap_runner.scheduler export "$project/assessment.json" --output "$work/Assessment.xlsx"
```

The scheduler runs a nominal pass to measure timing and a closed-loop pass with the reference driver. It saves the scenario, map, OSI frames, operating logs, and assessment in the project directory. For I71 the reference driver hit the target at about 20 km/h. The report records the prediction for the simulated configuration.

Use `scheduler run --family frontal.CCCscp` to select a whole family. Repeat `--family` to run multiple supported families. To resume an interrupted project, pass its directory to `scheduler resume`.

To fill the original IVEX workbook format, generate an empty template with `python -m euroncap_rating_2026.cli crash_avoidance generate-template` in a writable directory. Pass that workbook to `scheduler export --template`.

## Compare External AEB

Run the following using the same reference project. Pass a new output directory for each run.

```bash
python -m encap_runner.aeb_demo --reference-run "$project" \
  --output "$work/aeb-fast" --case I71 --reaction-s 0.55
python -m encap_runner.aeb_demo --reference-run "$project" \
  --output "$work/aeb-slow" --case I71 --reaction-s 1.15
python -m encap_runner.aeb_demo --replay-run "$work/aeb-slow/I71"
```

The external controller predicts when the two vehicle outlines will overlap. It waits for the configured response delay before applying brakes. The default deceleration limit is 5 m/s² and the brake ramp limit is 15 m/s³. These limits and the available target observations affect whether the vehicle can stop in time.

With the example's default ground-truth observations, the 0.55 s response avoids contact. At 1.15 s the test vehicle hits the target at about 16.15 km/h. The example records the trigger, brake command, actual deceleration, and collision measurements. See the [I71 validation results](../../docs/validation.md).

Copyright (c) 2026 Xiao Pan. All rights reserved.
