# 守护星 Guardian

> **独居老人居家主动求助与异常确认终端**
>
> 第一代方向（B）：老人无法主动求助时，帮助家属发现。它是一套在老人无法主动联系家属时，主动发起确认、识别未响应、通知家属并记录人工处理过程的居家求助辅助系统。
>
> **第一代最小可验证产品 = 一键求助（红键 SOS） + 主动确认 + 家属响应闭环。** 雷达不可观测迹象询问是 P1 辅助触发（验证后启用）；自动跌倒识别、生命体征、AI 陪聊、全屋覆盖均为 P2。
>
> **不做跌倒识别，也不诊断疾病。** 它是居家求助辅助系统，不是医疗设备，不能代替人工照护。

> **三份核心文档（产品与工程分开）**
> 01 [docs/产品定义与价值验证说明.md](docs/产品定义与价值验证说明.md) — 为什么做、为谁、解决什么问题、怎么验证价值
> 02 [docs/最小原型说明书_v0.4.md](docs/最小原型说明书_v0.4.md) — 第一代最小原型怎么做、怎么测、边界在哪
> 03 [docs/真实场景验证报告.md](docs/真实场景验证报告.md) — 只记真实访谈、原始数据、测试结果与失败案例（当前为空报告）

![一次异常静默事件的完整生命周期](docs/figs/silence_timeline.svg)

> **这是早期原型，不是成品。** 状态机和协议能跑；2026-12-17 真机已完成初始化、串口、雷达、门磁、红/绿键、9 条语音、USB 音箱、WxPusher、整机首跑、家属端页面、三个核心验收场景（①红键 SOS 闭环；②断网/重启补发 T02-1~4 全通过；③定时平安确认“正常回应 + 未回应”均通过）；雷达识别人已复核（`test_radar.py` 10.0 帧/秒、坏帧 0、坐雷达前状态 `both/still`）；整机另提供 `--demo-radar` 演示模式（用 `data/demo_radar.txt` 的 `1/0` 模拟“看到人/看不到人”，终端 `[DEMO]` 明示模拟，便于有人围观时展示，非真实雷达）；82 项自动化测试通过。4.5 雷达断流已真机通过（`EV-20261217-231655-A01389` 故障播 fault.wav、拔线时红键 SOS `EV-20261217-231712-7F9FE2`、插回后自动关闭故障）；2026-12-18 systemd 开机自启真机通过（安装后与 `sudo reboot` 后 `verify_autostart.sh` 均 PASS 8/8，重启后两个服务自动拉起、8080 监听）；2026-12-18 采集日完成（7 个完整会话、sit 134.5min；T=90 空房/离场/躺平误问候 0、静坐误问候 21.4/24h——`sit_more` 坐着时雷达短暂丢静止目标 2 次，如实记录，P1 雷达辅助不启用）；4.6 剩余 3 行（绿键确认/雷达静默询问/开门离场）2026-12-19 **真实模式 A/B/C 全部真机通过**（A：`EV-20261219-153123-EBC77B`；B：`[RESOLVED]`+`ask_ok:1`；C：`away.wav`→`[home]`，测试记录 43）；之前也用 `--demo-radar` 演示模式通过（`EV-20261218-192441-4E1232`，测试记录 42）；用户访谈 0 人，尚无长期多家庭数据。哪些是真的、哪些还没发生，以 [docs/设计与现实_分界说明.md](docs/设计与现实_分界说明.md) 为准。

## 它做什么

