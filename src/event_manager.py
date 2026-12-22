# -*- coding: utf-8 -*-
"""统一事件管理层（v0.4 / v1.0 第一代最小原型）。

四类事件走同一张账本：sos / checkin_missed / radar_anomaly / device_fault。
要点：
  - 事件先落 SQLite，再谈通知；重启后未关闭事件仍可查、不丢。
  - 通知状态来自实际发送结果（pending / sent / failed / retrying），
    HTTP 受理 ≠ 家属确认；家属确认（acknowledged）≠ 事件关闭。
  - 关闭事件必须有 action_taken（人工处理动作）和非空 action_note（处理结果说明）；
    仅点"我已收到"不能关闭，只点②/③未填结果说明也不能关闭。
  - 主联系人超时未认领 -> 升级备用联系人；仍无人认领 -> 标记无人认领，不自动关闭。
"""
import os
import sqlite3
import time
import uuid
from datetime import datetime

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(_ROOT, "data", "guardian_events.db")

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
    "device_offline": "设备心跳超时：设备可能断电或断网，无法提供有效观测",
    "notify_failed": "通知发送失败，等待重试",
}


def _iso(ts=None):
    return datetime.fromtimestamp(ts if ts is not None else time.time()).isoformat(
        timespec="seconds")


def _new_id(ts):
    return "EV-%s-%s" % (datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S"),
                         uuid.uuid4().hex[:6].upper())


