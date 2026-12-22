# -*- coding: utf-8 -*-
"""断网补发真机补测 A / B 自动化（在树莓派上运行，需要 sudo）。

补测 A（不重启、只恢复网络）：
  1) 临时阻断出站 443（模拟断网，微信推送失败）；
  2) 提示你按一下红色求助键，脚本自动等新 SOS 事件落库并通知失败；
  3) 解除 443 阻断（不重启整机），等待 ≤60 秒内自动补发成功；
  4) 校验：同一事件编号/创建时间不变、通知尝试次数增加、补发耗时 ≤60 秒；
  5) 打印按当前事件生成的补发文案（核对开头应为【补发｜原始时间 HH:MM，非实时】）。
  任何情况下退出都会自动清除 443 阻断。

补测 B（补发成功后再次重启不重复）：
  1) 记录已补发成功事件的 notified_at / notify_attempts；
  2) systemctl restart guardian.service；
  3) 等 25 秒后核对：同一事件通知尝试次数与受理时间均未变化（不重复推送）。

用法（树莓派仓库目录）：
    sudo python3 tools/verify_ab_resend.py A      # 或 B / all，默认 all
      --event EV-...    可选：补测 B 指定事件（默认取最新已受理未关闭的 SOS）
    sudo python3 tools/verify_ab_resend.py all --max-resend 60

注意：期间 443 被阻断时微信推送、cpolar 隧道都会暂时不通（属正常），脚本结束会自动解除。
真实按下红色求助键需要人工操作。
"""
import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(ROOT, "data", "guardian_events.db")
sys.path.insert(0, os.path.join(ROOT, "src"))

from notifier import LATE_NOTIFY_S, event_message  # noqa: E402

SERVICE = "guardian.service"


def _say(msg):
    print(msg, flush=True)


def _prefix():
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        return []
    if shutil.which("sudo"):
        return ["sudo"]
    return []


def _run(args, check=False):
    return subprocess.run(_prefix() + args, capture_output=True, text=True, check=check)


def block_443():
    _run(["iptables", "-I", "OUTPUT", "-p", "tcp", "--dport", "443", "-j", "REJECT"], check=True)


def unblock_443():
    n = 0
    for _ in range(20):
        if _run(["iptables", "-C", "OUTPUT", "-p", "tcp", "--dport", "443", "-j", "REJECT"]).returncode != 0:
            break
        _run(["iptables", "-D", "OUTPUT", "-p", "tcp", "--dport", "443", "-j", "REJECT"])
        n += 1
    return n


def is_blocked():
    return _run(["iptables", "-C", "OUTPUT", "-p", "tcp", "--dport", "443", "-j", "REJECT"]).returncode == 0


