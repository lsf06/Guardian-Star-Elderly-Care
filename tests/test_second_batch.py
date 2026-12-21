# -*- coding: utf-8 -*-
"""第二批整改软件测试：响应时间/通知日志/设备心跳/主动确认体验/雷达解耦/家属端安全。

不依赖硬件与真实推送；HTTP 与心跳都用本地模拟。
"""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SRC, "src"))

import event_manager   # noqa: E402
import family_center   # noqa: E402
import health          # noqa: E402
import install_check   # noqa: E402
import notifier        # noqa: E402
from guardian import Config, Guardian  # noqa: E402


class LedgerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guardian_b2_")
        self.db = os.path.join(self.tmp, "events.db")
        self.em = event_manager.EventManager(self.db)

    def test_response_timestamps_and_times(self):
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        ev = self.em.mark_notify_result(eid, True, ts=1001.0)
        self.assertEqual(ev["notified_ts"], 1001.0)
        self.assertTrue(ev["notified_at"])
        ev = self.em.acknowledge(eid, by="主联系人", ts=1010.0)
        ev = self.em.start_contact(eid, ts=1020.0)
        self.assertEqual(ev["contacted_ts"], 1020.0)
        self.assertTrue(ev["contacted_at"])
        ev = self.em.start_enroute(eid, ts=1030.0)
        self.assertEqual(ev["enroute_ts"], 1030.0)
        self.assertTrue(ev["enroute_at"])
        ev = self.em.close_event(eid, "前往查看", note="老人安好", ts=1060.0,
                                 closed_by="主联系人")
        self.assertEqual(ev["closed_by"], "主联系人")
        rt = event_manager.EventManager.response_times(ev)
        self.assertEqual(rt["created_to_notified"], 1.0)
        self.assertEqual(rt["notified_to_ack"], 9.0)
        self.assertEqual(rt["ack_to_contact"], 10.0)
        self.assertEqual(rt["ack_to_enroute"], 20.0)
        self.assertEqual(rt["ack_to_close"], 50.0)
        self.assertEqual(rt["created_to_close"], 60.0)

    def test_notify_log_records_backup_flag(self):
        calls = []

        def sender(text, event_id=None):
            calls.append(event_id)
            return len(calls) >= 2

        nt = notifier.EventNotifier(self.em, sender=sender)
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        ok, _ = nt.send(eid, ts=1001.0)
        self.assertFalse(ok)
        ok, _ = nt.send(eid, to_backup=True, ts=1002.0)
        self.assertTrue(ok)
        self.assertEqual(calls, [eid, eid + "#backup"])
        log = self.em.notify_log(event_id=eid)
        self.assertEqual(len(log), 2)
        self.assertEqual([r["ok"] for r in log], [0, 1])
        self.assertEqual([r["to_backup"] for r in log], [0, 1])
        # 首个成功受理时间才写 notified_ts，后续重试不覆盖
        self.assertEqual(self.em.get_event(eid)["notified_ts"], 1002.0)

    def test_checkin_streak_and_summary(self):
        t0 = 1000.0
        self.assertEqual(self.em.record_checkin_missed(t0), 1)
        self.assertEqual(self.em.record_checkin_missed(t0 + 3600), 2)
        s = self.em.checkin_summary(now=t0 + 3700)
        self.assertEqual(s["missed_streak"], 2)
        self.assertFalse(s["today_done"])
        self.assertTrue(s["last_missed_at"])
        self.em.mark_checkin_ok(t0 + 4000)
        s = self.em.checkin_summary(now=t0 + 4100)
        self.assertEqual(s["missed_streak"], 0)
        self.assertTrue(s["last_ok_at"])

    def test_heartbeat_online_offline_and_status(self):
        self.em.record_heartbeat("客厅设备", ts=1000.0, radar_ok=True, note="ok")
        h = self.em.device_health("客厅设备", now=1010.0, timeout=90.0)
        self.assertTrue(h["online"])
        self.assertEqual(h["status"], "online")
        self.assertEqual(h["age_s"], 10.0)
        h = self.em.device_health("客厅设备", now=1200.0, timeout=90.0)
        self.assertFalse(h["online"])
        self.assertEqual(h["status"], "offline")
        self.assertEqual(self.em.status_summary(now=1200.0, device_timeout=90.0),
                         event_manager.STATUS_TEXTS["device_offline"])

    def test_record_boot_increments_and_updates_health(self):
        b1 = self.em.record_boot(1000.0, device_id="客厅设备")
        b2 = self.em.record_boot(2000.0, device_id="客厅设备")
        self.assertEqual(b1["boot_count"], 1)
        self.assertEqual(b2["boot_count"], 2)
        h = self.em.device_health("客厅设备", now=2001.0)
        self.assertEqual(h["boot_count"], 2)
        self.assertEqual(h["boot_at"], 2000.0)
        self.assertEqual(self.em.get_state("boot_count"), "2")

    def test_old_db_schema_migrates(self):
        old = os.path.join(self.tmp, "old.db")
        c = sqlite3.connect(old)
        c.execute(
            """CREATE TABLE events (
                   event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL,
                   created_at TEXT NOT NULL, created_ts REAL NOT NULL,
                   device_id TEXT NOT NULL, event_status TEXT NOT NULL DEFAULT 'open',
                   notification_status TEXT NOT NULL DEFAULT 'pending',
                   acknowledged_by TEXT NOT NULL DEFAULT '',
                   acknowledged_at TEXT NOT NULL DEFAULT '',
                   acknowledged_ts REAL NOT NULL DEFAULT 0,
                   action_taken TEXT NOT NULL DEFAULT '',
                   action_note TEXT NOT NULL DEFAULT '',
                   closed_at TEXT NOT NULL DEFAULT '', closed_ts REAL NOT NULL DEFAULT 0,
                   detail TEXT NOT NULL DEFAULT '',
                   notify_attempts INTEGER NOT NULL DEFAULT 0,
                   last_error TEXT NOT NULL DEFAULT '',
                   escalated_to TEXT NOT NULL DEFAULT '',
                   escalated_at TEXT NOT NULL DEFAULT '',
                   escalated_ts REAL NOT NULL DEFAULT 0,
                   unclaimed INTEGER NOT NULL DEFAULT 0,
                   updated_ts REAL NOT NULL DEFAULT 0
               )""")
        c.commit()
        c.close()
        em2 = event_manager.EventManager(old)
        ev = em2.create_event("sos", ts=1000.0)
        self.assertIn("notified_ts", ev)
        self.assertIn("closed_by", ev)
        em2.mark_notify_result(ev["event_id"], True, ts=1001.0)
        self.assertEqual(em2.get_event(ev["event_id"])["notified_ts"], 1001.0)