- **红键 SOS（P0，最高优先级；2026-12-17 真机全链路通过）**：独立线程处理（`sos_service.py`），不依赖雷达串口、不依赖主循环空闲、不依赖云端语音模型；雷达串口打不开时程序不退出仍可按键，按下即落盘事件并由后台通知。断网时本地记录并明确播报「当前通知未成功发送」，不播报「已通知家人」；重复按键不重复建单/推送。
- **主动确认（P0）**：按家庭可配置的计划（9:00 / 20:00 只是原型的默认值）语音请老人拍键确认；未完成确认则升级通知家属。绿键只证明「本次主动确认完成」，不证明老人安全；完成消息先写入 `family_messages` 账本再推送，失败保留待发并按退避重试。
- **家属响应闭环（P0，代码已写，软件测试通过；2026-12-17 红键 SOS 真机全链路通过）**：统一事件管理 + 主联系人/备用联系人 + 超时未认领升级 + 处理记录；极简家属端「守护星 · 家庭事件中心」网页（已收到通知 → 我正在联系老人 → 我正在前往或已联系其他帮助人员 → 已确认处理结果），**仅点已收到不能关闭事件**；主/备联系人均未认领时本地周期再次提示。
- **雷达异常迹象询问（P1 辅助）**：LD2410C 雷达发现「原本可见，现在不可观测」且门未开，先语音询问；它只是异常迹象，不是危险检测，验证后启用。
- **设备故障（P0）**：断网 / 断流 / 重启后如实记录并恢复；5 s 无帧判 FAULT（设备不可观测），不与「目标不可观测」合并。
- **家属通知**：企业微信群机器人 / WxPusher / PushPlus / Server酱，配几个发几个；支持 `GUARDIAN_BACKUP_*` 独立备用通道（未配置时回退主通道并在消息前缀明确标注，不冒充独立联系人）；不配就只打印，不假装送到。配法见 [docs/微信推送配置.md](docs/微信推送配置.md)。
- **进程守护与运维**：`deploy/*.service` systemd 进程守护（2026-12-18 真机通过，重启后自动拉起）、`tools/soak_test.py` 软件长跑、`tools/metrics.py` 只读指标脚本（空库不编造比率）。
- **明确不做**：自动跌倒识别、呼吸/心率监测、全屋覆盖、医疗建议、AI 陪聊（P2 可选扩展，移出第一代 MVP）。

### 第一代要回答的问题

| 场景 | 第一代靠什么 | 状态 |
|---|---|---|
| 老人能按红键求助 | 红键 SOS → 统一事件落盘 → 后台通知 → 家属认领并记录处理 | 2026-12-17 真机全链路通过（WxPusher + 家属端四步） |
| 老人按时完成主动确认 | 到点语音确认（时间可配置），未响应升级并创建 checkin_missed 事件 | 真机“未回应”（2 次）与“正常回应”均通过 |
| 老人在雷达里长时间不可观测且未回应 | 语音询问 → 未回应升级并创建 radar_anomaly 事件（P1 辅助，验证后启用） | 真机通过（2026-12-19 A/B/C，测试记录 43）；采集日 T=90 静坐误问候 21.4/24h（测试记录 41），P1 不启用 |
| 设备断网 / 断流 / 重启 | device_fault 事件落盘 + 通知重试/补发 + 重启恢复未关闭事件 | T02-1/T02-3/T02-4 均通过；4.5 雷达断流真机通过（故障 `EV-...A01389`、期间红键 SOS `EV-...7F9FE2`、恢复自动关闭） |

> 红键 SOS、场景②③、4.5 断流、systemd 开机自启、采集日、4.4 真实模式（A/B/C）与演示模式均已完成。采集数据为单轮单房间实测（sit 134.5min，T=90 静坐误问候 21.4/24h），尚无长期多家庭数据；用户访谈 0 人；哪些是设计、哪些已发生，以 [docs/设计与现实_分界说明.md](docs/设计与现实_分界说明.md) 和 [docs/真实场景验证报告.md](docs/真实场景验证报告.md) 为准。
> 推送平台只回「已受理」，没有已读回执；设备通知成功 ≠ 家属已确认，家属确认 ≠ 老人已得到帮助。

### 架构分层：旧状态机只作 P1 辅助，不再承担 SOS

| 层 | 组成 | 代码位置 | 当前状态 |
|---|---|---|---|
| P0 主动求助与确认 | 红键 SOS、绿键确认、定时主动确认 | `src/sos_service.py` 独立线程；`src/guardian.py` 主动确认分支 | 红键 SOS 真机全链路通过；主动确认“未回应”与“正常回应”均真机通过 |
| 统一事件中心 | 事件落盘、通知、认领、处理、关闭、无人认领提示、进程守护与指标 | `src/event_manager.py` / `src/notifier.py` / `src/family_center.py` / `src/delivery.py` / `src/reminders.py` / `deploy/` / `tools/metrics.py` | 红键 SOS、断网补发 T02-1~4、家属端认领关闭真机通过；systemd 重启后自启真机通过（2026-12-18） |
| P1 环境感知辅助 | LD2410C 雷达静默、门磁离家、按键消解、每日点名 | `src/guardian.py` / `src/ld2410.py` | 真机 4.4 真实 A/B/C 通过（测试记录 43，2026-12-19）、演示模式也通过（42）、4.5 断流通过；采集日阈值未标定/静坐 21.4/24h 如实 |

`guardian.py` 仍保留旧的雷达静默判定、门磁离家判断、按键消解、每日点名，但它们属于 P1 环境感知辅助触发，升级后统一进入事件中心；红键 SOS 由 `sos_service` 直接落盘/通知/播报，不经过雷达串口或旧状态机。这样以后更换传感器或主控，不需要重写核心求助业务。

