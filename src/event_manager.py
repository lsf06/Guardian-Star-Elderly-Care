# -*- coding: utf-8 -*-
"""统一事件管理层（v0.4 / v1.0 第一代最小原型）。

四类事件走同一张账本：sos / checkin_missed / radar_anomaly / device_fault。
要点：
  - 事件先落 SQLite，再谈通知；重启后未关闭事件仍可查、不丢。
  - 通知状态来自实际发送结果（pending / sent / failed / retrying），
    HTTP 受理 ≠ 家属确认；家属确认（acknowledged）≠ 事件关闭。
  - 关闭事件必须有 action_taken（人工处理动作）；仅点"我已收到"不能关闭。
  - 主联系人超时未认领 -> 升级备用联系人；仍无人认领 -> 标记无人认领，不自动关闭。
"""
import os
import sqlite3
import time
import uuid
from datetime import datetime

DEFAULT_DB = os.path.join("data", "guardian_events.db")

EVENT_TYPES = ("sos", "checkin_missed", "radar_anomaly", "device_fault")
EVENT_STATUSES = ("open", "pending_ack", "acknowledged", "in_progress", "closed")
NOTIFICATION_STATUSES = ("pending", "sent", "failed", "retrying")

EVENT_TITLES = {
    "sos": "SOS 主动求助",
    "checkin_missed": "未完成主动确认",
    "radar_anomaly": "异常迹象待确认",
    "device_fault": "设备故障",
}

STATUS_TEXTS = {
    "checkin_ok": "今日已完成主动确认",
    "checkin_pending": "今日尚未完成主动确认",
    "event_open": "存在待家属核实事件",
    "device_fault": "设备当前故障，无法提供有效观测",
    "notify_failed": "通知发送失败，等待重试",
}


def _iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time()).isoformat(
        timespec="seconds")


def _new_id(ts):
    return "EV-%s-%s" % (datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S"),
                         uuid.uuid4().hex[:4].upper())


