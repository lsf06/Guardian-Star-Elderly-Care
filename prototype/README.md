# 守护星 H1 · 期末样机资料包

> 状态：**外观手板文件已备，尚未打印。** 这是外观版，不含电子件。
> 当前功能真机仍是两个 Ø60 按键；H1 外观目标才是 60 mm 确认键 + 22 mm SOS 键。做功能版时先把红键换到 22 mm，并重新测试高度和手感，不要直接把外观件当功能件装。

## 里面有什么

| 文件 | 用途 |
|---|---|
| [`poster/guardianstar-poster-80x160.pdf`](poster/guardianstar-poster-80x160.pdf) | 80 × 160 cm 墙报，可直接送印；同目录有 1200 px 预览 JPG |
| [`h1/GS-H1_01_top-shell.stl`](h1/GS-H1_01_top-shell.stl) 等 6 个 STL | 3D 打印件：顶壳、底壳、金色腰线、确认键、SOS 键、雷达窗 |
| [`h1/GS-H1_00_display-assembly.stl`](h1/GS-H1_00_display-assembly.stl) | 装配位置参考，不建议整体打印 |
| [`h1/GS-H1_display-parts.3mf`](h1/GS-H1_display-parts.3mf) | 6 个零件分件 3MF，带装配坐标 |
| [`h1/GS-H1_2D-dimensions.pdf`](h1/GS-H1_2D-dimensions.pdf) | A3 2D 尺寸图：俯视 / 正视 / 底部格栅详图 |
| [`h1/GS-H1_2D-drawing.svg`](h1/GS-H1_2D-drawing.svg) | 2D 尺寸图的矢量源文件 |
| [`h1/GS-H1_BOM.xlsx`](h1/GS-H1_BOM.xlsx) | 6 个打印件清单 + 后续功能件参考 |
| [`h1/GS-H1_BOM.pdf`](h1/GS-H1_BOM.pdf) | BOM 的 PDF 预览版 |
| [`h1/GS-H1_internal-layout.svg`](h1/GS-H1_internal-layout.svg) | 内部预排布示意（概念，非结构签字图） |
| [`h1/GS-H1_dimensions.json`](h1/GS-H1_dimensions.json) | 关键尺寸与材料元数据 |
| [`factory/guardianstar-H1-factory-brief.pdf`](factory/guardianstar-H1-factory-brief.pdf) | 8 页工厂打样与对接资料 |
| [`factory/guardianstar-H1-1000-budget.xlsx`](factory/guardianstar-H1-1000-budget.xlsx) | 1000 元预算、询价对比、资料清单、打样时间表 |

## 关键尺寸

- 外形：Ø180 × 58 mm（壳体）；键帽高出 1.2 mm，最高点 59.2 mm。
- 壁厚：2.5 mm；三件式外壳 + 0.4 mm 凸起金色腰线。
- 确认键：Ø60；SOS 键：Ø22（X31 / Y37）。
- 前侧雷达窗：54 × 10 mm，中心高 19 mm。
- 后侧 USB-C：11 × 5 mm，中心高 14.5 mm。
- 底部扬声器格栅：5 × 5 孔，Ø2.2，节距 4.2 mm。
- 后侧散热槽：6 ×（2 × 8 mm），中心高 22 mm。

## 材料与工艺

- 手板建议：SLA 白色光敏树脂或 PETG，打磨后喷漆。
- 机身暖灰白 / 细砂纹；确认键暖白；SOS 键交通红；腰线香槟金金属漆。
- 雷达窗为独立烟灰透明件（PC 或透明树脂），**不能喷金属漆**，避免遮挡 24GHz 雷达。
- 3D 打印建议公差：SLA ±0.2 mm / FDM ±0.3 mm；装配间隙 0.3–0.5 mm。

## 价格与报价

- 1000 元是课程模拟预算，不是供应商报价。
- 询价至少 3 家；学校创客空间、嘉立创 3D 打印、魔猴网、本地手板厂都可以问。
- 价格以工厂正式报价为准；打样前确认是否含打磨、喷漆、色板、运费和税费。

## 证据边界

- 2026-12-17：红键 SOS 真机全链路通过（红键 → 本地事件 → WxPusher → 家属端四步处理）。80 项自动化测试通过。
- 真机已完成：树莓派 5、LD2410C 串口、门磁、红/绿键、9 条 MeloTTS 语音、USB 音箱、WxPusher、整机首跑、家属端页面、场景① SOS 闭环；场景② T02-1/T02-3；场景③ 两次“未回应”点名。
- 仍待跑：场景② T02-4 干净复测；场景③“正常回应”；雷达静默 / 门磁否决 / 断流；systemd 开机自启；采集日。
- 外壳文件 ≠ 实物已打；推送成功 ≠ 家属已确认。
- 页面中的场景、人体与产品视觉为 AI 生成示意图，带水印，不是实物照片。
