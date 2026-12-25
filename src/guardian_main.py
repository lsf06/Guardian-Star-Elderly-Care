#!/usr/bin/env python3
"""硬件入口：串口 + GPIO + 语音 + 推送。

  python src/guardian_main.py --port /dev/ttyAMA0 --pin-door 18 --pin-button 17
  python src/guardian_main.py --port /dev/ttyAMA0 --chat-mode voice

安全路径（问候 / 消解 / 升级）只依赖本地：串口 + GPIO + 本地 WAV。
网络只影响「陪聊」，不影响守护。
"""
import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ld2410 import Decoder, STATE_NAMES   # noqa: E402
from guardian import Config, Guardian      # noqa: E402
from event_manager import EventManager     # noqa: E402
from notifier import EventNotifier, NotificationWorker  # noqa: E402
from sos_service import SosService         # noqa: E402
from health import HeartbeatClient         # noqa: E402
from reminders import UnclaimedReminder, reminder_text  # noqa: E402
import voice                               # noqa: E402

# 陪聊必须是旁路。它一旦阻塞主循环，雷达就不再被读取、状态机就不再推进，
# 而老人按下按键的那一刻，恰恰可能正是他需要被守护的时刻。
_chat_busy = {"flag": False}
_chat_lock = threading.Lock()
_chat_stop = threading.Event()


def open_serial(port, baud, quiet=False):
    """尝试打开雷达串口。失败返回 None，不退出进程（红键 SOS 不依赖雷达）。"""
    try:
        import serial
    except ImportError:
        if not quiet:
            print("缺少 pyserial：pip3 install pyserial --break-system-packages")
        return None
    try:
        return serial.Serial(port, baud, timeout=0.2)
    except Exception as e:  # noqa: BLE001
        if not quiet:
            # 这里给出可执行的排查顺序，而不是把底层异常直接甩给用户。
            # 真机上「打不开串口」有 90% 是下面四条之一。
            print("打不开串口 %s（波特率 %d）：%s" % (port, baud, e))
            print("按顺序排查：")
            print("  1) ls -l /dev/ttyAMA0   —— 不存在说明没开串口")
            print("     Pi 5 需在 /boot/firmware/config.txt 加 dtparam=uart0=on 后重启")
            print("  2) 权限够不够：sudo usermod -aG dialout $USER  然后**重新登录**")
            print("  3) 是不是被控制台占了：ls -l /dev/ttyAMA0 应显示 root dialout，")
            print("     若显示 root tty，删掉 /boot/firmware/cmdline.txt 里的 console=serial0")
            print("  4) 别用 /dev/serial0 —— Pi 5 上它指向 ttyAMA10（debug 排针），不是 GPIO14/15")
            print("  [继续运行] 红键 SOS 仍可用；主循环将每 5 秒重试串口。")
        return None


def retry_delay(attempts, base, max_delay=60.0):
    """通知重试退避：base, 2*base, 4*base … 封顶 max_delay（默认 60 秒，恢复联网后尽快补发）。"""
    n = max(0, int(attempts or 0) - 1)
    return min(max(0.0, float(base)) * (2 ** n), float(max_delay))


def effective_retry_delay(attempts, base, max_delay=60.0, scan=1.0):
    """实际安排重试的等待秒数：退避上限预留一次扫描粒度。

    主循环不是连续查库，而是每 scan 秒检查一次；若退避正好顶到 max_delay，
    最坏要到 max_delay + scan 才发出。这里把上限压到 max_delay - scan，
    保证从恢复联网（或上一次失败）起，≤ max_delay 秒内一定发起下一次尝试。
    """
    d = retry_delay(attempts, base, max_delay)
    return min(d, max(0.0, float(max_delay) - max(0.0, float(scan))))


