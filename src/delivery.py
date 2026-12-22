# -*- coding: utf-8 -*-
"""投递状态与离线补发（第17周迁移模块：来自课程第14/15周）
解决的问题（本项目说明书 5.9 技术债）：
  - 没有离线补发队列
  - 没有"最后一次成功送达时间"
  - 补传数据没有原始时间/补传时间之分

设计口径：
  - 事件先落本地（pending），再尝试发送；发送成功才标 delivered。
  - 同一事件多次重试按 event_id 复用同一条记录，不产生重复待发行，也不重复发送。
  - 延迟 >20s 才送达的，标 recovered（补传），否则 live。
  - 每次发送尝试单独记一行 delivery_attempts（开始/结束时间、结果、错误）。
  - 没配置推送通道时**不伪装成已发送**：不落队列，只打印。
"""
import json
import os
import sqlite3
import time
from datetime import datetime

RECOVERED_DELAY_S = 20
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_DB = os.path.join(_ROOT, "data", "_delivery.db")


def _now_ts():
    return int(time.time())


def classify_delivery(original_ts, retransmit_ts, recovered_delay_s=RECOVERED_DELAY_S):
    """返回 'live' | 'recovered' | 'unknown'（与课程主服务同口径）。"""
    try:
        rt = float(retransmit_ts or 0)
        ot = float(original_ts or 0)
    except (TypeError, ValueError):
        return "unknown"
    if rt <= 0:
        return "live"
    if ot <= 0:
        return "recovered"
    return "recovered" if (rt - ot) > recovered_delay_s else "live"


