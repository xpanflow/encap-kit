# ENCAP Kit

[English](README.md)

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

## 🌐 在线体验

打开 [encap.xpan.dev](https://encap.xpan.dev)，可以查看测试怎么设置，也可以看参考仿真实际跑出了什么结果。

- 🗺️ 浏览六个受支持的场景族，并查阅[协议库](https://encap.xpan.dev/protocols/)。[场景浏览](https://encap.xpan.dev/scenarios/)
- ▶️ 按 Excel 单元格找到对应的 esmini 实跑记录，拖动时间轴查看速度、接触时刻和 KPI。[证据与回放](https://encap.xpan.dev/evidence/?cell=I71)
- 🎛️ 对比不同车速和 AEB 反应延迟的公开预设。受邀用户可修改参数并提交新的在线仿真，也可以用 [esmini 示例](examples/esmini/README.md#run-an-experiment-at-a-different-speed)在本地运行。[仿真实验室](https://encap.xpan.dev/lab/)

[![I71 闭环回放停在首次接触时刻，旁边显示速度曲线和碰撞测量值](docs/images/website-replay.png)](https://encap.xpan.dev/evidence/?cell=I71)

*I71 的实跑回放。车辆在第 12 秒首次接触，撞击速度为 20 km/h。*

## 📚 文档

- 📘 [用户指南](docs/user-guide.md)与 [Python API](docs/api.md)
- 🗺️ [六族场景图解](docs/scenario-gallery.md)
- 🧪 [esmini、外部 AEB 和自定义车速](examples/esmini/README.md)
- 📋 [协议追溯](docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md)与[验证结果](docs/validation.md)
- 🛠️ [开发指南](docs/development.md)与[许可和来源](THIRD_PARTY_NOTICES.md)

Copyright (c) 2026 Xiao Pan. All rights reserved.