def _db(db_path):
    con = sqlite3.connect(db_path, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def get_event(db_path, event_id):
    con = _db(db_path)
    try:
        row = con.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def latest_sos_open(db_path):
    con = _db(db_path)
    try:
        row = con.execute(
            "SELECT * FROM events WHERE event_type='sos' AND event_status!='closed' "
            "ORDER BY created_ts DESC LIMIT 1").fetchone()
        return dict(row) if row else None
    finally:
        con.close()


def _iso_to_ts(iso):
    if not iso:
        return None
    return datetime.fromisoformat(str(iso).replace("Z", "")).timestamp()


def _wait_for(fn, timeout, interval=0.5, desc=""):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(interval)
    return None


def new_sos_after(db_path, known_ids):
    con = _db(db_path)
    try:
        for r in con.execute(
                "SELECT * FROM events WHERE event_type='sos' "
                "ORDER BY created_ts DESC LIMIT 10"):
            if r["event_id"] not in known_ids:
                return dict(r)
        return None
    finally:
        con.close()


def expected_resend_text(ev, late=True):
    """按当前事件构造文案，用于核对补发前缀。"""
    slim = {"event_type": ev["event_type"], "created_at": ev["created_at"],
            "device_id": ev["device_id"], "event_id": ev["event_id"]}
    return event_message(slim, to_backup=False, backup_independent=True, late=late)


def test_a(db_path=DEFAULT_DB, key_timeout=45.0, max_resend=60.0, out=_say):
    """补测 A：断网按红键 → 不重启、解除阻断 → ≤max_resend 秒补发成功。返回 (ok, event_id)。"""
    res = [True]

    def check(name, ok, detail=""):
        out("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                             ("  · " + detail) if detail else ""))
        if not ok:
            res[0] = False
        return ok

    out("== 补测 A：不重启、只恢复网络，≤%g 秒自动补发 ==" % max_resend)
    if not os.path.exists(db_path):
        check("事件库存在", False, db_path)
        return False, ""
    if is_blocked():
        out("  检测到已有 443 REJECT 残留，先清理后再开始…")
        unblock_443()
    if is_blocked():
        check("开始前 443 干净", False, "无法清理现有 REJECT 规则")
        return False, ""

    con = _db(db_path)
    try:
        before_ids = set(r["event_id"] for r in con.execute(
            "SELECT event_id FROM events WHERE event_type='sos'"))
    finally:
        con.close()

    eid = ""
    try:
        block_443()
        ok_block = is_blocked()
        check("已阻断出站 443（模拟断网）", ok_block)
        if not ok_block:
            return False, ""
        out("  >>> 请现在按一下树莓派的【红色求助键】（%d 秒内）…" % int(key_timeout))
        ev = _wait_for(lambda: new_sos_after(db_path, before_ids), key_timeout, 0.5)
        if not ev:
            check("按红键后新 SOS 事件落库", False, "等待超时，未检测到新 SOS 事件")
            return False, ""
        eid = ev["event_id"]
        created_at = ev["created_at"]
        check("按红键后新 SOS 事件落库", True, "%s 创建于 %s" % (eid, created_at))

        # 等通知失败（断网下 WxPusher 不可达）
        failed = _wait_for(
            lambda: (lambda e: e if e and not e["notified_at"] and (
                e["notification_status"] in ("failed", "retrying") or (e["notify_attempts"] or 0) >= 1
            ) else None)(get_event(db_path, eid)),
            45.0, 0.5)
        if not failed:
            e = get_event(db_path, eid)
            check("断网下通知失败并保留待补发", False,
                  "状态=%s 尝试=%s 受理=%s" % (
                      (e or {}).get("notification_status"), (e or {}).get("notify_attempts"),
                      (e or {}).get("notified_at")))
            return False, eid
        check("断网下通知失败并保留待补发", True,
              "状态=%s 尝试 %s 次，事件仍在库里" % (
                  failed["notification_status"], failed["notify_attempts"]))
    finally:
        removed = unblock_443()
        out("  已解除 443 阻断（移除 %d 条 REJECT）" % removed)

    # 不重启整机：等自动补发
    t_unblock = time.time()
    sent = _wait_for(
        lambda: (lambda e: e if e and e["notified_at"] and e["notification_status"] == "sent" else None)(
            get_event(db_path, eid)),
        max_resend + 10.0, 0.5)
    if not sent:
        e = get_event(db_path, eid) or {}
        check("恢复联网后自动补发成功", False,
              "%g 秒内未补发（状态=%s 尝试=%s）" % (
                  max_resend + 10.0, e.get("notification_status"), e.get("notify_attempts")))
        return False, eid
    notified_ts = _iso_to_ts(sent["notified_at"])
    delay = (notified_ts - t_unblock) if notified_ts else -1
    check("恢复联网后 ≤%g 秒内自动补发" % max_resend, 0 <= delay <= max_resend,
          "解除阻断→平台受理 %.1f 秒" % delay)
    check("同一事件编号与创建时间不变", sent["created_at"] == created_at,
          "编号 %s ｜ 创建 %s" % (sent["event_id"], sent["created_at"]))
    check("通知尝试次数增加（确为重新发送）", (sent["notify_attempts"] or 0) >= 2,
          "共尝试 %s 次" % sent["notify_attempts"])
    was_late = (notified_ts - float(sent["created_ts"])) > LATE_NOTIFY_S
    msg = expected_resend_text(sent, late=was_late)
    expect_prefix = "【补发｜原始时间 %s，非实时】" % sent["created_at"][11:16]
    check("补发文案带【补发｜原始时间 HH:MM，非实时】",
          msg.startswith(expect_prefix) if was_late else True,
          ("文案开头：" + msg[:36]) if was_late else "本次在 %.0f 秒内发出，不标补发" % LATE_NOTIFY_S)
    out("  （手机微信收到的补发提醒开头应与上面文案一致）")
    out("  补测 A 事件：%s ｜ 未关闭，可继续用 tools/verify_family_flow.py 关闭" % eid)
    return res[0], eid


def test_b(db_path=DEFAULT_DB, event_id="", wait_s=25.0, out=_say):
    """补测 B：补发成功后再重启整机，同一事件不重复推送。返回是否通过。"""
    ok_all = True

    def check(name, ok, detail=""):
        nonlocal ok_all
        out("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                             ("  · " + detail) if detail else ""))
        if not ok:
            ok_all = False
        return ok

    out("== 补测 B：补发成功后再重启整机，不重复推送 ==")
    ev = get_event(db_path, event_id) if event_id else latest_sos_open(db_path)
    if not ev:
        check("找到已补发成功的事件", False, "未找到事件（可用 --event 指定）")
        return False
    if not ev.get("notified_at") or ev.get("notification_status") != "sent":
        check("目标事件已补发成功", False, "状态=%s 受理=%s" % (
            ev.get("notification_status"), ev.get("notified_at")))
        return False
    check("目标事件已补发成功", True, "%s ｜ 受理 %s ｜ 尝试 %s 次" % (
        ev["event_id"], ev["notified_at"], ev["notify_attempts"]))
    snap = (ev["notified_at"], ev["notify_attempts"], ev["event_status"])

    active = _run(["systemctl", "is-active", SERVICE]).stdout.strip()
    if active != "active":
        check("guardian.service 处于 active（可被 systemd 重启）", False,
              "当前 %s；本补测需要 systemd 运行整机（先启用 guardian.service）" % (active or "未知"))
        return False
    r = _run(["systemctl", "restart", SERVICE])
    check("重启 guardian.service", r.returncode == 0, r.stderr.strip()[:120])
    _wait_for(lambda: _run(["systemctl", "is-active", SERVICE]).stdout.strip() == "active",
              15.0, 0.5)
    out("  等 %.0f 秒，观察重启后是否重复推送…" % wait_s)
    time.sleep(wait_s)
    after = get_event(db_path, ev["event_id"])
    if not after:
        check("重启后事件仍在库里", False)
        return False
    check("重启后事件仍在库里", True, "状态 %s" % after["event_status"])
    check("通知受理时间未变（未重复推送）", after["notified_at"] == snap[0],
          "重启前 %s ｜ 重启后 %s" % (snap[0], after["notified_at"]))
    check("通知尝试次数未增加", after["notify_attempts"] == snap[1],
          "重启前 %s 次 ｜ 重启后 %s 次" % (snap[1], after["notify_attempts"]))
    return ok_all


def main(argv=None):
    ap = argparse.ArgumentParser(description="断网补发真机补测 A/B 自动化")
    ap.add_argument("mode", nargs="?", default="all", choices=["A", "B", "all", "a", "b"])
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--event", default="", help="补测 B 指定事件（默认最新未关闭 SOS）")
    ap.add_argument("--max-resend", type=float, default=60.0)
    ap.add_argument("--key-timeout", type=float, default=45.0)
    ap.add_argument("--wait-b", type=float, default=25.0)
    args = ap.parse_args(argv)
    mode = args.mode.upper() if args.mode != "all" else "all"
    if mode in ("A", "all"):
        ok_a, eid = test_a(args.db, args.key_timeout, args.max_resend)
        if mode == "all":
            if not ok_a:
                _say("补测 A 未通过，跳过补测 B。")
                return 1
            args.event = args.event or eid
    if mode in ("B", "all"):
        ok_b = test_b(args.db, args.event, args.wait_b)
        if not ok_b:
            return 1
    _say("补测完成：通过。")
    _say("请把上面输出与 python3 tools/event_timeline.py --limit 3 的结果留档。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
