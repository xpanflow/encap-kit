# License scope and third-party notices

## Project material

| Material | License |
| --- | --- |
| Original Python code, build scripts, tests, and future example code | [MIT](LICENSE) |
| Original documentation and illustrations, OpenDRIVE maps, OpenSCENARIO templates, and original portions of the data and parameter compilations | [CC BY 4.0](LICENSE-DATA) |

Attribute original assets to Xiao Pan. Keep the source and license information with the reused material and indicate changes. The license for the original compilation applies only to portions the project can license.

## Dependencies and sources

| Source | How ENCAP Kit uses it |
| --- | --- |
| [IVEX euroncap-rating-2026 5.4.10](https://pypi.org/project/euroncap-rating-2026/5.4.10/) | Installed as a dependency for rating. Its package metadata declares Apache-2.0. The separately generated workbook carries its own Euro NCAP copyright and IVEX credit. Obtain the template with the IVEX CLI. |
| [openpyxl 3.1.5](https://pypi.org/project/openpyxl/3.1.5/) | Installed as a dependency for reading and writing Excel workbooks. Openpyxl uses the MIT License. |
| [esmini v3.11.0](https://github.com/esmini/esmini/blob/v3.11.0/LICENSE) | The repository includes version and checksum metadata in the [simulator lock](third_party/esmini.lock.json). The simulator and its bundled resources keep their upstream terms. |
| [Euro NCAP protocols](https://www.euroncap.com/protocols/) | The matrices record test parameters, source sections, and workbook addresses. Consult the protocol publisher and its terms for source material. |
| [ASAM OpenDRIVE](https://www.asam.net/standards/detail/opendrive/) and [ASAM OpenSCENARIO XML](https://www.asam.net/standards/detail/openscenario-xml/) | The maps and scenarios use these file formats. ASAM publishes the standards and schemas. |

Copyright (c) 2026 Xiao Pan. All rights reserved.
