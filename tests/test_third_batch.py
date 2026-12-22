# -*- coding: utf-8 -*-
"""第三批整改回归：独立备用通道 / 主动确认入账与补发 / 无人认领提示 / 指标与长跑。

不依赖硬件与网络：推送发送器、HTTP 都本地模拟或打桩。
"""
import importlib.util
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
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import delivery           # noqa: E402
import event_manager      # noqa: E402
import family_center      # noqa: E402
import notifier           # noqa: E402
import reminders          # noqa: E402
import voice              # noqa: E402


def _load_tool(name):
    path = os.path.join(ROOT, "tools", name + ".py")
    spec = importlib.util.spec_from_file_location("tool_" + name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def wait_until(pred, timeout=2.0, interval=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(interval)
    return pred()


class BackupChannelTest(unittest.TestCase):
    def test_channel_summary_primary_and_backup(self):
        with mock.patch.dict(os.environ, {"PUSHPLUS_TOKEN": "p-secret"}, clear=True):
            s = voice.channel_summary()
            self.assertEqual(s["primary"], ["pushplus"])
            self.assertTrue(s["primary_configured"])
            self.assertEqual(s["backup"], [])
            self.assertFalse(s["backup_configured"])
            self.assertNotIn("p-secret", json.dumps(s))

        env = {
            "PUSHPLUS_TOKEN": "p-secret",
            "GUARDIAN_BACKUP_WECOM_WEBHOOK": "https://example.invalid/hook",
            "GUARDIAN_BACKUP_WXPUSHER_SPT": "spt-secret",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            s = voice.channel_summary()
            self.assertEqual(s["backup"], ["wecom", "wxpusher_spt"])
            self.assertTrue(s["backup_configured"])
            self.assertNotIn("secret", json.dumps(s))
            self.assertNotIn("example.invalid", json.dumps(s))
            # 备用通道只读 GUARDIAN_BACKUP_ 前缀，不会混用主通道密钥
            chans = voice._push_channels("backup")
            self.assertEqual(chans, [("wecom", "https://example.invalid/hook"),
                                     ("wxpusher_spt", "spt-secret")])
            primary = voice._push_channels("primary")
            self.assertEqual(primary, [("pushplus", "p-secret")])

    def test_event_message_backup_prefix_independent_vs_fallback(self):
        with tempfile.TemporaryDirectory(prefix="third_msg_") as tmp:
            em = event_manager.EventManager(os.path.join(tmp, "e.db"))
            ev = em.create_event("sos", device_id="客厅设备", ts=1000.0)
        indep = notifier.event_message(ev, to_backup=True, backup_independent=True)
        self.assertTrue(indep.startswith("【备用联系人｜主联系人超时未认领】"))
        self.assertNotIn("未配置独立备用通道", indep)
        fb = notifier.event_message(ev, to_backup=True, backup_independent=False)
        self.assertIn("未配置独立备用通道", fb)
        self.assertIn("经主通道重发", fb)
        self.assertEqual(notifier.event_message(ev), notifier.event_message(
            ev, to_backup=False))

    def test_send_backup_uses_separate_idempotency_key_and_log(self):
        with tempfile.TemporaryDirectory(prefix="third_log_") as tmp:
            em = event_manager.EventManager(os.path.join(tmp, "e.db"))
            ev = em.create_event("sos", ts=1000.0)
            eid = ev["event_id"]
            em.mark_notify_result(eid, True, ts=1001.0)
            calls = []

            def sender(text, event_id=None, to_backup=False):
                calls.append((event_id, to_backup, text))
                return True

            nt = notifier.EventNotifier(em, sender=sender)
            ok, err = nt.send(eid, to_backup=True, ts=1002.0)
            self.assertTrue(ok)
            self.assertEqual(err, "")
            self.assertEqual(calls[0][0], eid + "#backup")
            self.assertTrue(calls[0][1])
            self.assertIn("备用联系人", calls[0][2])
            self.assertIn("主联系人超时未认领", calls[0][2])
            logs = em.notify_log(eid)
            self.assertEqual([row["to_backup"] for row in logs], [0, 1])

    def test_push_family_backup_channel_and_fallback(self):
        tmp = tempfile.mkdtemp(prefix="third_delivery_")
        old_env = os.environ.get("GUARDIAN_DELIVERY_DB")
        os.environ["GUARDIAN_DELIVERY_DB"] = os.path.join(tmp, "d.db")
        delivery._QUEUE = None
        try:
            def chans(role="primary"):
                if role == "backup":
                    return [("pushplus", "backup-key")]
                return [("pushplus", "primary-key")]

            with mock.patch.object(voice, "_push_channels", side_effect=chans), \
                 mock.patch.object(voice, "_send_raw", return_value=(True, [])) as send:
                ok = voice.push_family("备用测试", event_id="EV-B1", to_backup=True)
                self.assertTrue(ok)
                self.assertEqual(send.call_args.kwargs.get("role"), "backup")

                # 未配置独立备用通道 -> 仍以 backup 角色进入 _send_raw，由它回退主通道并标注
                def only_primary(role="primary"):
                    return [("pushplus", "primary-key")] if role == "primary" else []

                with mock.patch.object(voice, "_push_channels", side_effect=only_primary), \
                     mock.patch.object(voice, "_send_raw", return_value=(True, [])) as send2:
                    ok = voice.push_family("回退测试", event_id="EV-B2", to_backup=True)
                    self.assertTrue(ok)
                    self.assertEqual(send2.call_args.kwargs.get("role"), "backup")

            # WxPusher 极简通道改 POST simple-push：长文案（含外网入口）不再塞进 GET URL
            captured = {}

            class _Resp:
                status = 200

                def read(self):
                    return b'{"code":1000,"msg":"process success"}'

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            def _fake_urlopen(req, timeout=None):
                captured["url"] = req.full_url
                captured["data"] = json.loads(req.data.decode("utf-8"))
                captured["method"] = req.get_method()
                return _Resp()

            with mock.patch("urllib.request.urlopen", _fake_urlopen):
                voice._push_wxpusher_spt("SPT_test_only", "含外网入口的长文案", 3)
            self.assertTrue(captured["url"].endswith("/api/send/message/simple-push"))
            self.assertEqual(captured["method"], "POST")
            self.assertEqual(captured["data"]["spt"], "SPT_test_only")
            self.assertIn("含外网入口的长文案", captured["data"]["content"])
            self.assertNotIn("SPT_test_only", captured["url"])
        finally:
            delivery._QUEUE = None
            if old_env is None:
                os.environ.pop("GUARDIAN_DELIVERY_DB", None)
            else:
                os.environ["GUARDIAN_DELIVERY_DB"] = old_env

    def test_send_raw_backup_falls_back_to_primary_with_marker(self):
        sent = []

        def chans(role="primary"):
            return [] if role == "backup" else [("pushplus", "primary-key")]

        with mock.patch.object(voice, "_push_channels", side_effect=chans), \
             mock.patch.object(voice, "_push_once",
                               side_effect=lambda token, text, timeout: sent.append(
                                   (token, text))):
            ok, errors = voice._send_raw("回退消息", attempts=1, timeout=1, role="backup")
        self.assertTrue(ok)
        self.assertEqual(errors, [])
        self.assertEqual(sent, [("primary-key", "回退消息")])


class FamilyMessagesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="third_fm_")
        self.em = event_manager.EventManager(os.path.join(self.tmp, "e.db"))

    def test_queue_checkin_ok_idempotent_and_pending(self):
        m1 = self.em.queue_checkin_ok("今日已完成主动确认", ts=1000.0)
        m2 = self.em.queue_checkin_ok("今日已完成主动确认", ts=1000.0)
        m3 = self.em.queue_checkin_ok("今日已完成主动确认", ts=1001.0)
        self.assertEqual(m1["id"], m2["id"])
        self.assertNotEqual(m1["id"], m3["id"])
        self.assertEqual(m1["status"], "pending")
        self.assertEqual(len(self.em.pending_messages()), 2)

    def test_mark_message_result_sent_and_latest(self):
        m = self.em.queue_checkin_ok("今日已完成主动确认", ts=1000.0)
        cur = self.em.mark_message_result(m["id"], True, ts=1002.0)
        self.assertEqual(cur["status"], "sent")
        self.assertEqual(cur["attempts"], 1)
        self.assertTrue(cur["notified_at"])
        self.assertEqual(self.em.pending_messages(), [])
        self.assertEqual(self.em.latest_message("checkin_ok")["id"], m["id"])
        self.assertIsNone(self.em.latest_message("other_kind"))

    def test_notifier_send_message_failure_then_retry(self):
        result = {"n": 0}
        calls = []

        def sender(text, event_id=None):
            calls.append((text, event_id))
            result["n"] += 1
            return result["n"] >= 2

        nt = notifier.EventNotifier(self.em, sender=sender)
        m = self.em.queue_checkin_ok("今日已完成主动确认", ts=1000.0)
        ok, _ = nt.send_message(m["id"], ts=1001.0)
        self.assertFalse(ok)
        self.assertEqual(self.em.get_message(m["id"])["status"], "failed")
        self.assertEqual(len(self.em.pending_messages()), 1)
        ok, _ = nt.send_message(m["id"], ts=1022.0)
        self.assertTrue(ok)
        cur = self.em.get_message(m["id"])
        self.assertEqual(cur["status"], "sent")
        self.assertEqual(cur["attempts"], 2)
        self.assertEqual(self.em.pending_messages(), [])
        # 已发送的消息重试不再调用发送器
        ok, _ = nt.send_message(m["id"], ts=1030.0)
        self.assertTrue(ok)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0][1].startswith("MSG-checkin_ok:"))

    def test_worker_submit_message(self):
        calls = []

        def sender(text, event_id=None):
            calls.append(event_id)
            return True

        nt = notifier.EventNotifier(self.em, sender=sender)
        w = notifier.NotificationWorker(nt)
        try:
            m = self.em.queue_checkin_ok("今日已完成主动确认", ts=1000.0)
            self.assertTrue(w.submit_message(m["id"]))
            self.assertTrue(wait_until(lambda: self.em.get_message(m["id"])["status"] == "sent"))
            res = w.drain_results()
            self.assertTrue(any(r.get("kind") == "message" and r.get("ok") for r in res))
            self.assertEqual(len(calls), 1)
        finally:
            w.close(timeout=2.0)

    def test_family_center_state_channels_last_message_and_no_role_prompt(self):
        srv = family_center.make_server(self.em, "127.0.0.1", 0, "main-token",
                                        backup_token="backup-token")
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        try:
            m = self.em.queue_checkin_ok("今日已完成主动确认", ts=1000.0)
            self.em.mark_message_result(m["id"], True, ts=1001.0)
            req = urllib.request.Request(base + "/api/state",
                                         headers={"X-Guardian-Token": "main-token"})
            with urllib.request.urlopen(req, timeout=3) as r:
                data = json.loads(r.read().decode("utf-8"))
            self.assertTrue(data["ok"])
            self.assertIn("notify_channels", data)
            self.assertIn("primary_configured", data["notify_channels"])
            self.assertEqual(data["checkin"]["last_message"]["status"], "sent")
            self.assertEqual(data["checkin"]["last_message"]["id"], m["id"])

            req = urllib.request.Request(base + "/?token=main-token")
            with urllib.request.urlopen(req, timeout=3) as r:
                html = r.read().decode("utf-8")
            self.assertNotIn("请选择认领人", html)
            self.assertIn("通知通道", html)
            self.assertIn("最近主动确认推送", html)

            # 备用 token 认领 -> 记录为备用联系人（页面不再手选角色）
            ev = self.em.create_event("sos", ts=1000.0)
            self.em.mark_notify_result(ev["event_id"], True, ts=1001.0)
            data = json.dumps({}).encode("utf-8")
            req = urllib.request.Request(
                base + "/api/events/%s/ack" % ev["event_id"], data=data,
                headers={"X-Guardian-Token": "backup-token",
                         "Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=3) as r:
                out = json.loads(r.read().decode("utf-8"))
            self.assertEqual(out["event"]["acknowledged_by"], "备用联系人")
        finally:
            srv.shutdown()
            srv.server_close()


class UnclaimedReminderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="third_rem_")
        self.em = event_manager.EventManager(os.path.join(self.tmp, "e.db"))

    def test_due_events_interval_and_cleanup(self):
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True, ts=1001.0)
        acts = self.em.sweep_escalation(1302.0, primary_timeout=300, backup_timeout=600)
        self.assertEqual(acts, [("notify_backup", eid)])
        acts = self.em.sweep_escalation(1903.0, primary_timeout=300, backup_timeout=600)
        self.assertEqual(acts, [("unclaimed", eid)])

        rem = reminders.UnclaimedReminder(self.em, interval=600.0)
        due = rem.due_events(now=1903.0)
        self.assertEqual([e["event_id"] for e in due], [eid])
        rem.mark_reminded(eid, now=1903.0)
        self.assertEqual(rem.due_events(now=2000.0), [])
        self.assertEqual([e["event_id"] for e in rem.due_events(now=2503.0)], [eid])
        self.assertIn(eid, reminders.reminder_text(ev))

        self.em.acknowledge(eid, by="主联系人", ts=2600.0)
        self.em.start_contact(eid, ts=2600.5)
        self.em.close_event(eid, "联系老人", note="已联系老人", ts=2601.0)
        self.assertEqual(rem.due_events(now=3000.0), [])
        self.assertEqual(rem._last, {})

    def test_voice_unclaimed_fallback(self):
        self.assertEqual(voice.PHRASES["unclaimed"], "unclaimed.wav")
        self.assertEqual(voice.FALLBACK["unclaimed"], "sos")


