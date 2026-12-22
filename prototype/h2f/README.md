# 守护星 H2-F · 功能整合结构提案

本模型基于仓库 `prototype/h1/` 的 H1 外观手板（STL / SVG / dimensions / 2D 图纸）设计，外观几何沿用 H1；H2-F 只新增内部安装、按键固定、扬声器 / 散热、走线与壁挂结构，不另起一套外观。

> **状态：结构提案，未打印、未做功能验证，不是当前功能真机。**
> 当前功能真机仍是两个 Ø60 按键 + ABS 150×100×70 外壳（`docs/最小原型说明书_v0.4.md` L107–L108）。H1 / H2-F 的目标是 **60 mm 确认键 + 22 mm SOS 键**；22 mm 红色按键替换件仍需另行验证（`prototype/README.md` L3–L4、`README.md` L198、`prototype/h1/GS-H1_dimensions.json` L19）。**不要混版。**

## 1. 这一版改了什么

| 项目 | H1 外观手板 | H2-F 功能整合提案 |
|---|---|---|
| 外观 | Ø180 × 58 mm，三件式外壳，香槟金腰线 | 沿用 H1 外观几何 |
| 确认键 | Ø60，暖白（`GS-H1_dimensions.json` L14） | Ø60，绿色（与当前功能真机绿键语义一致；颜色为设计假设） |
| SOS 键 | Ø22，交通红，中心 X31 / Y37 | Ø22，交通红，中心 X31 / Y37 |
| 内部 | 无电子件，仅预留空间（`GS-H1_dimensions.json` L18） | 树莓派 5 安装柱、按键固定圈、走线筋、扬声器 / 散热孔、壁挂支架 |
| 雷达 | 前侧 54 × 10 mm 烟灰窗（`prototype/README.md` L28） | 保留窗与支架位；**P1 辅助，本代不启用** |
| 壁挂 | 未包含 | 150 × 150 mm 壁挂支架，15 mm 离墙间隙，2 个钥匙孔 |
| 状态 | 外观手板，未打印 | 结构提案，未打印；STEP 已校验，STL 水密 |

## 2. 零件与文件（7 个零件，分文件，STEP 优先）

| # | 零件 | STEP | STL | 作用 |
|---|---|---|---|---|
| 01 | 顶壳 | [`step/GS-H2F_01_top-shell_v2.step`](step/GS-H2F_01_top-shell_v2.step) | [`stl/GS-H2F_01_top-shell_v2.stl`](stl/GS-H2F_01_top-shell_v2.stl) | 外观面、按键孔、雷达窗、按键固定圈 |
| 02 | 底壳 | [`step/GS-H2F_02_bottom-shell_v2.step`](step/GS-H2F_02_bottom-shell_v2.step) | [`stl/GS-H2F_02_bottom-shell_v2.stl`](stl/GS-H2F_02_bottom-shell_v2.stl) | Pi 5 安装柱、壁挂孔、电源口、走线筋、扬声器 / 散热孔 |
| 03 | 金色腰线 | [`step/GS-H2F_03_trim-ring_v2.step`](step/GS-H2F_03_trim-ring_v2.step) | [`stl/GS-H2F_03_trim-ring_v2.stl`](stl/GS-H2F_03_trim-ring_v2.stl) | 外观腰线 |
| 04 | 绿色确认键 | [`step/GS-H2F_04_confirm-key-green_v2.step`](step/GS-H2F_04_confirm-key-green_v2.step) | [`stl/GS-H2F_04_confirm-key-green_v2.stl`](stl/GS-H2F_04_confirm-key-green_v2.stl) | Ø60 主动确认键 |
| 05 | 红色 SOS 键 | [`step/GS-H2F_05_sos-key-red_v2.step`](step/GS-H2F_05_sos-key-red_v2.step) | [`stl/GS-H2F_05_sos-key-red_v2.stl`](stl/GS-H2F_05_sos-key-red_v2.stl) | Ø22 SOS 键 |
| 06 | 烟灰雷达窗 | [`step/GS-H2F_06_radar-window_v2.step`](step/GS-H2F_06_radar-window_v2.step) | [`stl/GS-H2F_06_radar-window_v2.stl`](stl/GS-H2F_06_radar-window_v2.stl) | 54 × 10 mm 雷达窗；不喷金属漆 |
| 07 | 壁挂支架 | [`step/GS-H2F_07_wall-mount_v2.step`](step/GS-H2F_07_wall-mount_v2.step) | [`stl/GS-H2F_07_wall-mount_v2.stl`](stl/GS-H2F_07_wall-mount_v2.stl) | 150 × 150 mm，2 个钥匙孔，4 个固定孔 |

**不要整体打印**；每个零件单独切片。装配位置见 [GS-H2F_2D-dimensions.pdf](GS-H2F_2D-dimensions.pdf) 与 [GS-H2F_internal-layout.pdf](GS-H2F_internal-layout.pdf)。清单与体积见 [GS-H2F_manifest.json](GS-H2F_manifest.json)。

## 3. 关键尺寸与制造约束

