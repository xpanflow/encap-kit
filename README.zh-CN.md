# ENCAP Kit

ENCAP Kit 是一个 Python 工具包，用于生成 Euro NCAP 2026 虚拟测试场景、计算 KPI 和导出工程 Excel。可以接入自己的仿真器，也可以用本地 esmini 示例复现完整流程。

## 快速上手

在检出目录使用 Python 3.12 或更高版本。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -c 'from encap_kit import get_catalog; print(len(get_catalog()["cases"]))'
```

命令输出 `33`，对应默认 CCCscp 目录。也可以用 `python -m pip install /path/to/encap_kit-0.1.0-py3-none-any.whl` 安装已构建的 wheel。

源目录有 1,281 个测试格。Kit 支持六族共 237 格，参考回归产出 233 个预测。另有 4 个 CCFtap 格缺少已核实的协议检查点，保留工程测量，预测格留空。

- [用户指南](docs/user-guide.md)
- [Python API](docs/api.md)
- [esmini、外部 AEB 和自定义车速](examples/esmini/README.md)
- [协议追溯](docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md)
- [技术验证结果](docs/validation.md)
- [开发指南](docs/development.md)
- [许可与来源](THIRD_PARTY_NOTICES.md)
- [项目网站和交互示例](https://encap.xpan.dev)
- [English README](README.md)

Copyright (c) 2026 Xiao Pan. All rights reserved.