class CheckinExperienceTest(unittest.TestCase):
    def test_paused_skips_scheduled_checkin(self):
        cfg = Config(silence=20, answer_window=8, suppress_short=20,
                     checkin_times="9:00", checkin_paused=True)
        g = Guardian(cfg, t0=0.0)
        kinds = []
        for minute in range(8 * 60 + 58, 9 * 60 + 4):
            for k, _ in g.update(float(minute * 60), seen=True,
                                 now_tod=float(minute * 60)):
                kinds.append(k)
        self.assertNotIn("checkin", kinds)
        self.assertEqual(g.counts["checkin"], 0)

    def test_checkin_grace_expires_pending_due(self):
        cfg = Config(silence=10000, answer_window=8, suppress_short=20,
                     checkin_times="9:00", checkin_grace=60)
        g = Guardian(cfg, t0=0.0)
        t = 8 * 60 * 60.0
        g.update(t, seen=True, now_tod=t)          # 先武装
        g.suppress_until = t + 10000               # 模拟正在冷却/忙碌，暂不能点名
        t += 1.0
        g.update(t, seen=False, now_tod=9 * 60 * 60.0)
        t += 1.0
        g.update(t, seen=False, now_tod=9 * 60 * 60.0 + 1)   # 跨过 9:00，但暂不能点名
        self.assertTrue(g.checkin_due)
        kinds = []
        t += 120.0
        for k, _ in g.update(t, seen=False, now_tod=9 * 60 * 60.0 + 120):
            kinds.append(k)
        self.assertFalse(g.checkin_due)
        self.assertNotIn("checkin", kinds)

    def test_radar_fault_still_runs_checkin_and_green_key_confirms(self):
        cfg = Config(silence=20, answer_window=8, second_ask_after=4,
                     suppress_short=20, heartbeat=5, checkin_times="9:00")
        g = Guardian(cfg, t0=0.0)
        log = []
        for minute in range(8 * 60 + 58, 9 * 60 + 4):
            pressed = (minute == 9 * 60 + 2)
            for k, text in g.update(float(minute * 60), seen=False,
                                    frame_ok=False, pressed=pressed,
                                    now_tod=float(minute * 60)):
                log.append((minute, k, text))
        kinds = [k for _, k, _ in log]
        self.assertEqual(g.mode, "FAULT")
        self.assertIn("fault", kinds)
        self.assertIn("checkin", kinds)
        self.assertIn("checkin_ok", kinds)
        self.assertIn("resolved", kinds)
        self.assertNotIn("escalate", kinds)
        ok_text = [t for _, k, t in log if k == "checkin_ok"][0]
        self.assertIn("今日已完成主动确认", ok_text)

    def test_radar_fault_unanswered_checkin_escalates(self):
        cfg = Config(silence=20, answer_window=8, second_ask_after=4,
                     suppress_short=20, heartbeat=5, checkin_times="9:00")
        g = Guardian(cfg, t0=0.0)
        log = []
        for minute in range(8 * 60 + 58, 9 * 60 + 4):
            for k, text in g.update(float(minute * 60), seen=False,
                                    frame_ok=False, now_tod=float(minute * 60)):
                log.append((minute, k, text))
        esc = [t for _, k, t in log if k == "escalate"]
        self.assertTrue(esc)
        self.assertIn("今日尚未完成主动确认", esc[0])

    def test_radar_fault_green_key_counts_as_checkin_without_prompt(self):
        cfg = Config(silence=20, heartbeat=5, suppress_short=20)
        g = Guardian(cfg, t0=0.0)
        log = []
        for t in range(1, 10):
            for k, _ in g.update(float(t), seen=False, frame_ok=False):
                log.append(k)
        self.assertEqual(g.mode, "FAULT")
        for k, _ in g.update(10.0, seen=False, frame_ok=False, pressed=True):
            log.append(k)
        self.assertIn("checkin_ok", log)

    def test_green_key_on_checkin_due_does_not_emit_chat(self):
        cfg = Config(silence=20, answer_window=8, suppress_short=20,
                     checkin_times="9:00")
        g = Guardian(cfg, t0=0.0)
        t = 8 * 60 * 60.0
        g.update(t, seen=True, now_tod=t)
        t += 1.0
        g.update(t, seen=True, now_tod=9 * 60 * 60.0)
        kinds = []
        for k, _ in g.update(t + 1, seen=True, pressed=True,
                             now_tod=9 * 60 * 60.0 + 1):
            kinds.append(k)
        self.assertIn("checkin_ok", kinds)
        self.assertNotIn("chat", kinds)
        self.assertFalse(g.checkin_due)


