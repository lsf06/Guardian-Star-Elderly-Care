# 语音素材

> **当前状态（2026-12-16 更新）**：本目录 7 句 `*.wav` 已替换为**本地离线 SAPI 中文女声（Microsoft Huihui Desktop）合成的清晰人声**（16 kHz 单声道 16-bit，2.9～6.9 s，体检全 OK）；`*.m4a` 为旧真人录音源文件，仅留档。
> 原因：旧真人录音 `ask.wav`/`sos.wav` 含约 50.8 ms 周期性脉冲噪声，清噪后底噪仍明显、音量不统一，用户要求清晰自然的人声（见 `docs/排障日志.md` 与 `docs/决策记录.md` 12-16 条目）。
> 以后若重录真人语音，按下面步骤录制并用 `tools/audio_kit.py` 转换覆盖即可；**不要跑旧的 `tools/make_audio.py`**（会覆盖同名文件）。

这个目录里必须放**六个** WAV，否则设备关键时候**一句都不会出声**。
第七句 `checkin.wav`（每日点名）可选，没录会自动退回 `ask.wav`。

`src/voice.py` 的安全路径是 `strict=True`：本地文件缺失时它不会偷偷联网合成，
只会打印一行 `[!!] 安全语音缺失`。这是故意的——用云 TTS 播报安全提示，
等于把「老人有没有被问到」交给网络，而断网正是你写在边界里的失效条件。

## 要录的六句（+1 句可选）

| 文件名 | 内容 | 什么时候播 | 必需 |
|---|---|---|---|
| `ask.wav` | 奶奶，有一阵子没看到您了，您还好吗？ | 静默超阈值，第一次问候 | 是 |
| `ask_again.wav` | 我有点担心，您按一下手边的键好吗？ | 二次问候 | 是 |
| `resolved.wav` | 好的，您没事就好。 | 老人按键消解 | 是 |
| `fault.wav` | 设备好像有点问题，我让人来看看。 | 心跳超时 / 雷达断了 | 是 |
| `sos.wav` | 紧急求助！请帮忙拨打 120 或联系家属！ | 按下红键（`--pin-sos`） | **是** |
| `away.wav` | 出门了呀，那我不打扰了。 | 门磁判定离家 | 建议 |
| `checkin.wav` | 奶奶，我来看看您。您拍一下手边的键，我就放心了。 | 每天 9:00 / 20:00 点名 | 可选* |

> `sos.wav` 最容易漏，因为它不在「问候」这条线上。但**答辩现场最可能被按的就是红键**——
> 一按下去只有一行 `[!!] 安全语音缺失`，全场都听见了。别让它成为你唯一没录的那句。

> \* `checkin.wav` 没录不会哑：`voice.py` 会自动退回 `ask.wav` 顶上。
> 但早上九点对老人说「有一阵子没看到您了」很奇怪——**能录就录**，它是这台设备唯一一次主动开口。

## 怎么录

1. 手机自带录音机，安静房间，离嘴 20 cm，**语速比平时慢三分之一**。
   `sos.wav` 例外：要快、要大、要喊出来，那是紧急时刻。
2. 用 `tools/audio_kit.py` 转成 16 kHz 单声道 16 bit PCM：

```bash
python tools/audio_kit.py 我的录音.m4a ask
python tools/audio_kit.py 我的录音.m4a sos
```

不依赖系统装了什么：有 `ffmpeg` 就用 ffmpeg；没有就自动用 `pip install av` 里的解码器。
两个都没有时，它会告诉你装哪个，不会假装转成功。

> 手机录音一般是 `.m4a`，**直接改后缀名成 `.wav` 不是转换**，`aplay` 会报错。
> 体检脚本会明确把它认出来（「不是 WAV（改后缀不算转换）」）。

## 验证（这一步别用 voice.speak）

```bash
python tools/audio_kit.py
```

它只读 WAV 头，不需要声卡，**在 Windows / Mac 上也能跑**。会逐项检查：是否存在、
是不是真 WAV、采样率、声道、位深、时长、音量、是否削波，并给出要改的那一句。

> ⚠️ 不要用 `voice.speak('x','ask',strict=True)` 在电脑上验证。
> 它靠 `aplay` / `ffplay` 出声，Windows 上没有这两个命令，
> **录音完全正确也会返回 `missing`**。你会以为是自己录错了，白折腾一晚。
> 那个命令只在树莓派上（`sudo apt install alsa-utils` 之后）才有意义。

## 拷到树莓派之后

```bash
sudo apt install alsa-utils      # 提供 aplay
python tools/audio_kit.py        # 再体检一次，确认传输没坏
python -c "import sys;sys.path.insert(0,'src');import voice;print(voice.speak('x','ask',strict=True))"
```

打印 `local` = 真的播出来了。打印 `missing` = 文件没拷进去，或名字大小写不对。

## 当前音色说明（为什么用本地 SAPI 合成）

当前 7 句 WAV 在开发机 Windows 上用系统自带 SAPI 中文女声（Microsoft Huihui Desktop）离线合成，16 kHz 单声道；不依赖网络，音色统一、吐字清晰。树莓派上的 espeak 机械音不用，在线 TTS 断网会哑也不用于安全播报。

如果以后有条件在安静房间重录真人语音（更有"这台机器在跟我说话"的温度），按上面的步骤录好并由 `tools/audio_kit.py` 转换覆盖 `audio/*.wav` 即可，代码无需改动。

> `tools/make_audio.py` 是早期替代脚本，**不要再跑**（会覆盖当前 WAV）。
> 改完音色素材后先 `python3 tools/audio_kit.py` 体检并逐句试听，再提交。
