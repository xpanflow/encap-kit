# Run the esmini reference examples

These examples run ENCAP Kit scenarios on Linux x86_64 with Python 3.12 or later. They use the installed Kit for scenario generation, KPI calculation, and reports. The first run downloads esmini 3.11.0 build 6481 and checks the archive, executable, and shared library against the version lock in the Kit wheel. The reference runner uses OSI 3.5.0.

Install the Kit wheel first. On Ubuntu, install the simulator's system libraries and then install the example's Python dependency.

```bash
sudo apt-get install libgl1 libx11-6 libxrandr2 libxinerama1 libfontconfig1
python -m pip install -r examples/esmini/requirements.txt
```

The cache defaults to `$XDG_CACHE_HOME/encap-kit/esmini` or `~/.cache/encap-kit/esmini`. Set `ENCAP_ESMINI_CACHE` to choose another writable directory. A verified cache can be used without downloading the simulator again.

## Run CCCscp and export a report

In a checkout, open `examples/esmini`. If you downloaded just the example, open the directory that contains `encap_runner`.

```bash
work=$(mktemp -d)
project=$(python -m encap_runner.scheduler run \
  --case-id frontal.CCCscp.53edd7ceccde4e20 --output-root "$work/reference")
python -m encap_runner.scheduler verify "$project"
python -m encap_runner.scheduler replay "$project"
python -m encap_runner.scheduler export "$project/assessment.json" --output "$work/Assessment.xlsx"
```

The scheduler runs a nominal pass to measure timing and a closed-loop pass with the reference driver. It saves the scenario, map, OSI frames, operating logs, and assessment in the project directory. In this run, the reference driver hit the target at about 20 km/h. The report records the prediction for the simulated configuration.

Export the case register and its ASAM parameter distributions with `python -m encap_runner.scheduler definitions --family frontal.CCCscp --output "$work/definitions"`. Open `TestCases.xlsx` to look up IDs, parameter values, and source workbook cells.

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

The baseline option runs without braking for comparison. This result is excluded from prediction template export.

The external controller predicts when the two vehicle outlines will overlap. It waits for the configured response delay before applying brakes. The default deceleration limit is 5 m/s² and the brake ramp limit is 15 m/s³. These limits and the available target observations affect whether the vehicle can stop in time.

With the example's default ground-truth observations, the 0.55 s response avoids contact. At 1.15 s the test vehicle hits the target at about 16.15 km/h. The example records the trigger, brake command, actual deceleration, and collision measurements. See the [CCCscp validation results](../../docs/validation.md).

![CCCscp intersection replays with 0.55 s and 1.15 s AEB response delays](../../docs/images/i71-aeb-comparison.png)

*Both frames show the vehicles at 12.03 s. The labels give the onset of deceleration and the measured outcome for each run.*

## Run an experiment at a different speed

Set the test vehicle's initial speed in 0.1 km/h steps. This example supports 10–50 km/h for CCRs and 20–50 km/h for CCCscp. AEB response delay accepts 0–1.50 s in 0.05 s steps.

```bash
matrix=$(python -m encap_runner.speed_experiment run --family CCRs \
  --speed-kmh 30.0 --reaction-s 0.55 --output "$work/ccrs-30")
experiment=$(python -m encap_runner.speed_experiment run --family CCRs \
  --speed-kmh 32.5 --reaction-s 0.55 --output "$work/ccrs-32-5")
python -m encap_runner.speed_experiment replay "$matrix"
python -m encap_runner.speed_experiment replay "$experiment"
```

Replay accepts the original output directory or the result directory printed by the command. You can rename or move the whole output directory.

At 30 km/h the CCRs example selects the matching reference case. At 32.5 km/h it adjusts the starting positions through the scenario's existing timing equations and checks actual speed in both the nominal trace and the closed-loop OSI capture. Its assessment records avoidance, impact speed, and impact time. Its case ID ends in `.engineering-325` and it has no prediction color or workbook address. Other speeds follow the same rule based on whether there is a matching reference row.

The CCRs reference rows use a stationary target and 50% overlap. The CCCscp speed comparison uses a 70 km/h target approaching from the near side at every speed. For matrix speeds it keeps a ReferenceDriver run alongside External AEB so the result can show the change in impact speed. Use the same initial speed in two runs to compare braking delay on its own.

Copyright (c) 2026 Xiao Pan. All rights reserved.