def read_demo_radar(path):
    """演示模式：读取模拟雷达控制文件。1=看到人，0=看不到人，读不到返回 None。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = f.read().strip()
        return 1 if raw.startswith("1") else 0
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", default="/dev/ttyAMA0")
    ap.add_argument("--baud", type=int, default=256000)
    ap.add_argument("--pin-door", type=int, default=18)
    ap.add_argument("--pin-button", type=int, default=17)
    ap.add_argument("--pin-sos", type=int, default=None,
                    help="红色求助键。给了才启用；不接就不假装有")
    ap.add_argument("--door-open-level", type=int, default=1, choices=[0, 1],
                    help="开门时 DO 的电平。用 test_door.py 实测后再设，不要凭猜")
    ap.add_argument("--silence", type=float, default=90.0)
    ap.add_argument("--answer-window", type=float, default=30.0,
                    help="问候/主动确认后等多久算无应答（秒）")
    ap.add_argument("--second-ask", type=float, default=15.0,
                    help="第一句后多久补问一句（秒），必须小于 answer-window")
    ap.add_argument("--checkin-times", default="9:00,20:00",
                    help="主动确认计划（按家庭可配置，逗号分隔 24 小时制；9:00,20:00 仅默认）")
    ap.add_argument("--checkin-grace", type=float, default=1800.0,
                    help="到点后若正忙/离家/故障，最多保留多久仍补问（秒）")
    ap.add_argument("--pause-checkin", action="store_true",
                    help="暂停定时主动确认（不中断已在进行的一次）")
    ap.add_argument("--heartbeat-interval", type=float, default=15.0,
                    help="设备心跳间隔（秒）")
    ap.add_argument("--heartbeat-url", default="",
                    help="远程家属端地址（如 http://192.168.1.10:8080）；留空则写本地共享事件库")
    ap.add_argument("--heartbeat-token", default="",
                    help="HTTP 心跳令牌（默认读取 GUARDIAN_FAMILY_TOKEN）")
    ap.add_argument("--install-check", action="store_true",
                    help="启动前跑安装自检（ready/degraded/not_ready），not_ready 时退出")
    ap.add_argument("--device-name", default="客厅设备")
    ap.add_argument("--events-db", default=None,
                    help="统一事件库路径（默认 data/guardian_events.db 或 GUARDIAN_EVENTS_DB）")
    ap.add_argument("--primary-timeout", type=float, default=300.0,
                    help="主联系人超过多少秒未认领 -> 通知备用联系人")
    ap.add_argument("--backup-timeout", type=float, default=600.0,
                    help="备用联系人超过多少秒仍未认领 -> 标记无人认领（不自动关闭）")
    ap.add_argument("--notify-retry", type=float, default=20.0,
                    help="通知失败重试退避基数（秒，默认 20 → 40 → 封顶；断网恢复后补发）")
    ap.add_argument("--notify-retry-max", type=float, default=60.0,
                    help="通知失败重试退避上限（秒，默认 60：恢复联网后 ≤60 秒内自动补发）")
    ap.add_argument("--notify-scan", type=float, default=1.0,
                    help="每多少秒检查一次待补发通知（默认 1 秒；上限已预留该扫描粒度）")
    ap.add_argument("--unclaimed-remind", type=float, default=600.0,
                    help="无人认领事件每隔多少秒在本地再次语音提示（默认 600 秒）")
    ap.add_argument("--chat-mode", choices=["off", "text", "voice"], default="off",
                    help="第一代最小原型默认关闭陪聊（P2 可选）")
    ap.add_argument("--chat-idle-timeout", type=float, default=15.0,
                    help="连续语音陪聊时，连续多少秒没识别到有效说话就自动结束（默认 15 秒）")
    ap.add_argument("--chat-silence", type=float, default=1.8,
                    help="连续语音陪聊：说完后静音多少秒算一句结束（默认 1.8 秒）")
    ap.add_argument("--chat-max-talk", type=float, default=20.0,
                    help="连续语音陪聊：单句最长录音秒数（默认 20 秒）")
    ap.add_argument("--chat-vad-rms", type=float, default=100.0,
                    help="连续语音陪聊：判定有人在说话的音量阈值 RMS（默认 100，可按麦克风调）")
    ap.add_argument("--no-gpio", action="store_true", help="无 GPIO 时只跑雷达")
    ap.add_argument("--demo-radar", action="store_true",
                    help="演示模式：不读真实雷达串口，用 data/demo_radar.txt 控制（1=看到人，0=看不到人）；仅用于展示流程，非真实雷达")
    ap.add_argument("--demo-radar-file", default=None,
                    help="演示模式控制文件路径（默认 仓库/data/demo_radar.txt）")
    ap.add_argument("--radar-log", action="store_true",
                    help="打印真实雷达‘看到人/看不到人’变化日志（便于现场展示）")
    args = ap.parse_args()

    if args.install_check:
        try:
            from install_check import run_checks
            res = run_checks()
            print("[INSTALL_CHECK] 状态=%s" % res["state"])
            for c in res["checks"]:
                if c["level"] != "PASS":
                    print("  %s %s -> %s" % (c["level"], c["name"], c.get("detail", "")))
            if res["state"] == "not_ready":
                print("[INSTALL_CHECK] 必需项缺失，停止启动。")
                return 1
        except Exception as e:  # noqa: BLE001
            print("[INSTALL_CHECK] 自检执行失败：%s（继续启动）" % e)

    # 第17周迁移：启动时显示"上次成功送达时间 / 待发送条数"（补上说明书 5.9 的缺口）
    try:
        from delivery import status_text
        print("[DELIVERY] %s" % status_text())
    except Exception as e:                                   # noqa: BLE001
        print("[DELIVERY] 状态读取失败：%s" % e)

    cfg = Config(silence=args.silence, checkin_times=args.checkin_times,
                 answer_window=args.answer_window,
                 second_ask_after=args.second_ask,
                 checkin_grace=args.checkin_grace,
                 checkin_paused=args.pause_checkin)
    g = Guardian(cfg, t0=time.time())
    dec = Decoder()
    last_state = 0

    em = EventManager(args.events_db)
    boot = em.record_boot(time.time(), device_id=args.device_name)
    print("[BOOT] 设备启动第 %d 次（%s），已写入重启记录" % (
        boot["boot_count"], boot["boot_at"]))
    worker = NotificationWorker(EventNotifier(em))
    reminder = UnclaimedReminder(em, interval=args.unclaimed_remind)

    ser_ref = {"ser": None}
    ser_lock = threading.Lock()

    def announce_sos(text, kind, interrupt=True):
        if _chat_busy["flag"]:
            _chat_stop.set()
            voice.stop_speaking()
            print("[聊天] SOS 优先，结束对话")
        _announce(g, ser_ref.get("ser"), text, kind,
                  interrupt=interrupt, ser_lock=ser_lock)

    # 先建立 SOS 独立线程，再初始化 GPIO 和雷达串口：
    # 即使雷达串口打不开，红键回调也能立即入队并由独立线程落盘/通知/播报。
    sos_service = SosService(em, worker, announce_sos,
                             device_id=args.device_name)

    door = button = sos_btn = None
    pressed = {"flag": False}
    if not args.no_gpio:
        try:
            from gpiozero import Button   # Pi5 必须用 gpiozero；RPi.GPIO 在 Pi5 上会直接崩
        except Exception as e:  # noqa: BLE001
            print("[提示] 没有 gpiozero（%s），红键/绿键/门磁不可用" % e)
        else:
            try:
                door = Button(args.pin_door, pull_up=True, bounce_time=0.2)
            except Exception as e:  # noqa: BLE001
                print("[提示] 门磁初始化失败（%s），继续运行" % e)
            try:
                button = Button(args.pin_button, pull_up=True, bounce_time=0.05)
                button.when_pressed = lambda: pressed.__setitem__("flag", True)
            except Exception as e:  # noqa: BLE001
                print("[提示] 绿键初始化失败（%s），主动确认按键不可用" % e)
            if args.pin_sos is not None:
                try:
                    sos_btn = Button(args.pin_sos, pull_up=True, bounce_time=0.05)
                    # 回调只入队立刻返回；事件落盘/通知/播报在 sos-worker 线程完成
                    sos_btn.when_pressed = sos_service.trigger
                except Exception as e:  # noqa: BLE001
                    print("[提示] 红键 SOS 初始化失败（%s）" % e)
    else:
        print("[提示] --no-gpio：红键/绿键/门磁均未启用")

    demo_radar_enabled = bool(args.demo_radar)
    demo_radar_file = args.demo_radar_file or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "demo_radar.txt")
    if demo_radar_enabled:
        os.makedirs(os.path.dirname(demo_radar_file), exist_ok=True)
        with open(demo_radar_file, "w", encoding="utf-8") as f:
            f.write("1\n")
        print("[DEMO] 雷达演示模式（模拟输入，非真实雷达）：%s" % demo_radar_file)
        print("[DEMO] 已重置为 1=看到人；另开窗口 echo 0 > %s 模拟看不到人，echo 1 恢复"
              % demo_radar_file)
        ser_ref["ser"] = None
    else:
        ser_ref["ser"] = open_serial(args.port, args.baud)
        if ser_ref["ser"] is None:
            print("[WARN] 雷达串口不可用：红键 SOS 仍可工作；主循环每 5 秒重试串口")

    opened = em.open_events()
    if opened:
        print("[EVENT] 恢复未关闭事件 %d 条：%s" % (
            len(opened), ", ".join(e["event_id"] for e in opened)))
        for ev in opened:
            if ev["notification_status"] in ("pending", "failed", "retrying"):
                worker.submit_event(ev["event_id"],
                                    to_backup=(ev["escalated_to"] == "backup"))
    for msg in em.pending_messages():
        worker.submit_message(msg["id"])

    offline_announced = set()
    last_sweep = last_retry = 0.0
    last_serial_try = time.time()
    serial_warned_at = 0.0
    print("启动。silence=%.0fs，主动确认计划 %s，门磁 Pin%d，按键 Pin%d，事件库 %s" % (
        cfg.silence, ["%g" % h for h in cfg.checkin_times],
        args.pin_door, args.pin_button, em.db_path))
    if args.chat_mode == "voice":
        threading.Thread(target=preload_vosk_model, daemon=True,
                         name="vosk-preload").start()

    hb = HeartbeatClient(
        manager=(None if args.heartbeat_url else em),
        device_id=args.device_name,
        interval=args.heartbeat_interval,
        url=(args.heartbeat_url or None),
        token=(args.heartbeat_token or os.environ.get("GUARDIAN_FAMILY_TOKEN", "")),
        boot_count=boot["boot_count"], boot_at=boot["boot_ts"])
    hb.beat_once(radar_ok=(ser_ref.get("ser") is not None or demo_radar_enabled), note="startup")
    hb.start(radar_ok_provider=lambda: (
        (ser_ref.get("ser") is not None or demo_radar_enabled) and g.mode != "FAULT",
        "mode=%s" % g.mode))

    prev_presence = {"v": None}

    def tick():
        nonlocal dec, last_state, last_sweep, last_retry
        nonlocal last_serial_try, serial_warned_at
        now = time.time()
        frames = []
        demo_frame = False
        ser = ser_ref.get("ser")
        if demo_radar_enabled:
            st = read_demo_radar(demo_radar_file)
            if st is not None and st != last_state:
                last_state = st
                print("[DEMO] 模拟雷达：%s" % ("看到人（1）" if st else "看不到人（0）"))
            demo_frame = True
        elif ser is None:
            if now - last_serial_try >= 5.0:
                last_serial_try = now
                new_ser = open_serial(args.port, args.baud, quiet=True)
                if new_ser is not None:
                    ser_ref["ser"] = new_ser
                    ser = new_ser
                    dec = Decoder()
                    last_state = 0
                    print("[SERIAL] 雷达串口已重新连接")
                elif now - serial_warned_at >= 60.0:
                    serial_warned_at = now
                    print("[SERIAL] 雷达串口仍不可用（红键 SOS 不受影响）")
        if ser is not None:
            try:
                with ser_lock:
                    chunk = ser.read(256)
                frames = dec.feed(chunk) if chunk else []
            except Exception as e:  # noqa: BLE001
                print("[SERIAL] 读取异常：%s，5 秒后重连" % e)
                try:
                    ser.close()
                except Exception:
                    pass
                ser_ref["ser"] = None
                dec = Decoder()
                last_state = 0
                frames = []

        door_open = False
        if door is not None:
            try:
                level = 1 if door.is_active else 0
                door_open = (level == args.door_open_level)
            except Exception as e:  # noqa: BLE001
                print("[GPIO] 门磁读取异常：%s" % e)

        for f in frames:
            last_state = f["state"]
        if args.radar_log and frames:
            f = frames[-1]
            presence = f["state"] != 0
            if presence != prev_presence["v"]:
                prev_presence["v"] = presence
                if presence:
                    print("[雷达] 检测到人 state=%s 运动距离=%dcm 静止距离=%dcm"
                          % (STATE_NAMES.get(f["state"], "?"),
                             f.get("move_dist", 0), f.get("still_dist", 0)))
                else:
                    print("[雷达] 没检测到人 state=none")

        hit = pressed["flag"]
        pressed["flag"] = False
        safety_waiting = (g.episode in ("asking", "escalated") or g.checkin_due)
        if hit and _chat_busy["flag"] and not safety_waiting:
            _chat_stop.set()
            voice.stop_speaking()
            print("[聊天] 绿键结束对话")
            hit = False

        lt = time.localtime(now)
        now_tod = lt.tm_hour * 3600 + lt.tm_min * 60 + lt.tm_sec
        was_armed = g.armed
        events = g.update(now, seen=(last_state != 0), door_open=door_open,
                          pressed=hit, frame_ok=(bool(frames) or demo_frame),
                          now_tod=now_tod)
        if g.armed and not was_armed and last_state != 0:
            print("[雷达] 看到人，守护已就绪")

        # 安全事件优先：若正在陪聊，立即结束对话并打断陪聊播报
        if _chat_busy["flag"] and any(
                k in ("ask", "ask_again", "checkin", "escalate", "fault")
                for k, _ in events):
            _chat_stop.set()
            voice.stop_speaking()
            print("[聊天] 安全事件优先，结束对话")

        # 红键 SOS 已由 sos-worker 独立线程处理（见 SosService），不在这里等待/创建
        for kind, text in events:
            if kind == "ask":
                print("[ASK] 长时间没看到人，询问：%s" % cfg.ask_text)
                _announce(g, ser_ref.get("ser"), cfg.ask_text, "ask",
                          ser_lock=ser_lock)
            elif kind == "checkin":
                # 主动确认：到点请老人按绿键回应；绿键只证明按得动、听到了。
                print("[CHECKIN] 到点主动确认：%s" % cfg.checkin_text)
                _announce(g, ser_ref.get("ser"), cfg.checkin_text, "checkin",
                          ser_lock=ser_lock)
            elif kind == "ask_again":
                print("[ASK_AGAIN] 仍无回应，补问：%s" % cfg.ask_text_again)
                _announce(g, ser_ref.get("ser"), cfg.ask_text_again, "ask_again",
                          ser_lock=ser_lock)
            elif kind == "resolved":
                print("[RESOLVED] 已确认：%s" % cfg.resolved_text)
                _announce(g, ser_ref.get("ser"), cfg.resolved_text, "resolved",
                          ser_lock=ser_lock)
            elif kind == "escalate":
                etype = ("checkin_missed" if g.ask_kind == "checkin"
                         else "radar_anomaly")
                if etype == "checkin_missed":
                    streak = em.record_checkin_missed(now)
                    detail = "约定时间未完成主动确认（连续第 %d 次未响应）" % streak
                else:
                    detail = "雷达较长时间未观测到人且门未开（异常迹象）"
                ev = em.create_event(etype, detail=detail,
                                     device_id=args.device_name, ts=now)
                print("[EVENT] %s -> %s" % (etype, ev["event_id"]))
                worker.submit_event(ev["event_id"])
            elif kind == "checkin_ok":
                # 诚实话术：只记录「今日已完成主动确认」，不叫「今日平安」。
                em.mark_checkin_ok(now)
                msg = em.queue_checkin_ok(text, ts=now)
                worker.submit_message(msg["id"])
            elif kind == "fault":
                ev = em.create_event("device_fault", detail=text,
                                     device_id=args.device_name, ts=now)
                print("[EVENT] device_fault -> %s" % ev["event_id"])
                worker.submit_event(ev["event_id"])
                _announce(g, ser_ref.get("ser"),
                          "我这边的雷达好像没连上，请看一下线。", "fault",
                          interrupt=True, ser_lock=ser_lock)
            elif kind == "recovered":
                closed = em.resolve_device_fault(now, args.device_name)
                if closed:
                    print("[EVENT] 设备恢复，自动关闭故障事件 %s" % closed)
            elif kind == "startup":
                print("[提示] " + text)
            elif kind == "away":
                print("[状态] " + text)
                _announce(g, ser_ref.get("ser"),
                          "出门了呀，那我不打扰了。", "away",
                          ser_lock=ser_lock)
            elif kind == "chat":
                spawn_chat(args)
            else:
                print("[%s] %s" % (kind, text))

        # 通知结果回传：SOS 发送失败必须明确播报「未成功发送」，不能假装已通知家人
        for r in worker.drain_results():
            if r.get("kind") == "message":
                if not r["ok"]:
                    print("[MSG] 主动确认消息发送失败（id=%s）：%s"
                          % (r["msg_id"], r["error"]))
                continue
            if r["ok"]:
                continue
            if (r["event_type"] == "sos" and not r["to_backup"]
                    and r["event_id"] not in offline_announced):
                offline_announced.add(r["event_id"])
                print("[EVENT] SOS 通知未成功发送（事件 %s）：%s"
                      % (r["event_id"], r["error"]))
                _announce(g, ser_ref.get("ser"),
                          "已收到求助，但当前通知未成功发送。"
                          "我会继续尝试联系家人，请保持冷静。",
                          "sos_offline", interrupt=True, ser_lock=ser_lock)
            else:
                print("[EVENT] 通知未成功发送（事件 %s）：%s"
                      % (r["event_id"], r["error"]))

        # 主/备联系人超时升级：无人认领保持待处理，绝不自动关闭
        if now - last_sweep >= 5.0:
            last_sweep = now
            for action, eid in em.sweep_escalation(
                    now, primary_timeout=args.primary_timeout,
                    backup_timeout=args.backup_timeout):
                if action == "notify_backup":
                    print("[EVENT] 事件 %s 主联系人超时未认领 -> 通知备用联系人" % eid)
                    worker.submit_event(eid, to_backup=True)
                else:
                    print("[EVENT] 事件 %s 仍无人认领（保持待处理，不自动关闭）" % eid)

        # 无人认领本地周期提示：家属端可能一直没人看，设备端按间隔再次语音提醒
        for ev in reminder.due_events(now):
            reminder.mark_reminded(ev["event_id"], now)
            print("[EVENT] 事件 %s 仍无人认领 -> 本地再次提示" % ev["event_id"])
            _announce(g, ser_ref.get("ser"), reminder_text(ev), "unclaimed",
                      interrupt=True, ser_lock=ser_lock)

        # 通知失败/待发：按指数退避重试，断网恢复后补发。
        # 每 notify_scan 秒扫描一次；effective_retry_delay 把退避上限压掉一个扫描粒度，
        # 保证恢复联网后 ≤ notify_retry_max 秒内发出（原实现扫描 20s + 封顶 60s 最坏 80s）。
        if now - last_retry >= args.notify_scan:
            last_retry = now
            for ev in em.pending_notifications():
                delay = effective_retry_delay(
                    ev["notify_attempts"], args.notify_retry,
                    args.notify_retry_max, args.notify_scan)
                if now - ev["updated_ts"] >= delay:
                    worker.submit_event(
                        ev["event_id"],
                        to_backup=(ev["escalated_to"] == "backup"))
            for msg in em.pending_messages():
                delay = effective_retry_delay(
                    msg["attempts"], args.notify_retry,
                    args.notify_retry_max, args.notify_scan)
                if now - msg["updated_ts"] >= delay:
                    worker.submit_message(msg["id"])

    try:
        while True:
            try:
                tick()
            except KeyboardInterrupt:
                raise
            except Exception as e:  # noqa: BLE001
                # 主循环单次异常不退出：红键 SOS 由独立线程负责，主动确认靠下一轮继续。
                print("[LOOP] 主循环异常：%s（继续运行）" % e)
                time.sleep(0.5)
            time.sleep(0.02)
    except KeyboardInterrupt:
        print("\n退出。统计：%r" % (g.counts,))
    finally:
        _chat_stop.set()
        voice.stop_speaking()
        for _ in range(20):
            if not _chat_busy["flag"]:
                break
            time.sleep(0.05)
        hb.stop()
        sos_service.close()
        worker.close(timeout=5.0)
        s = ser_ref.get("ser")
        if s is not None:
            try:
                s.close()
            except Exception:
                pass


def _announce(g, ser, text, kind, interrupt=False, ser_lock=None):
    """播一句，并让状态机在播完后的余振期内不采信「看到人」。

    机制要说清楚，否则修错了也看不出来：

    1) **aplay 是前台阻塞的**。播 8 秒，主循环就停 8 秒——不读串口、不调
       update。所以「播报期间状态机看到人」这件事本身不会发生。
    2) 危险在**播完之后那一瞬间**：这 8 秒里串口一直在收，OS 缓冲区积压
       几十帧，全是喇叭振动造成的假「看到人」。恢复后第一次 read 把它们
       一次性读进来 → 状态机判定「人回来了」→ 取消刚发起的静默事件 →
       老人没回应、家属也收不到推送。一次完全静默的漏报。

    两道防线，缺一不可：
      A. ser.reset_input_buffer()：把积压帧整段丢掉（主防线）。
      B. 从**播完那一刻**起再冻结一小段（余振窗），兜住恢复后头几帧
         仍可能读到的振动。起点必须是播完之后，不是播报之前 ——
         播报期间主循环本来就没在跑，那段冻结毫无作用，反而让
         speech_end 提前过期。这正是 18b1637 没修干净的原因：
         用播报前的 now 加音频时长，算出的终点恰好等于播完时刻，零余量。

    interrupt=True：用于 SOS / 故障等高优先级播报，可打断普通语音；
    若本次普通播报被更高优先级打断（speak 返回 "interrupted"），
    不再设置冻结窗直接返回。
    """
    dur = voice.phrase_seconds(kind) or g.cfg.speech_freeze
    mode = voice.speak(text, kind, strict=True, interrupt=interrupt)  # 前台阻塞，直到播完/被打断
    if mode == "interrupted":
        return
    t_done = time.time()

    # A) 丢掉播报期间的积压帧。不做这一步，下面的冻结基本白设。
    if ser is not None:
        try:
            if ser_lock is not None:
                with ser_lock:
                    ser.reset_input_buffer()
            else:
                ser.reset_input_buffer()
        except Exception:
            pass

    # B) 余振窗：音频长度的 25%，限制在 0.3–1.5 秒。
    #    喇叭停止后振膜还要衰减一会儿，雷达在这几十到几百毫秒里仍可能读到振动。
    tail = min(max(dur * 0.25, 0.3), 1.5)
    g.speaking_for(t_done, tail)


def spawn_chat(args):
    """把陪聊丢到后台线程。主循环必须继续读雷达。

    之前这里直接同步调用 do_chat，一旦用了 --chat-mode text，
    input() 会把整个主循环卡死几十秒：雷达帧积压、状态机停摆、
    问候与升级全部失效。而老人按下按键的那一刻，
    恰恰是他最可能需要被守护的时刻。
    """
    if args.chat_mode == "off":
        return
    if _chat_busy["flag"]:
        print("[聊天] 上一轮还没结束")
        return
    _chat_stop.clear()
    _chat_busy["flag"] = True
    threading.Thread(target=_chat_worker, args=(args,), daemon=True).start()


def _chat_worker(args):
    """语音模式：一次按键进入连续多轮对话，直到再按绿键/静音超时/安全事件抢占。"""
    try:
        with _chat_lock:
            if args.chat_mode == "text":
                do_chat(args)
                return
            if args.chat_mode != "voice":
                return
            timeout = max(5.0, float(getattr(args, "chat_idle_timeout", 15.0)))
            silence = max(0.3, float(getattr(args, "chat_silence", 1.8)))
            print("[聊天] 连续对话开始：直接说话，说完停顿 %.1f 秒自动识别；再按绿键结束，静音 %.0f 秒自动结束" % (silence, timeout))
            while not _chat_stop.is_set():
                q = record_utterance(args, _chat_stop)
                if _chat_stop.is_set():
                    break
                if q is None:
                    print("[聊天] 一段时间没说话，自动结束对话")
                    break
                if not q:
                    print("[聊天] 没听清，请再说一遍")
                    continue
                ans = voice.chat(q)
                if _chat_stop.is_set():
                    break
                voice.speak(ans)
                if _chat_stop.is_set():
                    break
                print("[聊天] 继续说，或再按绿键结束")
            print("[聊天] 对话结束")
    except Exception as e:
        print("[聊天] 异常：%s" % e)
    finally:
        _chat_busy["flag"] = False
        _chat_stop.clear()


def do_chat(args):
    """文本模式陪聊（一次一问）。失败绝不影响守护。"""
    if args.chat_mode == "off":
        return
    if args.chat_mode == "text":
        try:
            q = input("（对话）您说：").strip()
        except (EOFError, KeyboardInterrupt):
            return
    else:
        q = record_utterance(args, None)
        if not q:
            return
    if not q:
        return
    ans = voice.chat(q)
    voice.speak(ans)


def record_utterance(args, stop_event=None):
    """连续语音陪聊：边听边说，说完停顿约 chat_silence 秒后自动断句并识别。

    不再固定录 5 秒（会把没说完的话截断）；改为持续从 arecord 读 PCM：
    - 检测到声音（RMS >= --chat-vad-rms）后开始缓存；
    - 连续静音 >= --chat-silence 秒视为一句说完；
    - 单句最长 --chat-max-talk 秒强制结束；
    - 一直没人说话超过 --chat-idle-timeout 秒返回 None（自动结束对话）；
    - stop_event（绿键结束/安全事件/SOS）立即终止录音。
    """
    import array
    import math
    import subprocess
    import tempfile
    import wave

    if stop_event is not None and stop_event.is_set():
        return None
    wav = os.path.join(tempfile.gettempdir(), "guardian_stt.wav")

    # 麦克风设备名（~/.asoundrc 默认输出指向音箱，arecord 必须显式指定麦克风卡）
    cmd = ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", "16000", "-c", "1"]
    dev = os.environ.get("GUARDIAN_MIC_DEV", "").strip()
    if dev:
        cmd += ["-D", dev]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except Exception as e:
        print("[录音失败] %s（确认已接 USB 麦克风，且安装 alsa-utils）" % e)
        print("      若 ~/.asoundrc 已把默认设备指到音箱，需另设麦克风：")
        print("      arecord -l 查到卡号后 export GUARDIAN_MIC_DEV=plughw:<卡号>,0")
        return None

    chunk_bytes = 3200          # 0.1 秒：16000Hz * 2 字节
    silence_s = max(0.3, float(getattr(args, "chat_silence", 1.8)))
    max_talk_s = max(3.0, float(getattr(args, "chat_max_talk", 20.0)))
    wait_s = max(3.0, float(getattr(args, "chat_idle_timeout", 15.0)))
    vad_rms = max(1.0, float(getattr(args, "chat_vad_rms", 100.0)))

    buf = []
    pre = []
    speech_started = False
    t_start = time.time()
    t_voice_start = None
    last_voice = t_start
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            chunk = proc.stdout.read(chunk_bytes)
            if not chunk:
                break
            arr = array.array("h")
            try:
                arr.frombytes(chunk[: len(chunk) // 2 * 2])
            except Exception:
                arr = array.array("h")
            if len(arr):
                rms = math.sqrt(sum(float(x) * x for x in arr) / len(arr))
            else:
                rms = 0.0
            now = time.time()
            if rms >= vad_rms:
                if not speech_started:
                    speech_started = True
                    t_voice_start = now
                    print("[聊天] 听到你在说，说完停顿 %.1f 秒就识别…" % silence_s)
                    buf.extend(pre)
                    buf.append(chunk)
                    pre = []
                else:
                    buf.append(chunk)
                last_voice = now
            elif speech_started:
                buf.append(chunk)
            else:
                pre.append(chunk)
                if len(pre) > 3:       # 保留最多 0.3 秒前置，防止吞字
                    pre.pop(0)
            if speech_started:
                if now - last_voice >= silence_s:
                    break
                if t_voice_start is not None and now - t_voice_start >= max_talk_s:
                    break
            elif now - t_start >= wait_s:
                break
    except Exception as e:
        print("[录音失败] %s" % e)
        try:
            proc.kill()
        except Exception:
            pass
        return None
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=1)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    if stop_event is not None and stop_event.is_set():
        return None
    if not speech_started:
        rc = proc.returncode
        if rc is not None and rc > 0:
            print("[录音失败] arecord 退出码 %s（检查麦克风/设备号/是否被占用）" % rc)
        return None
    if not buf:
        return ""

    try:
        with wave.open(wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(16000)
            wf.writeframes(b"".join(buf))
    except Exception as e:
        print("[录音失败] 写 WAV 异常：%s" % e)
        return ""

    # vosk 与 sherpa-onnx 二选一，装了哪个都能往下走。
    # 这里只做能力探测，真正的识别在 _sherpa_transcribe 里。
    try:
        import vosk  # noqa: F401
    except ImportError:
        try:
            import sherpa_onnx  # noqa: F401
        except ImportError:
            print("[提示] 未安装离线语音识别。二选一：")
            print("       pip install vosk --break-system-packages  + 下载中文小模型（推荐，轻）")
            print("       pip install sherpa-onnx  + 下载中文模型（离线，精度更高）")
            print("       当前可用 --chat-mode text 先用键盘验证链路。")
            return ""
    return _sherpa_transcribe(wav)

_VOSK_MODEL = None
_VOSK_LOCK = threading.Lock()


def preload_vosk_model():
    """--chat-mode voice 启动时后台预加载识别模型，避免首次对话让老人干等 8 秒。"""
    global _VOSK_MODEL
    try:
        import vosk
        model_dir = os.environ.get("GUARDIAN_VOSK_MODEL", "vosk-model-small-cn-0.22")
        if not os.path.isdir(model_dir):
            print("[聊天] 模型预加载跳过：目录不存在 %s" % model_dir)
            return
        with _VOSK_LOCK:
            if _VOSK_MODEL is not None:
                return
            t0 = time.time()
            _VOSK_MODEL = vosk.Model(model_dir)
        print("[聊天] 语音识别模型已预加载（%.1fs）" % (time.time() - t0))
    except Exception as e:  # noqa: BLE001
        print("[聊天] 模型预加载失败（首次识别时再试）：%s" % e)


def _sherpa_transcribe(wav):
    """离线语音识别（Vosk）。

    模型默认从 ./vosk-model-small-cn-0.22 读，可用 GUARDIAN_VOSK_MODEL 覆盖。
    只在第一次调用时加载（Pi 5 上约 1–2 秒），之后常驻，不会每次按绿键都卡一下。
    识别失败一律返回空字符串，绝不抛异常——陪聊坏了不能影响守护。
    """
    global _VOSK_MODEL
    try:
        import json
        import wave

        import vosk
    except ImportError:
        print("[提示] 未安装 vosk。pip install vosk --break-system-packages")
        return ""

    model_dir = os.environ.get("GUARDIAN_VOSK_MODEL", "vosk-model-small-cn-0.22")
    if not os.path.isdir(model_dir):
        print("[提示] 找不到 Vosk 模型目录：%s" % model_dir)
        print("       wget https://alphacephei.com/vosk/models/vosk-model-small-cn-0.22.zip")
        print("       unzip vosk-model-small-cn-0.22.zip")
        return ""

    try:
        if _VOSK_MODEL is None:
            with _VOSK_LOCK:
                if _VOSK_MODEL is None:
                    print("[识别] 首次加载模型…")
                    t0 = time.time()
                    _VOSK_MODEL = vosk.Model(model_dir)
                    print("[识别] 模型加载完成（%.1fs）" % (time.time() - t0))
        with wave.open(wav, "rb") as wf:
            rec = vosk.KaldiRecognizer(_VOSK_MODEL, wf.getframerate())
            parts = []
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                if rec.AcceptWaveform(data):
                    parts.append(json.loads(rec.Result()).get("text", ""))
            parts.append(json.loads(rec.FinalResult()).get("text", ""))
    except Exception as e:
        print("[识别失败] %s" % e)
        return ""

    out = "".join(parts).replace(" ", "")
    print("[识别] %s" % (out or "（没听清）"))
    return out


if __name__ == "__main__":
    sys.exit(main())