## 怎么工作

雷达每 100 ms 一帧，门磁判断是否离家。判定不是「连续 N 秒没有帧」——真实雷达每隔十几秒会冒一帧杂散「看到人」，那样会把计时器永远打断；所以判的是**窗口内「看到人」帧占比 ≤ 20%**。

设计节奏：90 s 首问 → 105 s 补问 → 120 s 推送。另有三条约束：5 s 收不到任何帧判「设备异常」而非「人消失」；上电自检提示摆放；事件结束后锁存直到人重新出现或门开。

完整逻辑、哪些情况**不会**响、规格参数见 [docs/项目说明书.md](docs/项目说明书.md)。

## 快速开始（无需硬件）

```bash
git clone https://github.com/lsf06/Guardian-Star-Elderly-Care.git
cd Guardian-Star-Elderly-Care
python src/mock_run.py                            # 约 3 秒：问候 4 次 / 推送 1 次 / 对话 1 次
python src/demo_keyboard.py --no-gpio --no-audio  # 键盘模拟传感器：1 人消失 / 5 按键 / 3 开门
python src/selftest.py                            # 协议自检：用官方 V1.09 原文帧逐字节校验
python src/preflight.py                           # 环境体检：依赖 / 语音 / 串口 / 声卡（缺硬件只 WARN）
python src/install_check.py                       # 安装自检三态：ready / degraded / not_ready
```

> 所有命令都在**仓库根目录**执行，否则 `import` 找不到 `src/`。
> `mock_run.py` 自动播完整剧本，最后含回归测试：升级后继续静默 5 分钟，必须不再产生事件。演示录屏见 [demo/mock_run.mp4](demo/mock_run.mp4)。

## 第一代最小原型代码（v1.0：SOS + 主动确认 + 家属响应闭环）

| 模块 | 作用 |
|---|---|
| [src/event_manager.py](src/event_manager.py) | 统一事件管理层：sos / checkin_missed / radar_anomaly / device_fault 四类事件落 SQLite（`data/guardian_events.db`），通知状态、认领、处理动作、关闭时间、主/备联系人超时升级；记录通知日志（`notify_log`）、平台受理/联系/前往/关闭与无人认领时间戳、连续未响应次数、设备心跳（`device_health`）与启动次数；新增 `family_messages` 表记录主动确认完成等非事件消息（`msg_key` 幂等、发送状态/尝试次数/错误、重启恢复待发）；旧库自动补列迁移 |
| [src/notifier.py](src/notifier.py) | 后台通知线程：先落盘再发送；发送结果写回事件的 `notification_status`；通知按事件 ID 幂等、断网失败标记 `failed` 并按退避重试；备用通知使用 `事件ID#backup` 幂等键；主动确认完成消息走 `send_message` 入账发送；正常退出时排空队列 |
| [src/sos_service.py](src/sos_service.py) | 红键 SOS 独立服务：GPIO 回调只入队，独立线程负责事件落盘、通知提交、可打断普通播报的本地语音；重复按键在未关闭/短窗口内不重复建单与推送 |
| [src/delivery.py](src/delivery.py) | 投递队列：按 `event_id` 幂等复用待发记录；每次发送尝试记录开始/结束时间与结果（`delivery_attempts`）；离线补发不重复发送；默认库路径为基于仓库根目录的绝对路径 |
| [src/family_center.py](src/family_center.py) | 极简家属端网页「守护星 · 家庭事件中心」（标准库 http.server，无额外依赖）：① 我已收到通知 ② 我正在联系老人 ③ 我正在前往 / 已联系其他帮助人员 ④ 已确认处理结果；**仅点已收到不能关闭事件，必须填处理动作**；角色由 token 决定（页面不再弹角色选择）；展示设备心跳在线/离线、最近主动确认推送、主动确认完成消息状态、主/备通知通道配置与各步骤响应时间；未预期异常返回 500 JSON 兜底；对外监听无 token 拒绝启动 |
| [src/reminders.py](src/reminders.py) | 无人认领事件周期本地提示：主/备联系人均未认领且超过间隔（默认 600 s）时再次本地播报，语音键 `unclaimed`（未单独录音时回退 `sos.wav`） |
| [src/health.py](src/health.py) | 设备心跳客户端：本地共享 SQLite 或 HTTP `/api/heartbeat` 上报设备在线状态，心跳失败只记录不影响 SOS 与本地主动确认 |
| [src/install_check.py](src/install_check.py) | 安装自检三态：`ready` / `degraded`（缺硬件，可跑仿真）/ `not_ready`（必需项缺失） |
| [src/guardian_main.py](src/guardian_main.py) | 硬件入口：SOS 独立线程；雷达串口打不开时不退出并自动重连；到点主动确认可配置（`--answer-window` / `--checkin-grace` / `--pause-checkin`）；确认完成消息入账并推送/重试；`--unclaimed-remind` 无人认领周期提示；记录启动次数并上报心跳；雷达 FAULT 时仍执行定时主动确认与绿键确认；主循环单次异常不退出；通知失败指数退避重试、主/备联系人超时升级 |
| [src/voice.py](src/voice.py) | 本地语音与推送通道：安全播报只走本地 WAV（`unclaimed` / `sos_offline` 未单独录音时回退 `sos.wav`）；支持 `GUARDIAN_BACKUP_*` 独立备用通道与通道摘要（只列类型不泄露密钥） |
| [deploy/README.md](deploy/README.md) | systemd 进程守护：`guardian.service` / `family-center.service`（`Restart=always`，环境变量从 `guardian.env` 读取，不写入仓库）；仅提供文件与步骤，**2026-12-18 已真机执行并通过（重启后自启验证 PASS）** |
| [tools/soak_test.py](tools/soak_test.py) | 无硬件软件长跑：临时 SQLite + 家属端 HTTP + SOS/消息/无人认领提示，检查异常、SQLite `integrity_check`、线程数、内存在检查点（只验证软件稳态，不等于 24 h 老化） |
| [tools/metrics.py](tools/metrics.py) | 只读指标脚本：事件数量/类型/状态、通知尝试与成功率、响应时间、关闭率、无人认领率、主动确认消息送达；空库如实输出「无样本/不计算比率」，不编造 |

