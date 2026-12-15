#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装自检：三态输出 ready / degraded / not_ready。

  ready     所有必需项与硬件项都正常
  degraded  软件必需项正常，但硬件/可选组件缺失（未到货、仿真环境）——仍可跑仿真与 SOS 软件测试
  not_ready 代码跑起来的必需项缺失（Python 版本过低、7 句语音不全、关键文件缺失）

与 preflight.py 的分工：preflight 适合人工看问题项；install_check 给安装流程/脚本判定
「能不能进入下一步」，因此用三态和退出码表达。

用法：
  python src/install_check.py
  python src/install_check.py --json
"""
import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIO = ["ask", "ask_again", "away", "checkin", "fault", "resolved", "sos"]
KEY_FILES = ["index.html", "requirements.txt", "src/guardian.py", "src/guardian_main.py",
             "src/event_manager.py", "src/sos_service.py"]
OK, WARN, FAIL = "PASS", "WARN", "FAIL"


def classify(checks):
    if any(c["level"] == FAIL for c in checks):
        return "not_ready"
    if any(c["level"] == WARN for c in checks):
        return "degraded"
    return "ready"


def _check_python():
    major, minor = sys.version_info[:2]
    if (major, minor) >= (3, 9):
        return {"level": OK, "name": "Python", "detail": "%d.%d" % (major, minor)}
    return {"level": FAIL, "name": "Python",
            "detail": "%d.%d 过低，需要 3.9 以上" % (major, minor)}


def _check_files(root):
    missing = [f for f in KEY_FILES if not (Path(root) / f).is_file()]
    if missing:
        return {"level": FAIL, "name": "关键文件", "detail": "缺：" + ", ".join(missing)}
    return {"level": OK, "name": "关键文件", "detail": ""}


def _check_audio(root):
    base = Path(root) / "audio"
    missing = [n for n in AUDIO if not (base / (n + ".wav")).is_file()]
    if missing:
        return {"level": FAIL, "name": "语音素材 7 句",
                "detail": "缺：" + ", ".join(n + ".wav" for n in missing)}
    bad = []
    for n in AUDIO:
        try:
            with wave.open(str(base / (n + ".wav")), "rb") as wf:
                if wf.getframerate() != 16000 or wf.getnchannels() != 1:
                    bad.append("%s.wav(%dHz/%dch)" % (n, wf.getframerate(), wf.getnchannels()))
        except Exception as e:  # noqa: BLE001
            bad.append("%s.wav 读取失败：%s" % (n, e))
    if bad:
        return {"level": WARN, "name": "语音格式",
                "detail": "应为 16 kHz 单声道：" + ", ".join(bad)}
    return {"level": OK, "name": "语音格式 16 kHz 单声道", "detail": ""}


def _check_storage(root):
    data = Path(root) / "data"
    try:
        data.mkdir(parents=True, exist_ok=True)
        fd, p = tempfile.mkstemp(prefix=".write_test_", dir=str(data))
        os.close(fd)
        os.remove(p)
    except Exception as e:  # noqa: BLE001
        return {"level": FAIL, "name": "数据目录可写", "detail": str(e)}
    return {"level": OK, "name": "数据目录可写", "detail": str(data)}


def _check_serial():
    if importlib.util.find_spec("pyserial") is None:
        return {"level": WARN, "name": "依赖 pyserial",
                "detail": "未安装；接硬件前执行 pip install pyserial"}
    return {"level": OK, "name": "依赖 pyserial", "detail": ""}


def _check_serial_port():
    if os.name == "nt":
        return {"level": WARN, "name": "雷达串口",
                "detail": "Windows 无 /dev/ttyAMA0（仿真环境，正常）"}
    port = Path("/dev/ttyAMA0")
    if not port.exists():
        return {"level": WARN, "name": "雷达串口 /dev/ttyAMA0",
                "detail": "不存在；Pi 5 需 dtparam=uart0=on 后重启"}
    if not os.access(port, os.R_OK | os.W_OK):
        return {"level": WARN, "name": "雷达串口权限",
                "detail": "存在但不可读写；加入 dialout 组后重新登录"}
    return {"level": OK, "name": "雷达串口 /dev/ttyAMA0", "detail": ""}


def _check_audio_device():
    if os.name == "nt" or not shutil.which("aplay"):
        return {"level": WARN, "name": "音频输出",
                "detail": "无 aplay（仿真环境，正常）"}
    try:
        r = subprocess.run(["aplay", "-l"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0 and r.stdout.strip():
            return {"level": OK, "name": "音频输出", "detail": ""}
    except Exception:  # noqa: BLE001
        pass
    return {"level": WARN, "name": "音频输出", "detail": "未检测到声卡，需 USB 音箱"}


def run_checks(root=None):
    root = root or ROOT
    checks = [
        _check_python(),
        _check_files(root),
        _check_audio(root),
        _check_storage(root),
        _check_serial(),
        _check_serial_port(),
        _check_audio_device(),
    ]
    return {"state": classify(checks), "checks": checks}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--root", default=None, help="仓库根目录（默认脚本上一级）")
    args = ap.parse_args()
    result = run_checks(args.root)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        icon = {OK: "  PASS  ", WARN: "  WARN  ", FAIL: "  FAIL  "}
        for c in result["checks"]:
            line = icon[c["level"]] + c["name"]
            if c.get("detail"):
                line += "  -> " + c["detail"]
            print(line)
        print("\n安装自检: %s" % result["state"])
    return 1 if result["state"] == "not_ready" else 0


if __name__ == "__main__":
    sys.exit(main())