- 外形：Ø180 × 58 mm；键帽最高约 59.2–59.35 mm。
- 壳体壁厚：2.5 mm；内部加强 / 固定特征局部最小约 1.0 mm；满足“整体 ≥1.2 mm、局部 ≥0.8 mm”的展示模型要求，但打印前仍需按切片结果确认。
- 确认键：Ø60；SOS 键：Ø22，中心 X31 / Y37；前侧雷达窗 54 × 10 mm；后侧 USB-C 11 × 5 mm；底部扬声器格栅 5 × 5 孔、Ø2.2、节距 4.2 mm；后侧散热槽 6 ×（2 × 8 mm）。
- 壁挂：4 × Ø3.4 mm 固定孔，半径 70 mm；支架 2 个钥匙孔；离墙 15 mm，便于散热与走线。
- 打印建议：SLA 光敏树脂或 PLA / PETG；FDM 建议 0.12–0.16 mm 层高、0.4 mm 喷嘴；装配间隙 0.3–0.5 mm。
- 颜色（提案）：机身暖灰白 / 细砂纹；确认键绿色；SOS 键交通红；腰线香槟金；雷达窗烟灰透明。H1 外观手板的确认键为暖白（`GS-H1_dimensions.json` L14），H2-F 改为绿色属于与当前功能真机对齐的配色假设，需确认后再喷漆。

## 4. 仓库已确认硬件

| 项目 | 仓库依据 | H2-F 的处理 |
|---|---|---|
| 树莓派 5 + 5V/5A | `README.md` L129、L140；`docs/最小原型说明书_v0.4.md` L104 | 底壳 4 × M2.5 安装柱；安装孔距 58 × 49 mm 为假设 |
| LD2410C 雷达 | `README.md` L18、L25、L37、L170 | 前侧 54 × 10 mm 窗 + 内部支架位；**P1 辅助，本代不启用** |
| MC-38 有线门磁 | `README.md` L129、L170；`docs/最小原型说明书_v0.4.md` L106 | 外置件；底壳留走线口 / 线夹位（外置线不进入内部结构） |
| Ø60 自复位按键 ×2（绿 / 红） | `docs/最小原型说明书_v0.4.md` L107；`docs/项目说明书.md` L138–L139 | 当前功能真机；H2-F 目标改为 60 mm 确认 + 22 mm SOS，需换键后重测 |
| USB 音箱 | `docs/最小原型说明书_v0.4.md` L112；`README.md` L170 | 外置；底部 5 × 5 扬声器格栅与内部走线位 |
| 5V/5A 电源 | `README.md` L140；`docs/最小原型说明书_v0.4.md` L104 | 后侧 USB-C 11 × 5 mm 入口 |
| ABS 150×100×70 外壳 | `docs/最小原型说明书_v0.4.md` L108 | 当前功能真机外壳；H2-F 不作为其替代品，不混版 |
| 109 项自动化测试 / 三项核心验收场景 | `README.md` L18、L168；`docs/测试记录.md` | 属于软件 / 真机验收，不是 H2-F 结构验收 |
| H1 外观手板 | `prototype/README.md` L3–L4；`README.md` L195–L198；`prototype/h1/GS-H1_dimensions.json` L6–L19 | 外观基线；未打印，不含电子件 |
| 用户访谈 0 人 | `README.md` L18、L176 | 结构决策仍需用户验证；本文件不虚构访谈 |

## 5. 设计假设（待实机测量后修正）

| 假设 | 当前取值 | 依据 / 风险 |
|---|---|---|
| 树莓派 5 安装孔距 | 58 × 49 mm，4 × M2.5 | 仓库未给出结构安装尺寸；按常见 Pi 5 孔位假设，必须用实物板卡复核 |
| 安装柱高度 | 8 mm（底壳内） | 需按 Pi 5、USB-C 插头、散热空间复核 |
| 壁挂固定孔 | 4 × Ø3.4 mm，半径 70 mm | H2-F 结构提案；仓库无壁挂结构 |
| 壁挂支架钥匙孔 | 2 个，位于 Y = ±35 mm | 待承重与挂装方式确认 |
| 按键固定圈 | 60 mm / 22 mm，卡口式 | 需按实际按键背深、行程、手感复核 |
| 扬声器格栅 | 5 × 5 孔，Ø2.2，节距 4.2 mm | 沿用 H1 外观；需按 USB 音箱实际腔体与声学复核 |
| 散热槽 | 6 ×（2 × 8 mm） | 沿用 H1 外观；需按 Pi 5 满载温升复核 |
| 雷达窗 | 54 × 10 mm，烟灰透明，不喷金属漆 | 沿用 H1；需按 LD2410C 实际装配与 24 GHz 透波复测 |
| 内部走线 | 沿底壳内壁走线筋，USB 音箱 / 门磁外置 | 仓库无走线尺寸；需按线长、弯曲半径与装配顺序复核 |
| 壁厚 | 壳体 2.5 mm；局部 ≥1.0 mm | 满足展示模型最小壁厚；局部特征仍需切片确认 |
| 确认键颜色 | 绿色 | 与当前功能真机语义一致；H1 外观为暖白，属配色假设 |
| 后端接口 | 后侧 USB-C 11 × 5 mm | H1 外观文件；需按实际 5V/5A 供电器端子复核 |

## 6. 证据边界

- **已确认**：H1 外观文件存在且未打印；当前功能真机为两个 Ø60 按键 + ABS 外壳；仓库已有 109 项自动化测试与三项核心验收场景通过；P1 雷达辅助不启用。
- **未确认**：H2-F 未打印、未装配、未做温升 / 声学 / 跌落 / 挂装测试；Pi 5 孔距、壁挂、按键固定、走线、材料与颜色均为设计假设。
- **不要宣称**：H2-F 已实现、H1 已量产、雷达已用于跌倒识别、系统能判断老人是否安全。
- **下一步**：打印 1 套（3 个主体件 + 2 个键 + 雷达窗 + 支架），用实际 Pi 5、按键、USB 音箱、5V/5A 电源试装；记录孔位、间隙、温升、走线与手感，再回写本文件。