class FamilyCenterSecondBatchTest(unittest.TestCase):
    TOKEN = "primary-token"
    BACKUP = "backup-token"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guardian_web2_")
        self.em = event_manager.EventManager(os.path.join(self.tmp, "events.db"))
        self.srv = family_center.make_server(
            self.em, "127.0.0.1", 0, self.TOKEN, backup_token=self.BACKUP)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.port

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def _req(self, path, body=None, token=TOKEN):
        url = self.base + path
        data = None
        headers = {"X-Guardian-Token": token}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers,
                                     method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8"))

    def test_state_has_device_health_checkin_and_times(self):
        self.em.record_boot(time.time(), device_id="客厅设备")
        ev = self.em.create_event("sos", ts=time.time())
        self.em.mark_notify_result(ev["event_id"], True)
        code, data = self._req("/api/state")
        self.assertEqual(code, 200)
        self.assertEqual(data["role"], "primary")
        self.assertIn("devices", data)
        self.assertEqual(data["devices"][0]["device_id"], "客厅设备")
        self.assertTrue(data["devices"][0]["online"])
        self.assertIn("checkin", data)
        self.assertIn("missed_streak", data["checkin"])
        self.assertGreaterEqual(data["boot"]["boot_count"], 1)
        self.assertIn("response_times", data["events"][0])
        self.assertIn("created_to_notified", data["events"][0]["response_times"])

    def test_heartbeat_endpoint_and_offline_status(self):
        code, data = self._req("/api/heartbeat",
                               {"device_id": "客厅设备", "radar_ok": True,
                                "note": "test"}, token=self.TOKEN)
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data["device"]["online"])
        code, data = self._req("/api/heartbeat",
                               {"device_id": "x"}, token="wrong")
        self.assertEqual(code, 401)
        # 心跳过期 -> 设备离线状态
        now = time.time()
        self.em.record_heartbeat("客厅设备", ts=now - 500, radar_ok=False)
        code, data = self._req("/api/state")
        self.assertEqual(data["status_text"], event_manager.STATUS_TEXTS["device_offline"])
        self.assertFalse(data["devices"][0]["online"])

    def test_backup_token_cannot_claim_primary_identity(self):
        ev = self.em.create_event("sos", ts=time.time())
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True)
        code, data = self._req("/api/events/%s/ack" % eid,
                               {"role": "primary"}, token=self.BACKUP)
        self.assertEqual(code, 200)
        self.assertEqual(data["event"]["acknowledged_by"], "备用联系人")
        # 三阶段：先记录响应动作②，再关闭④
        code, data = self._req("/api/events/%s/contact" % eid, {}, token=self.BACKUP)
        self.assertEqual(code, 200)
        code, data = self._req("/api/events/%s/close" % eid,
                               {"action_taken": "联系老人", "note": "已确认"},
                               token=self.BACKUP)
        self.assertEqual(code, 200)
        self.assertEqual(data["event"]["closed_by"], "备用联系人")

    def test_backup_token_role_in_state(self):
        code, data = self._req("/api/state", token=self.BACKUP)
        self.assertEqual(code, 200)
        self.assertEqual(data["role"], "backup")
        code, data = self._req("/api/state", token="wrong")
        self.assertEqual(code, 401)

    def test_validate_bind_requires_token_for_lan(self):
        self.assertTrue(family_center.validate_bind("0.0.0.0", ""))
        self.assertTrue(family_center.validate_bind("0.0.0.0", "", ""))
        self.assertEqual(family_center.validate_bind("0.0.0.0", "tok"), "")
        self.assertEqual(family_center.validate_bind("127.0.0.1", ""), "")

    def test_heartbeat_client_http_and_local(self):
        now = time.time()
        hc = health.HeartbeatClient(
            url=self.base, token=self.TOKEN, device_id="卧室设备",
            boot_count=1, boot_at=now)
        self.assertTrue(hc.beat_once(radar_ok=True, note="http", ts=now))
        h = self.em.device_health("卧室设备", now=now)
        self.assertTrue(h["online"])
        self.assertEqual(h["boot_count"], 1)

        bad = health.HeartbeatClient(
            url=self.base, token="wrong", device_id="卧室设备")
        self.assertFalse(bad.beat_once(ts=now))
        self.assertTrue(bad.last_error)

        local = health.HeartbeatClient(manager=self.em, device_id="书房设备")
        self.assertTrue(local.beat_once(radar_ok=False, note="local", ts=now))
        self.assertFalse(self.em.device_health("书房设备", now=now)["radar_ok"])


class InstallCheckTest(unittest.TestCase):
    def test_classify_three_states(self):
        self.assertEqual(install_check.classify(
            [{"level": "PASS"}]), "ready")
        self.assertEqual(install_check.classify(
            [{"level": "PASS"}, {"level": "WARN"}]), "degraded")
        self.assertEqual(install_check.classify(
            [{"level": "PASS"}, {"level": "FAIL"}]), "not_ready")

    def test_run_checks_current_repo(self):
        res = install_check.run_checks()
        self.assertIn(res["state"], ("ready", "degraded", "not_ready"))
        if os.name == "nt":
            self.assertEqual(res["state"], "degraded")

    def test_missing_files_is_not_ready(self):
        tmp = tempfile.mkdtemp(prefix="guardian_ic_")
        res = install_check.run_checks(root=tmp)
        self.assertEqual(res["state"], "not_ready")


if __name__ == "__main__":
    unittest.main(verbosity=2)