class EventManager:
    def __init__(self, db_path=None):
        self.db_path = db_path or os.environ.get("GUARDIAN_EVENTS_DB") or DEFAULT_DB
        parent = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _conn(self):
        c = sqlite3.connect(self.db_path, timeout=5)
        c.row_factory = sqlite3.Row
        return c

    def _init_db(self):
        c = self._conn()
        c.execute("PRAGMA journal_mode=WAL")
        c.execute(
            """CREATE TABLE IF NOT EXISTS events (
                   event_id TEXT PRIMARY KEY,
                   event_type TEXT NOT NULL,
                   created_at TEXT NOT NULL,
                   created_ts REAL NOT NULL,
                   device_id TEXT NOT NULL,
                   event_status TEXT NOT NULL DEFAULT 'open',
                   notification_status TEXT NOT NULL DEFAULT 'pending',
                   acknowledged_by TEXT NOT NULL DEFAULT '',
                   acknowledged_at TEXT NOT NULL DEFAULT '',
                   acknowledged_ts REAL NOT NULL DEFAULT 0,
                   action_taken TEXT NOT NULL DEFAULT '',
                   action_note TEXT NOT NULL DEFAULT '',
                   closed_at TEXT NOT NULL DEFAULT '',
                   closed_ts REAL NOT NULL DEFAULT 0,
                   detail TEXT NOT NULL DEFAULT '',
                   notify_attempts INTEGER NOT NULL DEFAULT 0,
                   last_error TEXT NOT NULL DEFAULT '',
                   escalated_to TEXT NOT NULL DEFAULT '',
                   escalated_at TEXT NOT NULL DEFAULT '',
                   escalated_ts REAL NOT NULL DEFAULT 0,
                   unclaimed INTEGER NOT NULL DEFAULT 0,
                   updated_ts REAL NOT NULL DEFAULT 0
               )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS device_state (
                   key TEXT PRIMARY KEY,
                   value TEXT NOT NULL
               )"""
        )
        c.commit()
        c.close()

    # ---- 基础 ----
    def _get(self, c, event_id):
        row = c.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()
        return dict(row) if row else None

    def get_event(self, event_id):
        c = self._conn()
        try:
            return self._get(c, event_id)
        finally:
            c.close()

    def get_state(self, key, default=""):
        c = self._conn()
        try:
            row = c.execute("SELECT value FROM device_state WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default
        finally:
            c.close()

    def set_state(self, key, value):
        c = self._conn()
        try:
            c.execute(
                "INSERT INTO device_state(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )
            c.commit()
        finally:
            c.close()

    # ---- 创建 ----
    def create_event(self, event_type, detail="", device_id="客厅设备", ts=None):
        if event_type not in EVENT_TYPES:
            raise ValueError("未知事件类型：%s" % event_type)
        now = float(ts if ts is not None else time.time())
        event_id = _new_id(now)
        c = self._conn()
        try:
            c.execute(
                "INSERT INTO events(event_id, event_type, created_at, created_ts, device_id, "
                "event_status, notification_status, detail, updated_ts) "
                "VALUES(?,?,?,?,?,'open','pending',?,?)",
                (event_id, event_type, _iso(now), now, device_id, detail, now),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    # ---- 通知状态 ----
    def mark_notify_result(self, event_id, ok, error="", ts=None):
        """记录一次实际发送结果。ok=True 只表示推送平台已受理，不等于家属确认。"""
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            ev = self._get(c, event_id)
            if ev is None:
                raise KeyError(event_id)
            if ev["event_status"] == "closed":
                return ev
            status = "sent" if ok else "failed"
            new_status = ev["event_status"]
            if ok and new_status == "open":
                new_status = "pending_ack"
            c.execute(
                "UPDATE events SET notification_status=?, notify_attempts=notify_attempts+1, "
                "last_error=?, event_status=?, updated_ts=? WHERE event_id=?",
                (status, "" if ok else str(error)[:300], new_status, now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def mark_retrying(self, event_id, ts=None):
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            c.execute(
                "UPDATE events SET notification_status='retrying', updated_ts=? "
                "WHERE event_id=? AND event_status != 'closed'",
                (now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    # ---- 家属处理流程 ----
    def acknowledge(self, event_id, by="主联系人", ts=None):
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            ev = self._get(c, event_id)
            if ev is None:
                raise KeyError(event_id)
            if ev["event_status"] == "closed":
                raise ValueError("事件已关闭")
            if ev["event_status"] in ("acknowledged", "in_progress"):
                return ev
            c.execute(
                "UPDATE events SET event_status='acknowledged', acknowledged_by=?, "
                "acknowledged_at=?, acknowledged_ts=?, updated_ts=? WHERE event_id=?",
                (by, _iso(now), now, now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def _set_action(self, event_id, action_taken, ts=None):
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            ev = self._get(c, event_id)
            if ev is None:
                raise KeyError(event_id)
            if ev["event_status"] == "closed":
                raise ValueError("事件已关闭")
            if not ev["acknowledged_by"]:
                raise ValueError("请先确认收到通知（我已收到通知）")
            c.execute(
                "UPDATE events SET event_status='in_progress', action_taken=?, updated_ts=? "
                "WHERE event_id=?",
                (action_taken, now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def start_contact(self, event_id, ts=None):
        return self._set_action(event_id, "联系老人", ts=ts)

    def start_enroute(self, event_id, ts=None):
        return self._set_action(event_id, "前往/已联系其他帮助人员", ts=ts)

    def close_event(self, event_id, action_taken, note="", ts=None):
        """关闭事件。必须已确认收到，且有非空 action_taken（人工处理动作）。"""
        action_taken = (action_taken or "").strip()
        if not action_taken:
            raise ValueError("必须填写处理动作（action_taken）才能关闭事件")
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            ev = self._get(c, event_id)
            if ev is None:
                raise KeyError(event_id)
            if ev["event_status"] == "closed":
                raise ValueError("事件已关闭")
            if not ev["acknowledged_by"]:
                raise ValueError("仅确认收到不能关闭事件，请先记录处理动作")
            c.execute(
                "UPDATE events SET event_status='closed', action_taken=?, action_note=?, "
                "closed_at=?, closed_ts=?, updated_ts=? WHERE event_id=?",
                (action_taken, (note or "").strip(), _iso(now), now, now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def system_close(self, event_id, action_taken, ts=None):
        """系统自动恢复（如雷达断流恢复）关闭设备故障事件，无需人工确认。"""
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            ev = self._get(c, event_id)
            if ev is None or ev["event_status"] == "closed":
                return ev
            c.execute(
                "UPDATE events SET event_status='closed', action_taken=?, action_note=?, "
                "closed_at=?, closed_ts=?, updated_ts=? WHERE event_id=?",
                (action_taken, "设备自动恢复", _iso(now), now, now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def resolve_device_fault(self, ts=None, device_id=None):
        now = float(ts if ts is not None else time.time())
        for ev in self.open_events():
            if ev["event_type"] == "device_fault" and (
                    device_id is None or ev["device_id"] == device_id):
                self.system_close(ev["event_id"], "设备恢复（系统自动记录）", ts=now)
                return ev["event_id"]
        return None

    # ---- 主/备联系人超时升级 ----
    def sweep_escalation(self, now=None, primary_timeout=300.0, backup_timeout=600.0):
        """检查未认领事件。返回需要执行的动作列表 [(action, event_id)]：
           action ∈ {"notify_backup", "unclaimed"}。绝不自动关闭事件。
        """
        now = float(now if now is not None else time.time())
        actions = []
        for ev in self.open_events():
            if ev["event_status"] not in ("open", "pending_ack"):
                continue
            if ev["notification_status"] != "sent":
                continue  # 通知都没发出，升级给谁也收不到
            if not ev["escalated_to"]:
                if now - ev["created_ts"] >= primary_timeout:
                    c = self._conn()
                    try:
                        c.execute(
                            "UPDATE events SET escalated_to='backup', escalated_at=?, "
                            "escalated_ts=?, updated_ts=? WHERE event_id=?",
                            (_iso(now), now, now, ev["event_id"]),
                        )
                        c.commit()
                    finally:
                        c.close()
                    actions.append(("notify_backup", ev["event_id"]))
            elif not ev["unclaimed"] and now - ev["escalated_ts"] >= backup_timeout:
                c = self._conn()
                try:
                    c.execute(
                        "UPDATE events SET unclaimed=1, updated_ts=? WHERE event_id=?",
                        (now, ev["event_id"]),
                    )
                    c.commit()
                finally:
                    c.close()
                actions.append(("unclaimed", ev["event_id"]))
        return actions

    # ---- 查询 ----
    def _rows(self, sql, args=()):
        c = self._conn()
        try:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
        finally:
            c.close()

    def open_events(self):
        return self._rows(
            "SELECT * FROM events WHERE event_status != 'closed' ORDER BY created_ts DESC")

    def list_events(self, limit=50):
        return self._rows(
            "SELECT * FROM events ORDER BY created_ts DESC LIMIT ?", (limit,))

    def pending_notifications(self):
        return self._rows(
            "SELECT * FROM events WHERE event_status != 'closed' AND "
            "notification_status IN ('pending', 'failed', 'retrying') "
            "ORDER BY created_ts ASC")

    def today_checkin_done(self, now=None):
        now = float(now if now is not None else time.time())
        return self.get_state("last_checkin_ok_date") == datetime.fromtimestamp(now).strftime("%Y-%m-%d")

    def mark_checkin_ok(self, ts=None):
        now = float(ts if ts is not None else time.time())
        date = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        self.set_state("last_checkin_ok_date", date)
        self.set_state("last_checkin_ok_at", _iso(now))

    def status_summary(self, now=None):
        """给家属端/日志用的诚实状态文案，不出现「今日平安」。"""
        now = float(now if now is not None else time.time())
        open_evs = self.open_events()
        if any(e["event_type"] == "device_fault" for e in open_evs):
            return STATUS_TEXTS["device_fault"]
        if any(e["notification_status"] in ("failed", "retrying") for e in open_evs):
            return STATUS_TEXTS["notify_failed"]
        if open_evs:
            return STATUS_TEXTS["event_open"]
        if self.today_checkin_done(now):
            return STATUS_TEXTS["checkin_ok"]
        return STATUS_TEXTS["checkin_pending"]