class RobustnessFixesTest(unittest.TestCase):
    def test_resolve_device_fault_closes_all_matching(self):
        with tempfile.TemporaryDirectory(prefix="third_fix_") as tmp:
            em = event_manager.EventManager(os.path.join(tmp, "e.db"))
            f1 = em.create_event("device_fault", ts=1000.0)
            f2 = em.create_event("device_fault", ts=1005.0)
            sos = em.create_event("sos", ts=1010.0)
            first = em.resolve_device_fault(1020.0)
            self.assertIn(first, (f1["event_id"], f2["event_id"]))
            self.assertEqual(em.get_event(f1["event_id"])["event_status"], "closed")
            self.assertEqual(em.get_event(f2["event_id"])["event_status"], "closed")
            self.assertEqual(em.get_event(sos["event_id"])["event_status"], "open")
            self.assertIsNone(em.resolve_device_fault(1030.0))

    def test_delivery_default_db_is_absolute(self):
        self.assertTrue(os.path.isabs(delivery.DEFAULT_DB))
        self.assertTrue(delivery.DEFAULT_DB.endswith(os.path.join("data", "_delivery.db")))

    def test_family_center_500_fallback(self):
        class BrokenManager:
            def list_events(self, limit=50):
                raise RuntimeError("db crashed")

            def acknowledge(self, *a, **k):
                raise RuntimeError("db crashed")

        srv = family_center.make_server(BrokenManager(), "127.0.0.1", 0, "t")
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = "http://127.0.0.1:%d" % port
        try:
            req = urllib.request.Request(base + "/api/state",
                                         headers={"X-Guardian-Token": "t"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(cm.exception.code, 500)
            body = json.loads(cm.exception.read().decode("utf-8"))
            self.assertFalse(body["ok"])
            self.assertIn("服务器内部错误", body["error"])

            data = json.dumps({}).encode("utf-8")
            req = urllib.request.Request(
                base + "/api/events/EV-1/ack", data=data,
                headers={"X-Guardian-Token": "t",
                         "Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=3)
            self.assertEqual(cm.exception.code, 500)
            body = json.loads(cm.exception.read().decode("utf-8"))
            self.assertFalse(body["ok"])
        finally:
            srv.shutdown()
            srv.server_close()


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.metrics = _load_tool("metrics")
        self.tmp = tempfile.mkdtemp(prefix="third_metrics_")
        self.db = os.path.join(self.tmp, "events.db")

    def test_empty_or_missing_db_is_honest(self):
        r = self.metrics.collect(os.path.join(self.tmp, "missing.db"))
        self.assertFalse(r["db_exists"])
        self.assertEqual(r["events_total"], 0)
        self.assertIsNone(r["closure_rate"])
        self.assertTrue(r["notes"])
        txt = self.metrics.format_text(r)
        self.assertIn("提示", txt)
        self.assertIn("不计算比率", txt)

        em = event_manager.EventManager(self.db)
        r = self.metrics.collect(em.db_path)
        self.assertEqual(r["events_total"], 0)
        self.assertIsNone(r["notification"]["event_notify_rate"])
        self.assertIn("无样本", self.metrics.format_text(r))
        c = sqlite3.connect(self.db)
        try:
            self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(c.execute("PRAGMA synchronous").fetchone()[0], 2)  # FULL
        finally:
            c.close()

    def test_metrics_rates_and_response_times(self):
        em = event_manager.EventManager(self.db)
        ev1 = em.create_event("sos", ts=1000.0)
        em.mark_notify_result(ev1["event_id"], True, ts=1002.0)
        em.acknowledge(ev1["event_id"], by="主联系人", ts=1010.0)
        em.start_contact(ev1["event_id"], ts=1012.0)
        em.close_event(ev1["event_id"], "联系老人", note="老人安好", ts=1030.0)

        ev2 = em.create_event("checkin_missed", ts=2000.0)
        em.mark_notify_result(ev2["event_id"], False, error="offline", ts=2002.0)

        ev3 = em.create_event("device_fault", ts=3000.0)
        em.mark_notify_result(ev3["event_id"], True, ts=3001.0)
        em.sweep_escalation(3302.0, primary_timeout=300, backup_timeout=600)
        em.sweep_escalation(3903.0, primary_timeout=300, backup_timeout=600)

        msg = em.queue_checkin_ok("今日已完成主动确认", ts=4000.0)
        em.mark_message_result(msg["id"], True, ts=4001.0)
        em.record_heartbeat("客厅设备", ts=4002.0, radar_ok=True, boot_count=2)

        r = self.metrics.collect(em.db_path)
        self.assertEqual(r["events_total"], 3)
        self.assertEqual(r["events_by_type"],
                         {"sos": 1, "checkin_missed": 1, "device_fault": 1})
        self.assertEqual(r["closed_events"], 1)
        self.assertAlmostEqual(r["closure_rate"], 0.333, places=3)
        self.assertEqual(r["unclaimed_events"], 1)
        self.assertAlmostEqual(r["unclaimed_rate"], 0.333, places=3)
        n = r["notification"]
        self.assertEqual(n["event_notified"], 2)
        self.assertAlmostEqual(n["event_notify_rate"], 0.667, places=3)
        self.assertEqual(n["attempts"], 3)
        self.assertEqual(n["attempts_ok"], 2)
        self.assertAlmostEqual(n["attempt_success_rate"], 0.667, places=3)
        rt = r["response_seconds"]
        self.assertEqual(rt["notified_to_ack"]["samples"], 1)
        self.assertEqual(rt["notified_to_ack"]["mean"], 8.0)
        self.assertEqual(rt["ack_to_close"]["mean"], 20.0)
        self.assertEqual(rt["created_to_close"]["mean"], 30.0)
        self.assertEqual(rt["created_to_notified"]["samples"], 2)  # 仅成功受理的事件有 notified_ts
        self.assertEqual(r["messages"]["checkin_ok_sent"], 1)
        self.assertEqual(r["messages"]["checkin_ok_total"], 1)
        self.assertEqual(len(r["devices"]), 1)
        self.assertEqual(r["devices"][0]["device_id"], "客厅设备")
        txt = self.metrics.format_text(r)
        self.assertIn("关闭率", txt)
        self.assertIn("无人认领率", txt)
        self.assertIn("通知", txt)
        self.assertEqual(rt["handled_to_close"]["mean"], 18.0)
        # 分位数（P50/P95）
        self.assertEqual(rt["notified_to_ack"]["p50"], 8.0)
        self.assertEqual(rt["notified_to_ack"]["p95"], 8.0)
        self.assertEqual(rt["created_to_notified"]["p50"], 1.5)
        self.assertIn("P50", txt)
        self.assertIn("P95", txt)
        # 超时未确认清单：ev2 未关闭且从未点①，按过去时间 now 计算应超期
        r2 = self.metrics.collect(em.db_path, now=2000.0 + 400.0)
        uc = r2["unconfirmed"]
        self.assertEqual(uc["unconfirmed_total"], 2)  # ev2 未关闭；ev3 也未关闭（只看未点①）
        self.assertEqual(uc["overdue_total"], 1)       # 仅 ev2 等待 400s 超过 300s
        self.assertEqual(uc["items"][0]["event_id"], ev2["event_id"])
        self.assertEqual(uc["items"][0]["waited_seconds"], 400.0)
        self.assertTrue(uc["items"][0]["overdue"])
        txt2 = self.metrics.format_text(r2)
        self.assertIn("超时未确认", txt2)
        self.assertIn("⚠超期", txt2)

    def test_funnel_separates_three_stages_and_system_close(self):
        em = event_manager.EventManager(self.db)
        # 只创建+平台受理：不算家属已确认/已响应/已关闭
        ev1 = em.create_event("sos", ts=1000.0)
        em.mark_notify_result(ev1["event_id"], True, ts=1001.0)
        # 只到①认领：不算已响应
        ev2 = em.create_event("sos", ts=2000.0)
        em.mark_notify_result(ev2["event_id"], True, ts=2001.0)
        em.acknowledge(ev2["event_id"], by="主联系人", ts=2005.0)
        # 到②联系+④关闭
        ev3 = em.create_event("sos", ts=3000.0)
        em.mark_notify_result(ev3["event_id"], True, ts=3001.0)
        em.acknowledge(ev3["event_id"], by="主联系人", ts=3002.0)
        em.start_contact(ev3["event_id"], ts=3003.0)
        em.close_event(ev3["event_id"], "联系老人", note="老人安好",
                      ts=3010.0, closed_by="主联系人")
        # 系统自动关闭单列
        em.create_event("device_fault", ts=4000.0)
        em.resolve_device_fault(4010.0)
        r = self.metrics.collect(em.db_path)
        f = r["funnel"]
        self.assertEqual(f["created"], 4)
        self.assertEqual(f["platform_notified"], 3)
        self.assertEqual(f["family_acknowledged"], 2)
        self.assertEqual(f["responded"], 1)
        self.assertEqual(f["closed_by_family"], 1)
        self.assertEqual(f["closed_by_system"], 1)
        self.assertEqual(r["response_seconds"]["handled_to_close"]["mean"], 7.0)
        txt = self.metrics.format_text(r)
        self.assertIn("三阶段漏斗", txt)
        self.assertIn("≠家属已读", txt)
        self.assertIn("联系/前往→关闭", txt)
        self.assertEqual(f["closed_by_family_with_response"], 1)
        self.assertEqual(f["closed_by_family_without_response_legacy"], 0)
        self.assertFalse(any("历史数据" in n for n in r["notes"]))

    def test_funnel_marks_legacy_family_closed_without_response(self):
        """12-21 强制顺序前的老数据：只点①就关闭、没有②/③时间戳，要单独计数并说明。"""
        em = event_manager.EventManager(self.db)
        ev = em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        em.mark_notify_result(eid, True, ts=1001.0)
        # 绕过新流程的强制校验，直接写入旧流程的关闭状态
        conn = sqlite3.connect(self.db)
        conn.execute(
            "UPDATE events SET event_status='closed', acknowledged_by='主联系人', "
            "acknowledged_at='1970-01-01T08:16:50', acknowledged_ts=1010.0, "
            "action_taken='联系老人', action_note='', closed_by='主联系人', "
            "closed_at='1970-01-01T08:17:00', closed_ts=1020.0 WHERE event_id=?",
            (eid,))
        conn.commit()
        conn.close()
        r = self.metrics.collect(self.db)
        f = r["funnel"]
        self.assertEqual(f["closed_by_family"], 1)
        self.assertEqual(f["closed_by_family_with_response"], 0)
        self.assertEqual(f["closed_by_family_without_response_legacy"], 1)
        self.assertTrue(any("历史数据" in n for n in r["notes"]))
        txt = self.metrics.format_text(r)
        self.assertIn("旧流程无②/③ 1", txt)
        self.assertIn("历史数据", txt)
        # 新流程关闭一定带②/③：同一库里再按新流程关一条，完整计数加一、旧数据计数不变
        ev2 = em.create_event("sos", ts=2000.0)
        em.mark_notify_result(ev2["event_id"], True, ts=2001.0)
        em.acknowledge(ev2["event_id"], by="主联系人", ts=2002.0)
        em.start_contact(ev2["event_id"], ts=2003.0)
        em.close_event(ev2["event_id"], "联系老人", note="老人安好",
                       ts=2010.0, closed_by="主联系人")
        f2 = self.metrics.collect(self.db)["funnel"]
        self.assertEqual(f2["closed_by_family"], 2)
        self.assertEqual(f2["closed_by_family_with_response"], 1)
        self.assertEqual(f2["closed_by_family_without_response_legacy"], 1)

    def test_metrics_cli_json(self):
        import subprocess
        em = event_manager.EventManager(self.db)
        ev = em.create_event("sos", ts=1000.0)
        em.mark_notify_result(ev["event_id"], True, ts=1001.0)
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", os.path.join(ROOT, "tools", "metrics.py"),
             "--db", self.db, "--json"],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["events_total"], 1)
        self.assertEqual(data["notification"]["event_notify_rate"], 1.0)


class TimelineTest(unittest.TestCase):
    def setUp(self):
        self.tl = _load_tool("event_timeline")
        self.tmp = tempfile.mkdtemp(prefix="third_tl_")
        self.db = os.path.join(self.tmp, "events.db")

    def test_timeline_stages_are_separate(self):
        em = event_manager.EventManager(self.db)
        ev = em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        em.mark_notify_result(eid, False, error="offline", ts=1001.0)
        em.mark_notify_result(eid, True, ts=1100.0)
        em.acknowledge(eid, by="主联系人", ts=1110.0)
        r = self.tl.collect(self.db, event_id=eid)
        st = r["events"][0]["stages"]
        self.assertTrue(st["hop_event"]["notified"])
        self.assertTrue(st["hop_event"]["acknowledged"])
        self.assertFalse(st["hop_event"]["responded"])
        self.assertFalse(st["hop_event"]["closed"])
        self.assertIn("尚未记录响应", st["status"])
        self.assertEqual(len(r["events"][0]["notify_log"]), 2)
        txt = self.tl.format_text(r)
        self.assertIn("平台已受理（≠家属已读）", txt)
        self.assertIn("未记录", txt)
        em.start_contact(eid, ts=1120.0)
        em.close_event(eid, "联系老人", note="老人安好", ts=1130.0,
                       closed_by="主联系人")
        st = self.tl.collect(self.db, event_id=eid)["events"][0]["stages"]
        self.assertTrue(st["hop_event"]["responded"])
        self.assertTrue(st["hop_event"]["closed"])
        self.assertEqual(st["closed"]["action_taken"], "联系老人")
        self.assertIn("已闭环", st["status"])
        # 系统自动关闭单列，不混入人工处理
        f = em.create_event("device_fault", ts=2000.0)
        em.resolve_device_fault(2010.0)
        stf = self.tl.collect(self.db, event_id=f["event_id"])["events"][0]["stages"]
        self.assertIn("系统自动关闭", stf["status"])

    def test_timeline_missing_db_and_cli(self):
        r = self.tl.collect(os.path.join(self.tmp, "missing.db"))
        self.assertFalse(r["db_exists"])
        self.assertIn("不存在", self.tl.format_text(r))
        import subprocess
        em = event_manager.EventManager(self.db)
        em.create_event("sos", ts=1000.0)
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", os.path.join(ROOT, "tools", "event_timeline.py"),
             "--db", self.db, "--json"],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data["events"]), 1)
        self.assertEqual(data["events"][0]["stages"]["hop_event"]["notified"], False)


class VoicePlayerEnvTest(unittest.TestCase):
    def test_player_env_sets_real_home(self):
        env = voice._player_env({"HOME": "", "PATH": "/usr/bin"})
        self.assertTrue(env.get("HOME"))
        self.assertEqual(env.get("PATH"), "/usr/bin")

    def test_systemd_units_unbuffered_and_home(self):
        for name in ("guardian.service", "family-center.service"):
            with open(os.path.join(ROOT, "deploy", name), encoding="utf-8") as f:
                s = f.read()
            self.assertIn("PYTHONUNBUFFERED=1", s)
            self.assertIn("HOME=/home/lsf", s)


class SoakTest(unittest.TestCase):
    def test_short_soak_passes(self):
        soak = _load_tool("soak_test")
        res = soak.run_soak(duration=9.0, interval=0.5, sos_every=1.0,
                            message_every=1.0)
        self.assertEqual(res["status"], "PASS", res)
        self.assertEqual(res["sqlite_integrity"], "ok")
        self.assertGreaterEqual(res["events_created"], 1)
        self.assertGreaterEqual(res["messages_sent"], 1)
        self.assertEqual(res["errors"], [])
        self.assertEqual(res["messages_pending"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