```bash
# 家属端网页（本机 127.0.0.1:8080；手机访问需 --host 0.0.0.0 --token，无 token 拒绝启动）
python src/family_center.py
python src/family_center.py --host 0.0.0.0 --port 8080 --token 123456 --backup-token 654321

# 硬件入口（新增参数；--pin-sos 27 必须显式传；--unclaimed-remind 默认 600 秒）
python src/guardian_main.py --port /dev/ttyAMA0 --pin-door 18 --pin-button 17 --pin-sos 27 \
  --checkin-times "9:00,20:00" --answer-window 30 --checkin-grace 1800 --device-name "客厅设备" \
  --primary-timeout 300 --backup-timeout 600 --unclaimed-remind 600 --heartbeat-interval 15

# 软件测试（无需硬件、不联网）
python tests/test_prototype.py          # 16 项：事件层/通知/主动确认/家属端 HTTP
python tests/test_sos_independence.py   # 9 项：SOS 独立性/音频打断/重复按键/退出排空
python tests/test_delivery.py           # 11 项：投递幂等/尝试记录/补传边界
python tests/test_second_batch.py       # 21 项：响应时间/通知日志/心跳/主动确认体验/雷达解耦/家属端安全
python tests/test_third_batch.py        # 19 项：独立备用通道/确认消息入账/无人认领提示/健壮性/指标/软件长跑

# 运维脚本（无需硬件、不联网）
python tools/metrics.py --db data/guardian_events.db   # 指标汇总（加 --json 输出 JSON）
python tools/soak_test.py --duration 30 --interval 0.5 # 软件长跑（临时库，验证后清理）
```

模块级真实状态：事件持久化与关闭规则、通知失败如实记录、主/备联系人升级、**独立备用通知通道（`GUARDIAN_BACKUP_*`；未配置时回退主通道并在消息前缀标注，真实推送未测试）**、主动确认完成消息入账与失败重试补发、无人认领本地周期提示、无人认领不自动关闭、主动确认时间/应答窗口/宽限/暂停可配置、雷达 FAULT 下主动确认与绿键确认、SOS 独立于雷达主循环与语音阻塞、设备心跳与离线判定、响应时间统计、主/备 token 角色、家属端通道/确认推送状态展示、指标脚本与软件长跑（均已通过软件测试）。**真机已跑通红键 SOS 全链路、场景② T02-1~4、场景③正常回应+未回应、4.5 雷达断流、4.4 真实 A/B/C（2026-12-19）**；雷达识别人已复核（10 fps）；备用独立通道真实推送仍未完成；systemd 已真机通过；软件长跑仅 30 s 不等于 24 h 老化；硬件看门狗未实现。

## 接真硬件

![接线示意](hardware/wiring.svg)

