#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按事件打印三阶段留痕时间线（只读本地 SQLite，不联网、不修改数据）。

三阶段分别记录、互不替代：
  - 平台已受理：notified_at/notified_ts + notify_log（只表示推送平台受理，不等于家属已读）
  - 家属已确认：acknowledged_by + acknowledged_at/ts（家属点 ① 我已收到通知）
  - 家属已响应：contacted_at/ts（点 ② 我正在联系老人）或 enroute_at/ts（点 ③ 前往/已联系其他帮助人员）
  - 完成处理：closed_at/ts + closed_by + action_taken + action_note（点 ④ 已确认处理结果）
系统自动关闭（closed_by=system，例如设备故障恢复）单独标注，不混入人工处理。

用法：
  python tools/event_timeline.py
  python tools/event_timeline.py --event-id EV-2026...
  python tools/event_timeline.py --limit 10 --json
"""
import argparse
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from event_manager import DEFAULT_DB, EVENT_TITLES  # noqa: E402


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _stages(ev):
    handled = bool(ev.get("contacted_ts") or ev.get("enroute_ts"))
    closed = ev.get("event_status") == "closed"
    closed_by = ev.get("closed_by") or ""
    if closed and closed_by == "system":
        status = "系统自动关闭（非人工处理）"
    elif closed:
        status = "已闭环：家属完成处理④"
    elif handled:
        status = "已记录响应②/③，尚未关闭④"
    elif ev.get("acknowledged_ts") or ev.get("acknowledged_by"):
        status = "家属已确认①，尚未记录响应②/③"
    elif ev.get("notified_ts"):
        status = "平台已受理，家属尚未确认①"
    else:
        status = "仅创建/通知未受理"
    return {
        "platform_accepted": {
            "done": bool(ev.get("notified_ts")),
            "at": ev.get("notified_at") or "",
            "ts": ev.get("notified_ts") or 0,
            "note": "仅表示推送平台受理，不等于家属已读",
        },
        "family_acknowledged": {
            "done": bool(ev.get("acknowledged_by") or ev.get("acknowledged_ts")),
            "by": ev.get("acknowledged_by") or "",
            "at": ev.get("acknowledged_at") or "",
            "ts": ev.get("acknowledged_ts") or 0,
            "note": "点 ① 我已收到通知；不等于已联系老人",
        },
        "contacted": {
            "done": bool(ev.get("contacted_ts")),
            "at": ev.get("contacted_at") or "",
            "ts": ev.get("contacted_ts") or 0,
            "note": "点 ② 我正在联系老人",
        },
        "enroute": {
            "done": bool(ev.get("enroute_ts")),
            "at": ev.get("enroute_at") or "",
            "ts": ev.get("enroute_ts") or 0,
            "note": "点 ③ 我正在前往/已联系其他帮助人员",
        },
        "closed": {
            "done": closed,
            "by": closed_by,
            "at": ev.get("closed_at") or "",
            "ts": ev.get("closed_ts") or 0,
            "action_taken": ev.get("action_taken") or "",
            "action_note": ev.get("action_note") or "",
            "note": "点 ④ 已确认处理结果；必须已点①且已点②或③",
        },
        "hop_event": {
            "notified": bool(ev.get("notified_ts")),
            "acknowledged": bool(ev.get("acknowledged_by") or ev.get("acknowledged_ts")),
            "responded": handled,
            "closed": closed,
        },
        "status": status,
    }


def collect(db_path, event_id=None, limit=10):
    result = {
        "db_path": db_path,
        "db_exists": os.path.exists(db_path),
        "events": [],
        "notes": [],
    }
    if not result["db_exists"]:
        result["notes"].append("事件库文件不存在：无事件可展示")
        return result
    conn = sqlite3.connect(db_path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        if not _table_exists(conn, "events"):
            result["notes"].append("事件库缺少 events 表")
            return result
        if event_id:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM events WHERE event_id=?", (event_id,)).fetchall()]
        else:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM events ORDER BY created_ts DESC LIMIT ?",
                (max(1, int(limit)),)).fetchall()]
        has_log = _table_exists(conn, "notify_log")
        for ev in rows:
            ev["title"] = EVENT_TITLES.get(ev["event_type"], ev["event_type"])
            ev["stages"] = _stages(ev)
            if has_log:
                ev["notify_log"] = [dict(r) for r in conn.execute(
                    "SELECT ts, to_backup, ok, error FROM notify_log "
                    "WHERE event_id=? ORDER BY ts ASC", (ev["event_id"],)).fetchall()]
            else:
                ev["notify_log"] = []
            result["events"].append(ev)
    finally:
        conn.close()
    return result


def _fmt_ts(ts):
    if not ts:
        return None
    import time
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))


def format_text(r):
    lines = ["事件库：%s" % r["db_path"]]
    for n in r["notes"]:
        lines.append("  [提示] %s" % n)
    if not r["events"]:
        lines.append("没有匹配的事件。")
        return "\n".join(lines)
    for ev in r["events"]:
        st = ev["stages"]
        lines.append("")
        lines.append("事件 %s ｜ %s ｜ %s ｜ 状态：%s" % (
            ev["event_id"], ev["title"], ev.get("device_id", ""), ev["event_status"]))
        lines.append("  创建：%s" % (ev.get("created_at") or _fmt_ts(ev.get("created_ts")) or "—"))
        p = st["platform_accepted"]
        lines.append("  平台已受理（≠家属已读）：%s%s" % (
            p["at"] or _fmt_ts(p["ts"]) or "未受理",
            "（已重试 %d 次，最近错误：%s）" % (
                ev.get("notify_attempts") or 0, ev.get("last_error") or "")
            if ev.get("last_error") else ""))
        a = st["family_acknowledged"]
        lines.append("  家属已确认①：%s" % (
            "%s（%s）" % (a["at"] or _fmt_ts(a["ts"]), a["by"]) if a["done"] else "未确认"))
        c = st["contacted"]
        e = st["enroute"]
        resp = []
        if c["done"]:
            resp.append("联系老人② " + (c["at"] or _fmt_ts(c["ts"])))
        if e["done"]:
            resp.append("前往/已联系其他帮助③ " + (e["at"] or _fmt_ts(e["ts"])))
        lines.append("  响应动作②/③：%s" % (" ｜ ".join(resp) if resp else "未记录"))
        cl = st["closed"]
        if cl["done"]:
            lines.append("  完成处理④：%s ｜ 关闭人：%s ｜ 动作：%s%s" % (
                cl["at"] or _fmt_ts(cl["ts"]), cl["by"] or "—",
                cl["action_taken"] or "—",
                (" ｜ 说明：" + cl["action_note"]) if cl["action_note"] else ""))
        else:
            lines.append("  完成处理④：未关闭")
        lines.append("  阶段判定：%s" % st["status"])
        if ev.get("notify_log"):
            ok_n = sum(1 for x in ev["notify_log"] if x["ok"])
            lines.append("  通知日志：共 %d 次尝试，成功 %d 次" % (
                len(ev["notify_log"]), ok_n))
            for x in ev["notify_log"]:
                lines.append("    - %s ｜ %s ｜ %s%s" % (
                    _fmt_ts(x["ts"]) or x["ts"],
                    "备用通道" if x["to_backup"] else "主通道",
                    "平台已受理" if x["ok"] else "发送失败",
                    (" ｜ " + x["error"]) if x.get("error") else ""))
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="按事件查看三阶段留痕时间线（只读）")
    ap.add_argument("--db", default=os.environ.get("GUARDIAN_EVENTS_DB") or DEFAULT_DB,
                    help="事件库路径（默认 data/guardian_events.db）")
    ap.add_argument("--event-id", default=None, help="只看指定事件")
    ap.add_argument("--limit", type=int, default=10, help="最多显示最近多少条（默认 10）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()
    r = collect(args.db, event_id=args.event_id, limit=args.limit)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(format_text(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
