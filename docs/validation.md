# I71 validation results

I71 is a CCCscp test in which two vehicles cross at an intersection. The test vehicle approached at 20 km/h and the target at 70 km/h. The result maps to cell I71 of the `FC - Car & PTW pred.` worksheet.

The simulations used esmini 3.11.0 build 6481 and OSI 3.5.0 on Linux x86_64. The Kit evaluated collision measurements from the recorded data and used IVEX 5.4.10 to obtain the prediction color.

| Configuration | Observation | Prediction |
| --- | --- | --- |
| Nominal scenario | The vehicles reached their reference points within 5 ms of each other. | — |
| esmini ReferenceDriver | The test vehicle hit the target at 20.00 km/h. The recording contained 1,601 OSI frames. | Red |
| External AEB with a 0.55 s response delay | The test vehicle avoided contact. | Green |
| External AEB with a 1.15 s response delay | The test vehicle hit the target at 16.15 km/h. | Red |

The reference run and both external AEB runs were replayed to check the measured results. The reference assessment generated an engineering workbook and an IVEX-format prediction workbook. Reading the prediction workbook back confirmed the Red value and fill in cell I71.

Copyright (c) 2026 Xiao Pan. All rights reserved.