```bash
pip install -r requirements.txt
python src/test_radar.py --port /dev/ttyAMA0   # 应先看到 10 帧/秒
python src/test_door.py --pin 18               # 实测开门电平：记下是 1 还是 0
python src/guardian_main.py --port /dev/ttyAMA0 --pin-door 18 --pin-button 17 --pin-sos 27
```

树莓派 5 的 `/boot/firmware/config.txt` **只加一行** `dtparam=uart0=on`。不要加 `uart0_console`；设备名是 `/dev/ttyAMA0`，不是 `ttyS0` 也不是 `serial0`。门磁用 `gpiozero` 读；开门电平若不是 1，启动加 `--door-open-level 0`。红键必须显式传 `--pin-sos 27`。

**摆放**：LD2410C 官方标称 0.75–6 m、9 个距离门出厂全开。**推荐 2–4 m、高 60–90 cm、朝前不朝上**；茶几/床头柜（0.5–1.2 m）是盲区。近距 <1.5 m 不推荐是工程理由（G0 单门分辨率 0.75 m、近场反射抬高静止能量），要用必须先实测。

到货当天的执行顺序和已知坑见 [docs/硬件到货当天_checklist.md](docs/硬件到货当天_checklist.md)；从零动手见 [docs/从零到一实现步骤.md](docs/从零到一实现步骤.md)。

### 硬件与成本

| 口径 | 金额 | 含义 |
|---|---|---|
| 外围器件（必购） | **157 元** | 安全件，不含已有树莓派 5 与可选麦克风 |
| 可选 | 139 元 | USB 麦克风 40 元（仅陪聊扩展）+ 5V/5A 官方电源 99 元（实验室已有可不买） |
| 整机 DIY | 约 720 元 | 含树莓派 5 的这台样机 |
| 量产形态 | 约 150 元 | 换 ESP32-S3 的整机估算，L1 交付后再动 |

清单与型号见 [hardware/采购申请单.md](hardware/采购申请单.md) 和 [hardware/BOM.md](hardware/BOM.md)。0.96" OLED、摄像头、无线门磁、ESP32 本期都不买。

## AI 陪聊（可选扩展，不在第一版 MVP，不在安全路径）

> 第一代安全路径不接麦克风、不依赖 Vosk/DeepSeek/edge TTS；P2 陪聊为可选扩展，已另配 USB 麦克风并在树莓派真机实测（默认 `--chat-mode off`，不纳入安全验收）。

没有安全事件时，按一次绿键进入**连续对话**：VAD 监听，说完停顿约 1.2～1.8 秒断句（单句最长 20 秒，不再固定 5 秒截断）→ Vosk 大模型 `vosk-model-cn-0.22` 离线识别（2.0G，语音模式启动时后台预加载约 8～14s，实测 13.7s） → DeepSeek `deepseek-chat` 生成回复 → edge-tts 播放；回答完自动继续听下一句（不用每句按键），再按绿键结束，静音 15 秒（`--chat-idle-timeout`）自动结束，安全事件/SOS 会抢占结束对话。三条规则：问候/升级状态下的按键一律判消解（不会进陪聊）；安全播报只用本地 WAV，绝不回退联网 TTS；**语音识别和大模型永不参与安全判定**。识别错了最多聊得不好，不会漏救。

```bash
arecord -l                                          # 查麦克风 card 号（本机为 card 3）
export GUARDIAN_MIC_DEV=plughw:3,0                  # 按 arecord -l 实际卡号填；不指定可能录到空文件且不报错
export GUARDIAN_VOSK_MODEL=/path/to/vosk-model-cn-0.22
export DEEPSEEK_API_KEY=...                         # 只放环境变量，不进仓库
```

没装 `vosk` 会自动退回 `--chat-mode text`（键盘输入），不影响守护。现有代码 `--chat-mode` 默认 `off`；音频播放已加锁，SOS 会结束陪聊并打断播报（SOS 抢占陪聊已真机验证，BOOT85；普通播报打断由自动化测试覆盖；9 条语音与 USB 音箱已真机播放）。其余缺口见 [docs/工程风险与整改清单.md](docs/工程风险与整改清单.md)。

> **陪聊扩展逐步配置**（USB 麦克风→arecord→Vosk→DeepSeek→edge-tts→systemd，含命令/验收/边界）：见 [docs/陪聊扩展配置.md](docs/陪聊扩展配置.md)（飞书：https://gcnlyv9ufbc3.feishu.cn/docx/YTAed8or0oFioZxmsWjcEbFdnwb ）。**已在树莓派配置并真机实测通过（P2 可选，不纳入安全验收；证据见 `docs/测试记录.md` 第 45–49 节：BOOT68/74/85/89/91）。**