class EventManager:
    def __init__(self, db_path=None):
        self.db_path = db_path or os.environ.get("GUARDIAN_EVENTS_DB") or DEFAULT_DB
        parent = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _conn(self):
        c = sqlite3.connect(self.db_path, timeout=5)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=5000")
        # 断电/整机掉电耐久：WAL 已在 _init_db 设为库级持久属性；
        # synchronous=FULL 让每次 commit 都同步落盘，避免异常断电丢最近一条事件/状态。
        c.execute("PRAGMA synchronous=FULL")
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
                   updated_ts REAL NOT NULL DEFAULT 0,
                   notified_at TEXT NOT NULL DEFAULT '',
                   notified_ts REAL NOT NULL DEFAULT 0,
                   contacted_at TEXT NOT NULL DEFAULT '',
                   contacted_ts REAL NOT NULL DEFAULT 0,
                   enroute_at TEXT NOT NULL DEFAULT '',
                   enroute_ts REAL NOT NULL DEFAULT 0,
                   unclaimed_at TEXT NOT NULL DEFAULT '',
                   unclaimed_ts REAL NOT NULL DEFAULT 0,
                   closed_by TEXT NOT NULL DEFAULT ''
               )"""
        )
        self._ensure_columns(c, "events", {
            "notified_at": "TEXT NOT NULL DEFAULT ''",
            "notified_ts": "REAL NOT NULL DEFAULT 0",
            "contacted_at": "TEXT NOT NULL DEFAULT ''",
            "contacted_ts": "REAL NOT NULL DEFAULT 0",
            "enroute_at": "TEXT NOT NULL DEFAULT ''",
            "enroute_ts": "REAL NOT NULL DEFAULT 0",
            "unclaimed_at": "TEXT NOT NULL DEFAULT ''",
            "unclaimed_ts": "REAL NOT NULL DEFAULT 0",
            "closed_by": "TEXT NOT NULL DEFAULT ''",
        })
        c.execute(
            """CREATE TABLE IF NOT EXISTS device_state (
                   key TEXT PRIMARY KEY,
                   value TEXT NOT NULL
               )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS notify_log (
                   attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                   event_id TEXT NOT NULL,
                   to_backup INTEGER NOT NULL DEFAULT 0,
                   ts REAL NOT NULL,
                   ok INTEGER NOT NULL DEFAULT 0,
                   error TEXT NOT NULL DEFAULT ''
               )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS device_health (
                   device_id TEXT PRIMARY KEY,
                   last_seen_ts REAL NOT NULL DEFAULT 0,
                   last_seen_at TEXT NOT NULL DEFAULT '',
                   boot_at REAL NOT NULL DEFAULT 0,
                   boot_count INTEGER NOT NULL DEFAULT 0,
                   radar_ok INTEGER NOT NULL DEFAULT 1,
                   note TEXT NOT NULL DEFAULT '',
                   updated_ts REAL NOT NULL DEFAULT 0
               )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS family_messages (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   msg_key TEXT NOT NULL UNIQUE,
                   kind TEXT NOT NULL,
                   text TEXT NOT NULL,
                   created_ts REAL NOT NULL,
                   created_at TEXT NOT NULL,
                   status TEXT NOT NULL DEFAULT 'pending',
                   attempts INTEGER NOT NULL DEFAULT 0,
                   last_error TEXT NOT NULL DEFAULT '',
                   notified_ts REAL NOT NULL DEFAULT 0,
                   notified_at TEXT NOT NULL DEFAULT '',
                   updated_ts REAL NOT NULL DEFAULT 0
               )"""
        )
        c.commit()
        c.close()

    @staticmethod
    def _ensure_columns(c, table, columns):
        have = {r["name"] for r in c.execute("PRAGMA table_info(%s)" % table).fetchall()}
        for name, decl in columns.items():
            if name not in have:
                c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, decl))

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
        c = self._conn()
        try:
            for _ in range(5):
                event_id = _new_id(now)
                try:
                    c.execute(
                        "INSERT INTO events(event_id, event_type, created_at, created_ts, device_id, "
                        "event_status, notification_status, detail, updated_ts) "
                        "VALUES(?,?,?,?,?,'open','pending',?,?)",
                        (event_id, event_type, _iso(now), now, device_id, detail, now),
                    )
                    c.commit()
                    return self._get(c, event_id)
                except sqlite3.IntegrityError:
                    continue
            raise RuntimeError("无法生成唯一 event_id")
        finally:
            c.close()

    # ---- 通知状态 ----
    def mark_notify_result(self, event_id, ok, error="", ts=None, to_backup=False):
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
            notified_ts = ev["notified_ts"]
            notified_at = ev["notified_at"]
            if ok and not notified_ts:
                notified_ts = now
                notified_at = _iso(now)
            c.execute(
                "UPDATE events SET notification_status=?, notify_attempts=notify_attempts+1, "
                "last_error=?, event_status=?, updated_ts=?, notified_ts=?, notified_at=? "
                "WHERE event_id=?",
                (status, "" if ok else str(error)[:300], new_status, now,
                 notified_ts, notified_at, event_id),
            )
            c.execute(
                "INSERT INTO notify_log(event_id, to_backup, ts, ok, error) "
                "VALUES(?,?,?,?,?)",
                (event_id, 1 if to_backup else 0,
                 now, 1 if ok else 0, "" if ok else str(error)[:300]),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def notify_log(self, event_id=None, limit=100):
        if event_id:
            return self._rows(
                "SELECT * FROM notify_log WHERE event_id=? ORDER BY attempt_id",
                (event_id,))
        return self._rows(
            "SELECT * FROM notify_log ORDER BY attempt_id DESC LIMIT ?", (limit,))

    def log_notify_attempt(self, event_id, ok, error="", to_backup=False, ts=None):
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            c.execute(
                "INSERT INTO notify_log(event_id, to_backup, ts, ok, error) "
                "VALUES(?,?,?,?,?)",
                (event_id, 1 if to_backup else 0, now, 1 if ok else 0,
                 "" if ok else str(error)[:300]),
            )
            c.commit()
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

    def _set_action(self, event_id, action_taken, ts=None, stamp_field=None):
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
            if stamp_field:
                c.execute(
                    "UPDATE events SET event_status='in_progress', action_taken=?, "
                    "%s_at=?, %s_ts=?, updated_ts=? WHERE event_id=?" % (stamp_field, stamp_field),
                    (action_taken, _iso(now), now, now, event_id),
                )
            else:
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
        return self._set_action(event_id, "联系老人", ts=ts, stamp_field="contacted")

    def start_enroute(self, event_id, ts=None):
        return self._set_action(event_id, "前往/已联系其他帮助人员", ts=ts,
                                stamp_field="enroute")

    def close_event(self, event_id, action_taken, note="", ts=None, closed_by=""):
        """关闭事件。三阶段分别留痕：①已认领(acknowledged) → ②联系老人或③前往/其他帮助 → ④关闭。
        必须已确认收到、已记录②或③的响应动作、且有非空 action_taken 与非空 note
        （处理结果说明）才能关闭。"""
        action_taken = (action_taken or "").strip()
        if not action_taken:
            raise ValueError("必须填写处理动作（action_taken）才能关闭事件")
        note = (note or "").strip()
        if not note:
            raise ValueError("必须填写处理结果说明（note，例如：老人已接电话，表示安好）才能关闭事件")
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
            if not (ev.get("contacted_ts") or ev.get("enroute_ts")):
                raise ValueError(
                    "请先点②我正在联系老人或③前往/已联系其他帮助人员，再关闭事件"
                    "（不能把「已收到通知」直接当成已处理）")
            c.execute(
                "UPDATE events SET event_status='closed', action_taken=?, action_note=?, "
                "closed_at=?, closed_ts=?, closed_by=?, updated_ts=? WHERE event_id=?",
                (action_taken, note, _iso(now), now,
                 (closed_by or "").strip(), now, event_id),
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
                "closed_at=?, closed_ts=?, closed_by='system', updated_ts=? WHERE event_id=?",
                (action_taken, "设备自动恢复", _iso(now), now, now, event_id),
            )
            c.commit()
            return self._get(c, event_id)
        finally:
            c.close()

    def resolve_device_fault(self, ts=None, device_id=None):
        """恢复后关闭所有匹配的未关闭 device_fault 事件，返回首个关闭的 event_id。"""
        now = float(ts if ts is not None else time.time())
        closed_ids = []
        for ev in self.open_events():
            if ev["event_type"] == "device_fault" and (
                    device_id is None or ev["device_id"] == device_id):
                self.system_close(ev["event_id"], "设备恢复（系统自动记录）", ts=now)
                closed_ids.append(ev["event_id"])
        return closed_ids[0] if closed_ids else None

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
                base_ts = ev["notified_ts"] or ev["created_ts"]
                if now - base_ts >= primary_timeout:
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
                        "UPDATE events SET unclaimed=1, unclaimed_at=?, unclaimed_ts=?, "
                        "updated_ts=? WHERE event_id=?",
                        (_iso(now), now, now, ev["event_id"]),
                    )
                    c.commit()
                finally:
                    c.close()
                actions.append(("unclaimed", ev["event_id"]))
        return actions

    # ---- 家庭消息账本（主动确认完成等非事件类通知） ----
    def queue_message(self, kind, text, msg_key, ts=None):
        """把非事件类家属消息入账（pending）。同一 msg_key 只入一条，重复入账返回原记录。"""
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            row = c.execute("SELECT * FROM family_messages WHERE msg_key=?",
                            (msg_key,)).fetchone()
            if row is not None:
                return dict(row)
            cur = c.execute(
                "INSERT INTO family_messages(msg_key, kind, text, created_ts, created_at, "
                "status, updated_ts) VALUES(?,?,?,?,?,'pending',?)",
                (msg_key, kind, text, now, _iso(now), now),
            )
            c.commit()
            return dict(c.execute("SELECT * FROM family_messages WHERE id=?",
                                  (cur.lastrowid,)).fetchone())
        finally:
            c.close()

    def queue_checkin_ok(self, text, ts=None):
        now = float(ts if ts is not None else time.time())
        return self.queue_message("checkin_ok", text,
                                  "checkin_ok:" + _iso(now), ts=now)

    def get_message(self, msg_id):
        c = self._conn()
        try:
            row = c.execute("SELECT * FROM family_messages WHERE id=?", (msg_id,)).fetchone()
            return dict(row) if row else None
        finally:
            c.close()

    def mark_message_result(self, msg_id, ok, error="", ts=None):
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            row = c.execute("SELECT * FROM family_messages WHERE id=?",
                            (msg_id,)).fetchone()
            if row is None:
                raise KeyError(msg_id)
            status = "sent" if ok else "failed"
            notified_ts = row["notified_ts"]
            notified_at = row["notified_at"]
            if ok and not notified_ts:
                notified_ts = now
                notified_at = _iso(now)
            c.execute(
                "UPDATE family_messages SET status=?, attempts=attempts+1, last_error=?, "
                "notified_ts=?, notified_at=?, updated_ts=? WHERE id=?",
                (status, "" if ok else str(error)[:300],
                 notified_ts, notified_at, now, msg_id),
            )
            c.commit()
            return dict(c.execute("SELECT * FROM family_messages WHERE id=?",
                                  (msg_id,)).fetchone())
        finally:
            c.close()

    def pending_messages(self, limit=50):
        return self._rows(
            "SELECT * FROM family_messages WHERE status IN ('pending','failed') "
            "ORDER BY id ASC LIMIT ?", (limit,))

    def recent_messages(self, limit=10):
        return self._rows(
            "SELECT * FROM family_messages ORDER BY id DESC LIMIT ?", (limit,))

    def latest_message(self, kind=None):
        if kind:
            rows = self._rows(
                "SELECT * FROM family_messages WHERE kind=? ORDER BY id DESC LIMIT 1",
                (kind,))
        else:
            rows = self._rows("SELECT * FROM family_messages ORDER BY id DESC LIMIT 1")
        return rows[0] if rows else None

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
        self.set_state("checkin_missed_streak", "0")

    def record_checkin_missed(self, ts=None):
        """记录一次未完成主动确认，返回连续未响应次数。"""
        now = float(ts if ts is not None else time.time())
        date = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        try:
            streak = int(self.get_state("checkin_missed_streak", "0") or "0")
        except ValueError:
            streak = 0
        streak += 1
        self.set_state("checkin_missed_streak", str(streak))
        self.set_state("last_checkin_missed_date", date)
        self.set_state("last_checkin_missed_at", _iso(now))
        return streak

    def checkin_summary(self, now=None):
        now = float(now if now is not None else time.time())
        try:
            streak = int(self.get_state("checkin_missed_streak", "0") or "0")
        except ValueError:
            streak = 0
        return {
            "today_done": self.today_checkin_done(now),
            "last_ok_date": self.get_state("last_checkin_ok_date", ""),
            "last_ok_at": self.get_state("last_checkin_ok_at", ""),
            "last_missed_date": self.get_state("last_checkin_missed_date", ""),
            "last_missed_at": self.get_state("last_checkin_missed_at", ""),
            "missed_streak": streak,
        }

    # ---- 设备健康 / 启动记录 ----
    def record_boot(self, ts=None, device_id=None):
        now = float(ts if ts is not None else time.time())
        try:
            count = int(self.get_state("boot_count", "0") or "0")
        except ValueError:
            count = 0
        count += 1
        self.set_state("boot_count", str(count))
        self.set_state("last_boot_ts", str(now))
        self.set_state("last_boot_at", _iso(now))
        if device_id:
            self.record_heartbeat(device_id, ts=now, boot_at=now, boot_count=count)
        return {"boot_count": count, "boot_at": _iso(now), "boot_ts": now}

    def record_heartbeat(self, device_id="客厅设备", ts=None, radar_ok=True,
                         note="", boot_at=None, boot_count=None):
        now = float(ts if ts is not None else time.time())
        c = self._conn()
        try:
            row = c.execute("SELECT * FROM device_health WHERE device_id=?",
                            (device_id,)).fetchone()
            if row is None:
                c.execute(
                    "INSERT INTO device_health(device_id, last_seen_ts, last_seen_at, "
                    "boot_at, boot_count, radar_ok, note, updated_ts) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (device_id, now, _iso(now), float(boot_at or 0),
                     int(boot_count or 0), 1 if radar_ok else 0,
                     str(note)[:200], now),
                )
            else:
                c.execute(
                    "UPDATE device_health SET last_seen_ts=?, last_seen_at=?, radar_ok=?, "
                    "note=?, updated_ts=?, boot_at=COALESCE(?, boot_at), "
                    "boot_count=COALESCE(?, boot_count) WHERE device_id=?",
                    (now, _iso(now), 1 if radar_ok else 0, str(note)[:200], now,
                     boot_at, boot_count, device_id),
                )
            c.commit()
            row = c.execute("SELECT * FROM device_health WHERE device_id=?",
                            (device_id,)).fetchone()
            return self._health_view(dict(row), now)
        finally:
            c.close()

    @staticmethod
    def _health_view(d, now, timeout=90.0):
        last = d.get("last_seen_ts") or 0
        age = max(0.0, now - last) if last else 0.0
        online = bool(last) and age <= timeout
        d["age_s"] = round(age, 1)
        d["online"] = online
        d["status"] = "online" if online else "offline"
        return d

    def device_health(self, device_id="客厅设备", now=None, timeout=90.0):
        now = float(now if now is not None else time.time())
        c = self._conn()
        try:
            row = c.execute("SELECT * FROM device_health WHERE device_id=?",
                            (device_id,)).fetchone()
            return self._health_view(dict(row), now, timeout) if row else None
        finally:
            c.close()

    def list_device_health(self, now=None, timeout=90.0):
        now = float(now if now is not None else time.time())
        rows = self._rows("SELECT * FROM device_health ORDER BY device_id")
        return [self._health_view(r, now, timeout) for r in rows]

    @staticmethod
    def response_times(ev):
        """事件各步骤耗时（秒）；缺失步骤返回 None，不估算。"""
        def delta(a, b):
            if not a or not b:
                return None
            return round(float(b) - float(a), 1)

        created = ev.get("created_ts") or 0
        notified = ev.get("notified_ts") or 0
        ack = ev.get("acknowledged_ts") or 0
        contacted = ev.get("contacted_ts") or 0
        enroute = ev.get("enroute_ts") or 0
        handled = contacted or enroute
        closed = ev.get("closed_ts") or 0
        return {
            "created_to_notified": delta(created, notified),
            "notified_to_ack": delta(notified, ack),
            "created_to_ack": delta(created, ack),
            "ack_to_contact": delta(ack, contacted),
            "ack_to_enroute": delta(ack, enroute),
            "ack_to_close": delta(ack, closed),
            "handled_to_close": delta(handled, closed),
            "created_to_close": delta(created, closed),
        }

    def status_summary(self, now=None, device_timeout=90.0):
        """给家属端/日志用的诚实状态文案，不出现「今日平安」。"""
        now = float(now if now is not None else time.time())
        open_evs = self.open_events()
        if any(e["event_type"] == "device_fault" for e in open_evs):
            return STATUS_TEXTS["device_fault"]
        if any(e["notification_status"] in ("failed", "retrying") for e in open_evs):
            return STATUS_TEXTS["notify_failed"]
        if open_evs:
            return STATUS_TEXTS["event_open"]
        devices = self.list_device_health(now=now, timeout=device_timeout)
        if devices and any(not d["online"] for d in devices):
            return STATUS_TEXTS["device_offline"]
        if self.today_checkin_done(now):
            return STATUS_TEXTS["checkin_ok"]
        return STATUS_TEXTS["checkin_pending"]
