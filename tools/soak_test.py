#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""软件长跑测试（无需硬件、不联网、不真实推送）。

在临时 SQLite 与本地 HTTP 上持续跑：SOS 独立线程 → 通知 worker → 事件升级 →
无人认领本地提示 → 家属端 /api/state 查询 → 主动确认消息入账与重试 → 设备心跳。
按固定间隔触发，模拟家属认领并关闭事件，检查长时间运行后的异常、SQLite 完整性、
线程数与内存趋势。

这只是**软件长跑**，不能替代真机 24 h：没有 GPIO、串口、声卡、真实推送、
断电与硬件看门狗。

用法：
  python tools/soak_test.py --duration 60
  python tools/soak_test.py --duration 30 --json
"""
import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import tracemalloc
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import event_manager  # noqa: E402
import family_center  # noqa: E402
import notifier  # noqa: E402
import reminders  # noqa: E402
import sos_service  # noqa: E402
from health import HeartbeatClient  # noqa: E402

TOKEN = "soak-token"


class _SoakSender:
    """确定性假发送器：每第 4 次失败，其余成功；不联网、不打印。"""

    def __init__(self):
        self.calls = 0
        self.failed = 0

    def __call__(self, text, event_id=None):
        self.calls += 1
        if self.calls % 4 == 0:
            self.failed += 1
            return False
        return True


def run_soak(duration=60.0, interval=1.0, db_path=None, max_mem_mb=100.0,
             sos_every=10.0, message_every=15.0):
    tmp_dir = None
    using_tmp = not db_path
    if using_tmp:
        tmp_dir = tempfile.mkdtemp(prefix="guardian_soak_")
        db_path = os.path.join(tmp_dir, "events.db")

    em = event_manager.EventManager(db_path)
    sender = _SoakSender()
    worker = notifier.NotificationWorker(notifier.EventNotifier(em, sender=sender))
    announced = []

    def fake_announce(text, kind, interrupt=False):
        announced.append((kind, bool(interrupt)))

    sos = sos_service.SosService(em, worker, fake_announce,
                                 device_id="soak-device", dedup_window=1.0,
                                 logger=lambda *a: None)
    reminder = reminders.UnclaimedReminder(em, interval=2.0)
    hb = HeartbeatClient(manager=em, device_id="soak-device", interval=15.0)
    srv = family_center.make_server(em, "127.0.0.1", 0, TOKEN)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    errors = []
    ticks = 0
    events_created = 0
    messages_queued = 0
    reminders_fired = 0
    http_ok = 0
    lifecycle = {}
    start = time.time()
    last_progress = start
    last_sos = last_msg = -1e9

    tracemalloc.start()
    time.sleep(0.2)
    baseline_threads = threading.active_count()
    mem_start = 0.0
    mem_peak = 0.0
    mem_final = 0.0

    try:
        while True:
            now = time.time()
            elapsed = now - start
            if elapsed >= duration:
                break
            ticks += 1

            try:
                # 末尾留出闭环/发送时间，避免把「刚创建还没到关闭时间」算成失败
                if elapsed <= duration - 5.0 and now - last_sos >= sos_every:
                    last_sos = now
                    if not any(e["event_type"] == "sos" for e in em.open_events()):
                        sos.trigger(ts=now)
                if elapsed <= duration - 2.0 and now - last_msg >= message_every:
                    last_msg = now
                    msg = em.queue_checkin_ok("今日已完成主动确认", ts=now)
                    if msg["status"] == "pending":
                        messages_queued += 1
                    worker.submit_message(msg["id"])

                hb.beat_once(radar_ok=True, note="soak", ts=now)

                # 通知结果排空；失败由下面的 pending 循环重试（已关闭事件不再重试）
                worker.drain_results()
                for ev in em.pending_notifications():
                    worker.submit_event(ev["event_id"],
                                        to_backup=(ev["escalated_to"] == "backup"))
                for msg in em.pending_messages():
                    worker.submit_message(msg["id"])

                # 主/备超时升级（短超时便于在长跑内覆盖）
                for action, eid in em.sweep_escalation(
                        now, primary_timeout=0.5, backup_timeout=0.5):
                    if action == "notify_backup":
                        worker.submit_event(eid, to_backup=True)
                for ev in reminder.due_events(now):
                    reminder.mark_reminded(ev["event_id"], now)
                    reminders_fired += 1

                # 生命周期：认领 → 联系 → 关闭（按创建时间）
                for ev in em.open_events():
                    first = lifecycle.setdefault(ev["event_id"], now)
                    age = now - first
                    if age >= 1.5 and not ev["acknowledged_by"]:
                        em.acknowledge(ev["event_id"], by="主联系人", ts=now)
                    elif age >= 3.0:
                        em.start_contact(ev["event_id"], ts=now)
                        em.close_event(ev["event_id"], "联系老人",
                                       note="soak 自动闭环", ts=now)
                        lifecycle.pop(ev["event_id"], None)

                req = urllib.request.Request(
                    "http://127.0.0.1:%d/api/state" % port,
                    headers={"X-Guardian-Token": TOKEN})
                with urllib.request.urlopen(req, timeout=3) as r:
                    data = json.loads(r.read().decode("utf-8"))
                    if data.get("ok"):
                        http_ok += 1
                    else:
                        errors.append("api/state 返回 ok=false")
            except Exception as e:  # noqa: BLE001
                errors.append("%s: %s" % (type(e).__name__, e))

            current, peak = tracemalloc.get_traced_memory()
            mem_peak = max(mem_peak, peak / (1024 * 1024))
            if not mem_start:
                mem_start = current / (1024 * 1024)

            if now - last_progress >= 10.0:
                last_progress = now
                print("[SOAK] %.0fs ticks=%d events=%d open=%d threads=%d mem=%.2fMB"
                      % (elapsed, ticks, len(em.list_events(limit=100000)),
                         len(em.open_events()), threading.active_count(),
                         current / (1024 * 1024)), flush=True)

            time.sleep(interval)
    finally:
        sos.close()
        worker.close(timeout=5.0)
        hb.stop()
        srv.shutdown()
        srv.server_close()
        time.sleep(0.2)
        mem_final = tracemalloc.get_traced_memory()[0] / (1024 * 1024)
        tracemalloc.stop()

    all_events = em.list_events(limit=100000)
    events_created = len(all_events)
    closed_count = sum(1 for e in all_events if e["event_status"] == "closed")
    pending_notifs = len(em.pending_notifications())
    pending_msgs = len(em.pending_messages())
    recent_msgs = em.recent_messages(limit=100000)
    messages_sent = sum(1 for m in recent_msgs if m["status"] == "sent")
    final_threads = threading.active_count()

    conn = sqlite3.connect(db_path)
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    db_bytes = os.path.getsize(db_path) if os.path.exists(db_path) else 0

    checks = {
        "no_errors": not errors,
        "sqlite_integrity": integrity == "ok",
        "threads_stable": final_threads <= baseline_threads + 2,
        "memory_bounded": (mem_final - mem_start) <= max_mem_mb,
        "events_created": len(all_events) >= 1,
        "events_settled": (closed_count == len(all_events) and pending_notifs == 0)
                          if duration >= 8.0 else (pending_notifs == 0),
        "messages_settled": pending_msgs == 0 and messages_sent >= messages_queued,
    }
    status = "PASS" if all(checks.values()) else "FAIL"
    summary = {
        "status": status,
        "duration_s": round(time.time() - start, 1),
        "ticks": ticks,
        "events_created": events_created,
        "events_closed": closed_count,
        "events_pending_notification": pending_notifs,
        "messages_queued": messages_queued,
        "messages_sent": messages_sent,
        "messages_pending": pending_msgs,
        "reminders_fired": reminders_fired,
        "sender_calls": sender.calls,
        "sender_failed": sender.failed,
        "http_state_ok": http_ok,
        "announced": len(announced),
        "sqlite_integrity": integrity,
        "db_bytes": db_bytes,
        "threads_start": baseline_threads,
        "threads_end": final_threads,
        "mem_start_mb": round(mem_start, 2),
        "mem_peak_mb": round(mem_peak, 2),
        "mem_final_mb": round(mem_final, 2),
        "checks": checks,
        "errors": errors[:10],
    }
    if tmp_dir and using_tmp:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return summary


def main():
    ap = argparse.ArgumentParser(description="守护星软件长跑测试（无硬件、不联网）")
    ap.add_argument("--duration", type=float, default=60.0, help="运行秒数")
    ap.add_argument("--interval", type=float, default=1.0, help="主循环间隔秒数")
    ap.add_argument("--db", default=None, help="可选：事件库路径（默认临时目录）")
    ap.add_argument("--max-mem-mb", type=float, default=100.0,
                    help="允许的内存增长上限（MB，默认 100）")
    ap.add_argument("--sos-every", type=float, default=10.0,
                    help="每隔多少秒触发一次 SOS（默认 10）")
    ap.add_argument("--message-every", type=float, default=15.0,
                    help="每隔多少秒入账一条主动确认消息（默认 15）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()
    res = run_soak(duration=args.duration, interval=args.interval,
                   db_path=args.db, max_mem_mb=args.max_mem_mb,
                   sos_every=args.sos_every, message_every=args.message_every)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("\n软件长跑结果: %s" % res["status"])
        print("  时长 %.1fs ｜ ticks=%d ｜ 事件 %d 条（已关闭 %d）｜ 消息 %d 条（已发送 %d）"
              % (res["duration_s"], res["ticks"], res["events_created"],
                 res["events_closed"], res["messages_queued"], res["messages_sent"]))
        print("  HTTP /api/state 成功 %d 次 ｜ 本地提示 %d 次 ｜ 发送器调用 %d 次（失败 %d）"
              % (res["http_state_ok"], res["reminders_fired"],
                 res["sender_calls"], res["sender_failed"]))
        print("  SQLite integrity=%s ｜ 线程 %d→%d ｜ 内存 %.2f→%.2f MB（峰值 %.2f）"
              % (res["sqlite_integrity"], res["threads_start"], res["threads_end"],
                 res["mem_start_mb"], res["mem_final_mb"], res["mem_peak_mb"]))
        for k, v in res["checks"].items():
            print("  [%s] %s" % ("PASS" if v else "FAIL", k))
        if res["errors"]:
            print("  错误样例：%r" % res["errors"][:5])
    return 0 if res["status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
