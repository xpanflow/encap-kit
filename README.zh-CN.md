# ENCAP Kit

[English](README.md)

我做 ENCAP Kit，是为了让 Excel 里的每项预测都能追溯到具体场景、控制器设置和仿真记录。它是一个面向 Euro NCAP 2026 虚拟测试的 Python 工具包，带本地 esmini 示例和在线回放。

— [Xiao Pan](https://github.com/xpanflow)

## ▶️ 从 I71 看起

测试车以 20 km/h 行驶，目标车以 70 km/h 横穿同一个路口。打开网页，拖动时间轴就能看到两车何时接触，以及当时的速度。[回放 I71](https://encap.xpan.dev/evidence/?cell=I71)

[![I71 回放停在首次接触时刻，显示车辆位置、速度曲线和碰撞测量值](docs/images/website-replay.png)](https://encap.xpan.dev/evidence/?cell=I71)

保持相同的起始条件，用外部 AEB 改变反应延迟。延迟为 0.55 秒时，测试车停在交叉路径之前。延迟为 1.15 秒时，撞击速度为 16.15 km/h。[复现这组对比](examples/esmini/README.md#compare-external-aeb)

- 🗺️ 从[场景图解](docs/scenario-gallery.md)或[交互场景目录](https://encap.xpan.dev/scenarios/)查看六族场景。
- 🎛️ [仿真实验室](https://encap.xpan.dev/lab/)可以对比公开预设。受邀用户可调整初始车速和 AEB 反应延迟，提交新仿真。[esmini 示例](examples/esmini/README.md#run-an-experiment-at-a-different-speed)可在本地运行。
- 🌐 [项目网站](https://encap.xpan.dev) · [协议库](https://encap.xpan.dev/protocols/)

## 一次测试怎么跑

1. **生成场景。** Kit 读取矩阵中的测试参数，生成 OpenSCENARIO、OpenDRIVE 和清单。以路口场景为例，两车的起点随速度计算，使各自参考点按设定时刻到达冲突点。[场景公式](docs/specs/EuroNCAP-2026-Mathematical-Spec.md)
2. **运行与量测。** esmini 示例先跑名义工况检查布置，再跑闭环评估控制器。Kit 从 OSI 真值计算 KPI，再用 IVEX 5.4.10 判色。[Python API](docs/api.md)
3. **回查结果。** 用同一个用例 ID 找到输入、实跑记录和 Excel 结果。保留的记录可用于复算 KPI。[协议与工作簿对照](docs/specs/EuroNCAP-2026-Scenario-Traceability-Requirements.md)

六族回归覆盖 **237 个用例，共 474 次仿真**。Excel 写入 233 个预测。另有 4 个 CCFtap 用例的协议检查点待确认，相应预测格留空并保留工程测量。[验证结果](docs/validation.md)

## 🐍 在本地运行

在检出目录使用 Python 3.12 或更高版本。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -c 'from encap_kit import get_catalog; print(len(get_catalog()["cases"]))'
```

命令输出 `33`，对应默认 CCCscp 目录。也可以用 `python -m pip install /path/to/encap_kit-0.1.0-py3-none-any.whl` 安装已构建的 wheel。

- [生成场景和接入仿真器](docs/user-guide.md)
- [用 esmini 运行测试、导出 Excel 和试跑自定义车速](examples/esmini/README.md)
- [构建与测试](docs/development.md)
- [许可与来源](THIRD_PARTY_NOTICES.md)

Copyright (c) 2026 Xiao Pan. All rights reserved.