## 现状

| 部分 | 状态 | 说明 |
|---|---|---|
| 状态机 + 协议解析 | 完成 | 协议自检全过；`mock_run.py` 剧本与回归通过 |
| 第一代事件层 / SOS / 主动确认 / 家属闭环 | 代码完成，软件测试通过 | 82 项自动化测试通过；红键 SOS 真机全链路通过；场景② T02-1~4、场景③正常回应+未回应、4.5 雷达断流均通过；雷达识别人复核（10 fps）；支持 `--demo-radar` 演示模式；4.4 真实 A/B/C（测试记录 43）与演示模式（42）均通过；systemd、采集日均真机通过 |
| 无硬件 / 键盘演示 | 完成 | `mock_run.py`、`demo_keyboard.py`、演示录屏已入库 |
| 硬件 | **已到货，单模块与首跑完成** | 树莓派 5、LD2410C、MC-38、红/绿键、USB 音箱、WxPusher 已真机验证；H1 外观版目标使用 22 mm SOS 键 |
| 真实采集数据 | **采集日完成（单轮，2026-12-18）** | 树莓派 `data/guardian.csv` 保留 7 个完整会话：sit 134.5min、empty/moving/lie/exit/occlusion；T=90 空房/离场/躺平误问候 0、静坐误问候 21.4/24h（`sit_more` 雷达偶发丢静止目标 2 次，P1 未启用）；尚无长期多家庭数据；见测试记录 41 与采集记录表 |
| 指标实测 | **长期指标待填（单轮采集日已实测）** | 2026-12-18 单轮单房间：T=90 空房/离场/躺平误问候 0、静坐 21.4/24h（测试记录 41）；长期/多家庭数据之前不填通用指标，见 [docs/测试记录.md](docs/测试记录.md) |
| 语音素材 | 已完成 | 9 条 MeloTTS 普通话女声（16 kHz 单声道 WAV，6 必需 + 3 可选）；9 条与 USB 音箱已真机播放 |
| AI 陪聊 | **P2 可选扩展，已在树莓派配置并真机实测；不进入第一代交付** | Vosk 大模型 `vosk-model-cn-0.22` + VAD 1.2～1.8s 断句 + 预加载 13.7s + DeepSeek + edge-tts；连续多轮、绿键结束、SOS 抢占已真机通过（测试记录 45–49）；不作为交付功能、不计入安全验收；海报、视频、PPT 不展示为已实现能力；当前网站为恢复的原网站，旧概念表述不作数 |
| 图片 / 实拍 | H2-F 结构提案渲染 + H1 外观文件 | 新版单页（历史提交 `499468e`）使用 H2-F 渲染与内部图；**当前 `main` 的 `index.html` 已按用户要求恢复为原网站（`9266330`）**，原网站有旧状态文字，对外展示以本文件/`docs/多端同步源文本_2026-12-20.md`/85 秒视频/海报/PPT 为准；H1/H2-F 均未打印，不是实物照片 |
| 用户访谈 | **0 人** | 访谈包已备好，见 [docs/访谈执行包.md](docs/访谈执行包.md) |

### 真实情况 vs 演示情况

| 维度 | 真实情况（真机/真实输入） | 演示情况（模拟输入） |
|---|---|---|
| 雷达来源 | 默认读真实 LD2410C（`--radar-log` 可打印 `[雷达] 检测到人/没检测到人`） | `--demo-radar` 读 `data/demo_radar.txt`（`1`=看到人/`0`=看不到人，启动重置 1），终端 `[DEMO]` 明示模拟 |
| 已真机通过 | 红键 SOS 闭环、断网/重启补发 T02-1~4、定时平安确认正常回应+未回应、雷达识别人复核（10 fps）、门磁/按键/9 条语音/家属端页面 | 同一程序可演示三核心场景；定时确认需“看到人”（真实雷达或文件=1） |
| 4.4 静默/绿键/开门离场 | ✅ 真机通过（2026-12-19 A/B/C；`EV-20261219-153123-EBC77B`；测试记录 43） | ✅ 演示模式通过（`EV-...4E1232`；测试记录 42） |
| 4.5 雷达断流 | ✅ 真机通过（`EV-...A01389`；期间红键 SOS `EV-...7F9FE2`；测试记录 38） | 不适用（演示模式无串口） |
| 时间参数 | 正式默认 90 / 30 / 15 秒 | 演示参数 `--silence 30 --answer-window 20 --second-ask 10`（约 27 秒触发） |
| systemd 开机自启 | ✅ 真机通过（安装后 + `sudo reboot` 后 `verify_autostart.sh` 均 PASS，测试记录 39） | 服务默认跑真实模式；演示模式需先 `sudo systemctl stop guardian.service` |
| 采集日 | ✅ 完成单轮实测（树莓派 `data/guardian.csv`，7 会话、sit 134.5min；T=90 空房/离场/躺平 0、静坐 21.4/24h；测试记录 41 / 采集记录表） | 不适用 |
| 证据 | `docs/测试记录.md` 第 32–49 节 | 终端 `[DEMO]` 行；手册 4.0/4.7 与 `docs/答辩稿_现场演示.md` |