class DeliveryQueue:
    """SQLite 落盘的离线补发队列。线程安全靠 sqlite 连接按调用创建。"""

    def __init__(self, db_path=None):
        self.db_path = db_path or os.environ.get("GUARDIAN_DELIVERY_DB") or DEFAULT_DB
        parent = os.path.dirname(os.path.abspath(self.db_path))
        os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _conn(self):
        c = sqlite3.connect(self.db_path, timeout=5)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA busy_timeout=5000")
        # 与事件库同口径：WAL + synchronous=FULL，异常断电不丢已提交的投递记录。
        c.execute("PRAGMA synchronous=FULL")
        return c

    def _init_db(self):
        c = self._conn()
        c.execute("PRAGMA journal_mode=WAL")
        c.execute(
            """CREATE TABLE IF NOT EXISTS delivery_events (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   kind TEXT NOT NULL,
                   text TEXT NOT NULL,
                   original_ts INTEGER NOT NULL,
                   retransmit_ts INTEGER DEFAULT 0,
                   status TEXT NOT NULL DEFAULT 'pending',
                   delivery_status TEXT DEFAULT 'live',
                   attempts INTEGER NOT NULL DEFAULT 0,
                   last_error TEXT,
                   created_at TEXT,
                   delivered_at TEXT,
                   event_id TEXT
               )"""
        )
        cols = [r["name"] for r in c.execute("PRAGMA table_info(delivery_events)").fetchall()]
        if "event_id" not in cols:
            c.execute("ALTER TABLE delivery_events ADD COLUMN event_id TEXT")
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_delivery_event_id "
            "ON delivery_events(event_id)")
        c.execute(
            """CREATE TABLE IF NOT EXISTS delivery_attempts (
                   attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                   row_id INTEGER NOT NULL,
                   event_id TEXT NOT NULL DEFAULT '',
                   started_at TEXT NOT NULL,
                   finished_at TEXT NOT NULL DEFAULT '',
                   ok INTEGER NOT NULL DEFAULT 0,
                   error TEXT NOT NULL DEFAULT ''
               )"""
        )
        c.commit()
        c.close()

    # ---- 写入 ----
    def enqueue(self, kind, text, original_ts=None, event_id=None):
        ts = int(original_ts or _now_ts())
        c = self._conn()
        try:
            if event_id:
                row = c.execute(
                    "SELECT id FROM delivery_events WHERE event_id=? ORDER BY id LIMIT 1",
                    (event_id,),
                ).fetchone()
                if row is not None:
                    return row["id"]
            cur = c.execute(
                "INSERT INTO delivery_events(kind, text, original_ts, status, "
                "delivery_status, created_at, event_id) "
                "VALUES(?,?,?,'pending','live',?,?)",
                (kind, text, ts, datetime.now().isoformat(timespec="seconds"), event_id),
            )
            ev_id = cur.lastrowid
            c.commit()
            return ev_id
        finally:
            c.close()

    def find_by_event(self, event_id):
        if not event_id:
            return None
        c = self._conn()
        try:
            row = c.execute(
                "SELECT * FROM delivery_events WHERE event_id=? ORDER BY id DESC LIMIT 1",
                (event_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            c.close()

    def begin_attempt(self, row_id, event_id=""):
        c = self._conn()
        try:
            cur = c.execute(
                "INSERT INTO delivery_attempts(row_id, event_id, started_at) VALUES(?,?,?)",
                (row_id, event_id or "", datetime.now().isoformat(timespec="seconds")),
            )
            attempt_id = cur.lastrowid
            c.commit()
            return attempt_id
        finally:
            c.close()

    def finish_attempt(self, attempt_id, ok, error=""):
        c = self._conn()
        try:
            c.execute(
                "UPDATE delivery_attempts SET finished_at=?, ok=?, error=? "
                "WHERE attempt_id=?",
                (datetime.now().isoformat(timespec="seconds"), 1 if ok else 0,
                 str(error)[:500], attempt_id),
            )
            c.commit()
        finally:
            c.close()

    def attempts_for_event(self, event_id):
        c = self._conn()
        try:
            rows = c.execute(
                "SELECT * FROM delivery_attempts WHERE event_id=? ORDER BY attempt_id",
                (event_id,),
            ).fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()

    def mark_sent(self, ev_id, sent_ts=None):
        ts = int(sent_ts or _now_ts())
        c = self._conn()
        row = c.execute("SELECT original_ts FROM delivery_events WHERE id=?", (ev_id,)).fetchone()
        if row is None:
            c.close()
            return None
        delivery_status = classify_delivery(row["original_ts"], ts)
        c.execute(
            "UPDATE delivery_events SET status='delivered', retransmit_ts=?, delivery_status=?, "
            "delivered_at=?, last_error=NULL WHERE id=?",
            (ts, delivery_status, datetime.now().isoformat(timespec="seconds"), ev_id),
        )
        c.commit()
        c.close()
        return delivery_status

    def mark_failed(self, ev_id, error):
        c = self._conn()
        c.execute(
            "UPDATE delivery_events SET attempts=attempts+1, last_error=? WHERE id=?",
            (str(error)[:500], ev_id),
        )
        c.commit()
        c.close()

    # ---- 查询 ----
    def pending(self, limit=50):
        c = self._conn()
        rows = c.execute(
            "SELECT * FROM delivery_events WHERE status='pending' ORDER BY id ASC LIMIT ?",
            (limit,),
        ).fetchall()
        c.close()
        return [dict(r) for r in rows]

    def pending_count(self):
        c = self._conn()
        n = c.execute("SELECT COUNT(*) FROM delivery_events WHERE status='pending'").fetchone()[0]
        c.close()
        return n

    def last_success(self):
        c = self._conn()
        row = c.execute(
            "SELECT delivered_at FROM delivery_events WHERE status='delivered' "
            "ORDER BY retransmit_ts DESC LIMIT 1"
        ).fetchone()
        c.close()
        return row["delivered_at"] if row else None

    def dual_state(self):
        pending = self.pending_count()
        c = self._conn()
        delivered = c.execute("SELECT COUNT(*) FROM delivery_events WHERE status='delivered'").fetchone()[0]
        recovered = c.execute(
            "SELECT COUNT(*) FROM delivery_events WHERE status='delivered' AND delivery_status='recovered'"
        ).fetchone()[0]
        c.close()
        return {
            "pending": pending,
            "delivered": delivered,
            "recovered": recovered,
            "last_success_at": self.last_success(),
            "text": (
                ("本地已保存 %d 条待发送（远端尚未接收）" % pending) if pending else "本地无待发送（均已送达）"
            ) + "；已送达 %d 条（其中补传 %d 条）；上次成功送达：%s" % (
                delivered, recovered, self.last_success() or "无"),
        }

    # ---- 重试 ----
    def flush(self, sender, limit=10):
        """按入队顺序重试 pending。sender(event_dict) -> bool。返回 (sent, failed, remaining)。"""
        sent = failed = 0
        for ev in self.pending(limit=limit):
            ok = False
            try:
                ok = bool(sender(ev))
            except Exception as e:  # noqa: BLE001
                self.mark_failed(ev["id"], e)
            if ok:
                self.mark_sent(ev["id"])
                sent += 1
            else:
                self.mark_failed(ev["id"], "sender returned False")
                failed += 1
        return sent, failed, self.pending_count()


_QUEUE = None


def get_queue():
    global _QUEUE
    if _QUEUE is None:
        _QUEUE = DeliveryQueue()
    return _QUEUE


def status_text():
    return get_queue().dual_state()["text"]


if __name__ == "__main__":
    import sys

    if "--status" in sys.argv:
        print(json.dumps(get_queue().dual_state(), ensure_ascii=False, indent=2))
    else:
        print(status_text())
