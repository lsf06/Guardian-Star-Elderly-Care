# 守护星 H1 / H2-F · 期末样机资料包

> 状态：**H1 外观手板 / H2-F 结构提案文件已备，均尚未打印。** H1 是外观版，不含电子件；H2-F 是功能整合提案，未打印、未功能验证。
> 当前功能真机仍是两个 Ø60 按键；H1 / H2-F 的目标才是 60 mm 确认键 + 22 mm SOS 键。做功能版时先把红键换到 22 mm，并重新测试高度和手感，不要直接把外观件当功能件装。

## 里面有什么

| 文件 | 用途 |
|---|---|
| [`poster/guardianstar_poster_800x2000_CMYK.pdf`](poster/guardianstar_poster_800x2000_CMYK.pdf) | 800 × 2000 mm 墙报，CMYK、300 dpi 嵌入图，可直接送印；同目录有 PNG 预览；旧的 80×160 cm 版已过时 |
| [`h2f/README.md`](h2f/README.md) | H2-F 功能整合结构提案：H1 外观基线 + 内部安装 / 壁挂；含仓库事实表、设计假设与文件清单 |
| [`h1/GS-H1_01_top-shell.stl`](h1/GS-H1_01_top-shell.stl) 等 6 个 STL | 3D 打印件：顶壳、底壳、金色腰线、确认键、SOS 键、雷达窗 |
| [`h1/GS-H1_00_display-assembly.stl`](h1/GS-H1_00_display-assembly.stl) | 装配位置参考，不建议整体打印 |
| [`h1/GS-H1_display-parts.3mf`](h1/GS-H1_display-parts.3mf) | 6 个零件分件 3MF，带装配坐标 |
| [`h1/GS-H1_2D-dimensions.pdf`](h1/GS-H1_2D-dimensions.pdf) | A3 2D 尺寸图：俯视 / 正视 / 底部格栅详图 |
| [`h1/GS-H1_2D-drawing.svg`](h1/GS-H1_2D-drawing.svg) | 2D 尺寸图的矢量源文件 |
| [`h1/GS-H1_BOM.xlsx`](h1/GS-H1_BOM.xlsx) | 6 个打印件清单 + 后续功能件参考 |
| [`h1/GS-H1_BOM.pdf`](h1/GS-H1_BOM.pdf) | BOM 的 PDF 预览版 |
| [`h1/GS-H1_internal-layout.svg`](h1/GS-H1_internal-layout.svg) | 内部预排布示意（概念，非结构签字图） |
| [`h1/GS-H1_dimensions.json`](h1/GS-H1_dimensions.json) | 关键尺寸与材料元数据 |
| [`h2f/`](h2f/) | H2-F 功能整合提案：7 个分离零件 STEP/STL、内部布局 PDF/PNG、2D 尺寸图、manifest、仓库→模型映射表；**未打印、未功能验证** |
| [`factory/guardianstar-H1-factory-brief.pdf`](factory/guardianstar-H1-factory-brief.pdf) | 8 页工厂打样与对接资料（H1） |
| [`factory/guardianstar-H1-1000-budget.xlsx`](factory/guardianstar-H1-1000-budget.xlsx) | 1000 元预算、询价对比、资料清单、打样时间表（H1） |
| [`factory/guardianstar-factory-handoff-2026-12-20.pdf`](factory/guardianstar-factory-handoff-2026-12-20.pdf) | H2-F 一页工厂交底单：文件、材料/颜色、7 个零件、边界、成本口径、5 步流程 |
| [`factory/guardianstar-h2f-budget-2026-12-20.xlsx`](factory/guardianstar-h2f-budget-2026-12-20.xlsx) | H2-F 打样与物料预算；金额为估算，以实际询价为准 |
| [`factory/README.md`](factory/README.md) | H2-F 交底说明与报价前确认清单 |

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

- 2026-12-17：红键 SOS 真机全链路通过（红键 → 本地事件 → 家属端响应闭环）。**82 项自动化测试通过（当时；2026-12-21 增至 88 项：+三阶段禁止跳步/60 秒补发上限/漏斗/时间线 4 项 + systemd HOME/日志 2 项；2026-12-22 增至 109 项：+补发文案/退避封顶/漏斗口径/note 必填 5 项 + 自动化脚本 16 项）**。
- 三项核心验收场景通过：① 红键 SOS 闭环；② 断网 / 重启补发 T02-1~4；③ 定时主动确认“正常回应 + 未回应”。
- 2026-12-18：systemd 开机自启真机通过；采集日完成（7 个完整会话，sit 134.5 min；T=90 静坐误问候 21.4/24h，P1 不启用）。
- 2026-12-19：4.4 真实模式 A/B/C（雷达静默 / 门磁否决 / 离家）与 4.5 断流均通过；P1 辅助验证但本代不启用。
- 外壳文件 ≠ 实物已打；推送成功 ≠ 家属已确认；H2-F 未打印、未功能验证。
- 新网站不再使用 AI 生成图作为主视觉，改用 H2-F 结构提案渲染与内部图；旧 AI 图仅作历史设计资料。
