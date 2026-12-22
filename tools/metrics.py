#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""响应与处理指标统计（只读本地 SQLite 事件库，不联网、不修改数据）。

指标口径（都写成可核对的定义，空库不编造比率）：
  - 通知成功率（按事件）：平台已受理过的事件数 / 事件总数
  - 通知尝试成功率：notify_log 中成功次数 / 通知尝试总次数
  - 关闭率：已关闭事件数 / 事件总数
  - 无人认领率：标记 unclaimed 的事件数 / 事件总数
  - 三阶段漏斗（分别计数，不互相替代）：
      已创建 → 平台已受理（notified_ts，只表示平台受理，不等于家属已读）
             → 家属已确认（acknowledged_ts，点① 我已收到通知）
             → 已记录响应（contacted_ts 或 enroute_ts，点② 联系老人 / ③ 前往或已联系他人）
             → 已关闭（人工/家属关闭 closed_by≠system；系统自动关闭单列）
       家属关闭再细分：含②/③响应时间戳（完整流程）与无②/③（2026-12-21 强制顺序前的历史数据）
  - 响应时间：来自事件时间戳差值，缺失步骤不计入、不估算

用法：
  python tools/metrics.py
  python tools/metrics.py --db path/to/guardian_events.db --json
"""
import argparse
import json
import os
import sqlite3
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from event_manager import EventManager, DEFAULT_DB  # noqa: E402


def _mean(vals):
    if not vals:
        return None
    return round(sum(vals) / float(len(vals)), 1)


def _median(vals):
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    if n % 2:
        return round(s[n // 2], 1)
    return round((s[n // 2 - 1] + s[n // 2]) / 2.0, 1)


def _percentile(vals, q):
    """线性插值百分位（q 取 0..1）；无样本返回 None。"""
    if not vals:
        return None
    s = sorted(vals)
    if len(s) == 1:
        return round(s[0], 1)
    pos = (len(s) - 1) * float(q)
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    frac = pos - lo
    return round(s[lo] + (s[hi] - s[lo]) * frac, 1)


UNCONFIRMED_OVERDUE_S = 300.0


def _table_exists(conn, name):
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _fetch(conn, sql, args=()):
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def collect(db_path, now=None):
    """读取事件库并返回指标字典；库不存在或表为空时返回零样本结果。"""
    now_ts = float(now if now is not None else time.time())
    result = {
        "db_path": db_path,
        "db_exists": os.path.exists(db_path),
        "events_total": 0,
        "events_by_type": {},
        "events_by_status": {},
        "notification": {
            "event_notified": 0,
            "event_notify_rate": None,
            "attempts": 0,
            "attempts_ok": 0,
            "attempt_success_rate": None,
            "backup_attempts": 0,
        },
        "closure_rate": None,
        "closed_events": 0,
        "unclaimed_events": 0,
        "unclaimed_rate": None,
        "funnel": {
            "created": 0,
            "platform_notified": 0,
            "family_acknowledged": 0,
            "responded": 0,
            "closed_by_family": 0,
            "closed_by_family_with_response": 0,
            "closed_by_family_without_response_legacy": 0,
            "closed_by_system": 0,
        },
        "response_seconds": {},
        "unconfirmed": {
            "overdue_seconds": UNCONFIRMED_OVERDUE_S,
            "unconfirmed_total": 0,
            "overdue_total": 0,
            "items": [],
        },
        "checkin": {},
        "messages": {"total": 0, "by_kind": {}, "checkin_ok_sent": 0, "checkin_ok_total": 0},
        "devices": [],
        "notes": [],
    }
    if not result["db_exists"]:
        result["notes"].append("事件库文件不存在：暂无事件数据，不计算比率")
        return result

    conn = sqlite3.connect(db_path, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        if not _table_exists(conn, "events"):
            result["notes"].append("事件库缺少 events 表：无常住事件数据，不计算比率")
            return result

        events = _fetch(conn, "SELECT * FROM events ORDER BY created_ts ASC")
        total = len(events)
        result["events_total"] = total
        by_type = {}
        by_status = {}
        notified = closed = unclaimed = 0
        funnel = result["funnel"]
        rt_vals = {"created_to_notified": [], "notified_to_ack": [],
                   "created_to_ack": [], "ack_to_contact": [],
                   "ack_to_enroute": [], "ack_to_close": [],
                   "handled_to_close": [], "created_to_close": []}
        unconfirmed_items = []
        for ev in events:
            by_type[ev["event_type"]] = by_type.get(ev["event_type"], 0) + 1
            by_status[ev["event_status"]] = by_status.get(ev["event_status"], 0) + 1
            if ev.get("notified_ts"):
                notified += 1
                funnel["platform_notified"] += 1
            if ev.get("acknowledged_ts") or ev.get("acknowledged_by"):
                funnel["family_acknowledged"] += 1
            has_response = bool(ev.get("contacted_ts") or ev.get("enroute_ts"))
            if has_response:
                funnel["responded"] += 1
            if ev["event_status"] == "closed":
                closed += 1
                if (ev.get("closed_by") or "") == "system":
                    funnel["closed_by_system"] += 1
                else:
                    funnel["closed_by_family"] += 1
                    if has_response:
                        funnel["closed_by_family_with_response"] += 1
                    else:
                        funnel["closed_by_family_without_response_legacy"] += 1
            elif not (ev.get("acknowledged_ts") or ev.get("acknowledged_by")):
                # 未关闭且还没有①家属确认：列入超时未确认清单（只列事实，不推断原因）。
                created_ts = float(ev.get("created_ts") or 0)
                waited = round(max(0.0, now_ts - created_ts), 1) if created_ts else None
                unconfirmed_items.append({
                    "event_id": ev["event_id"],
                    "event_type": ev["event_type"],
                    "created_at": ev.get("created_at") or "",
                    "notification_status": ev.get("notification_status") or "",
                    "notify_attempts": int(ev.get("notify_attempts") or 0),
                    "waited_seconds": waited,
                    "overdue": bool(waited is not None
                                    and waited > UNCONFIRMED_OVERDUE_S),
                })
            if ev.get("unclaimed"):
                unclaimed += 1
            rt = EventManager.response_times(ev)
            for k in rt_vals:
                if rt.get(k) is not None:
                    rt_vals[k].append(rt[k])
        funnel["created"] = total
        if funnel["closed_by_family_without_response_legacy"]:
            result["notes"].append(
                "家属关闭 %d 条中有 %d 条没有②/③响应时间戳：为 2026-12-21 强制 "
                "①→②/③→④ 顺序前的历史数据（旧流程允许只点①后直接关闭）；"
                "整改后关闭的事件必须已记录②/③，可用 tools/event_timeline.py 逐条核对。"
                % (funnel["closed_by_family"],
                   funnel["closed_by_family_without_response_legacy"]))
        unconfirmed_items.sort(key=lambda x: x["waited_seconds"] or 0, reverse=True)
        result["unconfirmed"]["unconfirmed_total"] = len(unconfirmed_items)
        result["unconfirmed"]["overdue_total"] = sum(
            1 for x in unconfirmed_items if x["overdue"])
        result["unconfirmed"]["items"] = unconfirmed_items
        result["events_by_type"] = by_type
        result["events_by_status"] = by_status
        result["closed_events"] = closed
        result["unclaimed_events"] = unclaimed
        if total:
            result["notification"]["event_notified"] = notified
            result["notification"]["event_notify_rate"] = round(notified / float(total), 3)
            result["closure_rate"] = round(closed / float(total), 3)
            result["unclaimed_rate"] = round(unclaimed / float(total), 3)
        else:
            result["notes"].append("事件 0 条：无样本，不计算比率")

        if _table_exists(conn, "notify_log"):
            attempts = _fetch(conn, "SELECT ok, to_backup FROM notify_log")
            result["notification"]["attempts"] = len(attempts)
            result["notification"]["attempts_ok"] = sum(1 for a in attempts if a["ok"])
            result["notification"]["backup_attempts"] = sum(
                1 for a in attempts if a["to_backup"])
            if attempts:
                result["notification"]["attempt_success_rate"] = round(
                    result["notification"]["attempts_ok"] / float(len(attempts)), 3)

        for k, vals in rt_vals.items():
            result["response_seconds"][k] = {
                "samples": len(vals), "mean": _mean(vals), "median": _median(vals),
                "p50": _percentile(vals, 0.50), "p95": _percentile(vals, 0.95),
            }

        if _table_exists(conn, "device_state"):
            state = {r["key"]: r["value"] for r in _fetch(
                conn, "SELECT key, value FROM device_state")}
            result["checkin"] = {
                "last_ok_date": state.get("last_checkin_ok_date", ""),
                "last_ok_at": state.get("last_checkin_ok_at", ""),
                "last_missed_at": state.get("last_checkin_missed_at", ""),
                "missed_streak": int(state.get("checkin_missed_streak", "0") or 0),
            }

        if _table_exists(conn, "family_messages"):
            msgs = _fetch(conn, "SELECT kind, status FROM family_messages")
            result["messages"]["total"] = len(msgs)
            kinds = {}
            for m in msgs:
                kinds[m["kind"]] = kinds.get(m["kind"], 0) + 1
                if m["kind"] == "checkin_ok":
                    result["messages"]["checkin_ok_total"] += 1
                    if m["status"] == "sent":
                        result["messages"]["checkin_ok_sent"] += 1
            result["messages"]["by_kind"] = kinds

        if _table_exists(conn, "device_health"):
            result["devices"] = _fetch(
                conn,
                "SELECT device_id, last_seen_at, radar_ok, boot_count, boot_at, note "
                "FROM device_health ORDER BY device_id")
    finally:
        conn.close()
    return result


def format_text(r):
    lines = []
    lines.append("事件库：%s" % r["db_path"])
    if r["notes"]:
        for n in r["notes"]:
            lines.append("  [提示] %s" % n)
    if not r["events_total"]:
        return "\n".join(lines)
    lines.append("事件总数：%d ｜ 类型：%s ｜ 状态：%s" % (
        r["events_total"],
        ", ".join("%s=%d" % kv for kv in sorted(r["events_by_type"].items())),
        ", ".join("%s=%d" % kv for kv in sorted(r["events_by_status"].items()))))
    n = r["notification"]
    lines.append("通知：事件已受理 %d/%d（%s）｜ 尝试 %d 次，成功 %d（%s）｜ 其中备用通知尝试 %d 次"
                 % (n["event_notified"], r["events_total"],
                    _pct(n["event_notify_rate"]), n["attempts"], n["attempts_ok"],
                    _pct(n["attempt_success_rate"]), n["backup_attempts"]))
    lines.append("关闭率：%s（%d/%d）｜ 无人认领率：%s（%d/%d）"
                 % (_pct(r["closure_rate"]), r["closed_events"], r["events_total"],
                    _pct(r["unclaimed_rate"]), r["unclaimed_events"], r["events_total"]))
    f = r.get("funnel") or {}
    if f.get("created"):
        lines.append("三阶段漏斗（各阶段分别记录，不互相替代）：")
        lines.append("  已创建 %d ｜ 平台已受理 %d（≠家属已读）｜ 家属已确认① %d"
                     " ｜ 已记录响应②/③ %d ｜ 家属关闭④ %d（含②/③ %d，旧流程无②/③ %d）"
                     " ｜ 系统自动关闭 %d"
                     % (f["created"], f["platform_notified"], f["family_acknowledged"],
                        f["responded"], f["closed_by_family"],
                        f["closed_by_family_with_response"],
                        f["closed_by_family_without_response_legacy"],
                        f["closed_by_system"]))
    labels = [
        ("created_to_notified", "创建→平台受理"),
        ("notified_to_ack", "受理→认领"),
        ("created_to_ack", "创建→认领"),
        ("ack_to_contact", "认领→联系老人"),
        ("ack_to_enroute", "认领→前往/其他帮助"),
        ("handled_to_close", "联系/前往→关闭"),
        ("ack_to_close", "认领→关闭"),
        ("created_to_close", "创建→关闭"),
    ]
    lines.append("响应时间（秒，仅统计有样本的步骤，不估算缺失）：")
    for key, label in labels:
        v = r["response_seconds"].get(key) or {}
        if v.get("samples"):
            lines.append("  %s：样本 %d ｜ 均值 %s ｜ 中位数 %s ｜ P50 %s ｜ P95 %s"
                         % (label, v["samples"], v["mean"], v["median"],
                            v.get("p50"), v.get("p95")))
        else:
            lines.append("  %s：无样本" % label)
    uc = r.get("unconfirmed") or {}
    if uc:
        lines.append("超时未确认（未关闭且未点①，阈值 >%ds）：%d 条 ｜ 超期 %d 条"
                     % (uc.get("overdue_seconds", UNCONFIRMED_OVERDUE_S),
                        uc.get("unconfirmed_total", 0), uc.get("overdue_total", 0)))
        for it in (uc.get("items") or [])[:5]:
            lines.append("  - %s %s 已等待 %ss（通知：%s，尝试 %d 次）%s"
                         % (it["event_id"], it["event_type"], it["waited_seconds"],
                            it["notification_status"], it["notify_attempts"],
                            " ⚠超期" if it["overdue"] else ""))
        if (uc.get("unconfirmed_total") or 0) > 5:
            lines.append("  … 共 %d 条，完整清单见 --json"
                         % uc["unconfirmed_total"])
    ci = r["checkin"]
    if ci:
        lines.append("主动确认：最近完成 %s ｜ 最近未完成 %s ｜ 连续未响应 %d 次"
                     % (ci.get("last_ok_at") or "无", ci.get("last_missed_at") or "无",
                        ci.get("missed_streak", 0)))
    m = r["messages"]
    if m["total"]:
        lines.append("家庭消息：共 %d 条 ｜ 主动确认完成推送 %d/%d 已发送"
                     % (m["total"], m["checkin_ok_sent"], m["checkin_ok_total"]))
    if r["devices"]:
        for d in r["devices"]:
            lines.append("设备 %s：最后心跳 %s ｜ 雷达%s ｜ 启动次数 %s"
                         % (d["device_id"], d["last_seen_at"] or "无",
                            "正常" if d["radar_ok"] else "无输出", d["boot_count"]))
    return "\n".join(lines)


def _pct(v):
    if v is None:
        return "无样本"
    return "%.1f%%" % (v * 100.0)


def main():
    ap = argparse.ArgumentParser(description="守护星事件与响应指标统计（只读）")
    ap.add_argument("--db", default=os.environ.get("GUARDIAN_EVENTS_DB") or DEFAULT_DB,
                    help="事件库路径（默认 data/guardian_events.db）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()
    r = collect(args.db)
    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        print(format_text(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