> 后续可选/第二阶段备选（家属外地远程访问、处理结果说明必填、批量指标测试、短信电话、备用通道、长期采集等）见 [docs/后续可选与第二阶段备选.md](docs/后续可选与第二阶段备选.md)（飞书：https://gcnlyv9ufbc3.feishu.cn/docx/TUUsdWlxnojVDZxkLVEcE99tnrf ）。

## 期末样机与工厂打样（2026-12）

- **H1 外观手板**：Ø180 × 58 mm，三件式外壳 + 金色腰线，60 mm 确认键 + 22 mm SOS 键，前侧雷达窗，后侧 USB-C，底部 5×5 扬声器格栅；6 个 3D 打印件；**尚未打印**。
- **H2-F 功能整合结构提案**：以 H1 外观为基线，新增 Pi 5 安装柱、按键固定圈、走线筋、扬声器 / 散热孔与壁挂支架；7 个分离零件 STEP/STL、内部布局、2D 尺寸；**未打印、未功能验证；P1 雷达位预留但不启用**。文件在 [`prototype/h2f/`](prototype/h2f/)。
- **当前功能真机**：两个 Ø60 按键 + ABS 150×100×70 外壳；与 H1 / H2-F 的 60 mm 确认 + 22 mm SOS 目标不同，**不要混版**。
- **展示海报**：800 × 2000 mm，CMYK PDF + PNG 预览，在 [`prototype/poster/`](prototype/poster/)；规格与内容说明见 [`prototype/poster/README.md`](prototype/poster/README.md)；旧 80×160 cm 版已过时。
- **85 秒演示视频**：`assets/video/guardianstar-demo-85s.mp4`，无音轨；脚本与画面依据见 [`docs/视频脚本与说明_2026-12-20.md`](docs/视频脚本与说明_2026-12-20.md)。
- **不要混版**：当前功能真机仍是两个 Ø60 按键；H1 外观版才是 60 mm 确认 + 22 mm SOS。功能版需先把红键换到 22 mm，再重测高度/手感，内部支架、线束、散热与音箱腔体也另做。
- 全部文件在 [`prototype/`](prototype/)，说明见 [`prototype/README.md`](prototype/README.md)。网页入口：站点“内部结构”与“已验证”栏目。

## 边界

- **不做跌倒识别**。倒地的人仍在呼吸，雷达照样看得见；由每日点名兜底。
- **一台只覆盖一个房间**，门磁只贴一扇门；卫生间与跨房间是盲区。
- **断电即失效**：树莓派整体断电/死机无法由本机自行上报；已实现设备心跳与家属端离线判定（软件测试通过，真机断电/看门狗未验证），离线只能在心跳超时后被家属端发现。断网时本地记录并在恢复后按事件幂等重试补发，但无已读回执。安全播报用本地预录 WAV，不依赖云端。`deploy/*.service` 的 `Restart=always` 只处理进程退出，不解决卡死/断电/SD 损毁（服务已在树莓派安装并通过开机自启验证，`verify_autostart.sh` PASS 8/8；硬件看门狗未实现）；`tools/soak_test.py` 30 s 软件长跑不等于 24 h 连续运行验证。
- 推荐摆放 2–4 m（官方标称下限 0.75 m；<1.5 m 需先实测）。
- 不宣称符合 MZ/T 238—2025（推荐性标准），仅参照其功能框架。

完整含理由的 10 条见 [docs/项目说明书.md](docs/项目说明书.md) 第五节。

## 文档导航

