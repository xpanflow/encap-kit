# Reference validation results

## I71

I71 is a CCCscp test in which two vehicles cross at an intersection. The test vehicle approached at 20 km/h and the target at 70 km/h. The result maps to cell I71 of the `FC - Car & PTW pred.` worksheet.

The simulations used esmini 3.11.0 build 6481 and OSI 3.5.0 on Linux x86_64. The Kit evaluated collision measurements from the recorded data and used IVEX 5.4.10 to obtain the prediction color.

| Configuration | Observation | Prediction |
| --- | --- | --- |
| Nominal scenario | The vehicles reached their reference points within 5 ms of each other. | — |
| esmini ReferenceDriver | The test vehicle hit the target at 20.00 km/h. The recording contained 1,601 OSI frames. | Red |
| External AEB with a 0.55 s response delay | The test vehicle avoided contact. | Green |
| External AEB with a 1.15 s response delay | The test vehicle hit the target at 16.15 km/h. | Red |

The reference run and both external AEB runs were replayed to check the measured results. The reference assessment generated an engineering workbook and an IVEX-format prediction workbook. Reading the prediction workbook back confirmed the Red value and fill in cell I71.

## CCRs speed comparison

The test vehicle approached a stationary target with 50% overlap. Both runs used the reference AEB controller with a 0.55 s response delay. Their recorded data reproduced the measured impact speeds.

| Initial speed | Impact speed | Result |
| --- | ---: | --- |
| 30.0 km/h | 7.23 km/h | Matrix cell G5, Brown |
| 32.5 km/h | 11.27 km/h | Engineering measurement |

The 32.5 km/h run has a separate case ID and no prediction cell. See the [esmini examples](../examples/esmini/README.md) to reproduce both speeds.

## Six-family reference regression

| Family | Nominal and closed-loop pairs | Prediction cells |
| --- | ---: | ---: |
| CCCscp | 33 | 33 |
| CCRs | 56 | 56 |
| CPNA | 60 | 60 |
| CPNCO | 36 | 36 |
| CCFtap | 16 | 12 |
| Road Edge | 36 | 36 |
| Total | 237 | 233 |

The 474 simulations produced 119 Green, 76 Red, 19 Orange, and 19 Brown predictions, with zero technical failures. The four CCFtap cells J64–J67 carry engineering measurements and are blank in the prediction workbook. Independent OSI replay checked all 237 results and the project inventory contained 3,926 verified files.

The [reference measurements](../tests/acceptance/fixtures/r08-reference.json) record asset hashes, measured KPIs, and the expected value and fill at each prediction address. See the [development guide](development.md) to reproduce the comparison.

Copyright (c) 2026 Xiao Pan. All rights reserved.