| 你想干什么 | 看哪份 |
|---|---|
| 先分清哪些是真的、哪些还没做 | [docs/设计与现实_分界说明.md](docs/设计与现实_分界说明.md) |
| **01 产品定义与价值验证：为什么做、为谁、价值怎么验证、Go/Pivot/Stop** | **[docs/产品定义与价值验证说明.md](docs/产品定义与价值验证说明.md)** |
| **02 最小原型说明书 v0.4：第一代做什么、硬件接线、状态机、验收、30 天计划** | **[docs/最小原型说明书_v0.4.md](docs/最小原型说明书_v0.4.md)** |
| **03 真实场景验证报告：只记真实访谈/数据/测试/失败（当前空报告）** | **[docs/真实场景验证报告.md](docs/真实场景验证报告.md)** |
| 从零把它做出来（4 阶段，每步带验收） | [docs/从零到一实现步骤.md](docs/从零到一实现步骤.md) |
| 硬件到货当天按什么顺序验 | [docs/硬件到货当天_checklist.md](docs/硬件到货当天_checklist.md) |
| 产品是什么、怎么摆、哪些情况不会响 | [docs/项目说明书.md](docs/项目说明书.md) |
| 指标怎么定、边界划在哪 | [docs/边界与指标.md](docs/边界与指标.md) |
| 为什么这么定、哪些决定被推翻 | [docs/决策记录.md](docs/决策记录.md)（主入口在[飞书「02 决策」](https://gcnlyv9ufbc3.feishu.cn/wiki/U1ckwOiUUiy15lkUpu9c0A7ynRf)） |
| 每个功能拿什么证明、哪些还没跑 | [docs/测试记录.md](docs/测试记录.md) |
| 答辩怎么讲、被追问怎么答 | [docs/答辩问答.md](docs/答辩问答.md) / [docs/答辩稿_现场演示.md](docs/答辩稿_现场演示.md) |
| 要买什么、怎么跟老师报 | [hardware/采购申请单.md](hardware/采购申请单.md) / [hardware/BOM.md](hardware/BOM.md) |
| 期末样机 / 工厂打样文件 | [`prototype/README.md`](prototype/README.md) |
| 85 秒演示视频的脚本、时间轴与边界 | [docs/视频脚本与说明_2026-12-20.md](docs/视频脚本与说明_2026-12-20.md) |
| 多端展示共用的事实源文本 | [docs/多端同步源文本_2026-12-20.md](docs/多端同步源文本_2026-12-20.md) |
| 网站本次改版与同步状态 | [docs/网站同步说明_2026-12-20.md](docs/网站同步说明_2026-12-20.md) |
| H2-F 工厂交底 / 打样预算 | [prototype/factory/README.md](prototype/factory/README.md) |
| 采集当天打印，边测边填 | [docs/采集记录表.md](docs/采集记录表.md) |
| 让家属在微信里收到通知 | [docs/微信推送配置.md](docs/微信推送配置.md) |
| 老师批注 / 外部评审怎么回应 | [docs/评审意见核对_定位与全屋覆盖.md](docs/评审意见核对_定位与全屋覆盖.md) / [docs/工程风险与整改清单.md](docs/工程风险与整改清单.md) |
| 协议对不对、市场和商业分析 | [docs/与官方文档核对_协议与参数.md](docs/与官方文档核对_协议与参数.md) / [docs/调研报告_第一轮.md](docs/调研报告_第一轮.md) / [docs/竞品清单.md](docs/竞品清单.md) / [docs/商业模式画布.md](docs/商业模式画布.md) |
| 给老师看的飞书多维表格 | [feishu/README_多维表格说明.md](feishu/README_多维表格说明.md)（11-04 只读快照，已停自动同步） |

其余文档都在 `docs/` 下，按文件名找。

## 目录

```
├── src/              # 协议解析、状态机、演示、采集、推送与陪聊
├── tools/            # 录音体检、临时 TTS、市场爬虫、绘图、指标脚本 metrics.py、软件长跑 soak_test.py
├── deploy/           # systemd 进程守护文件与部署说明（2026-12-18 真机通过）
├── audio/            # 9 条 MeloTTS 普通话女声（16 kHz WAV；旧 m4a 存档）
├── hardware/         # BOM、采购申请单、接线图
├── docs/             # 说明书、指标、决策、测试、答辩、审计与配图
├── data/             # schema 与合成样例（真实采集不入库）
├── demo/             # mock_run.mp4 演示录屏
├── feishu/           # 飞书多维表格只读快照
├── assets/           # 主页图片与 3D 素材（概念图带 AI 水印）
├── prototype/        # 期末样机：H1 STL/3MF、2D 尺寸图、BOM、海报、工厂资料与预算
├── index.html        # 项目主页（GitHub Pages 入口）
└── requirements.txt
```

## 许可

MIT。雷达协议参考海凌科公开文档，代码为独立实现。

参考：MZ/T 238—2025《监测和定位辅助器具 毫米波雷达监测报警器》（推荐性）；海凌科 HLK-LD2410C 串口通信协议（V1.09）。
