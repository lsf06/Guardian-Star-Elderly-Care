# -*- coding: utf-8 -*-
"""第一代最小原型（v1.0）软件测试：事件管理层 / SOS 通知 / 主动确认 / 家属闭环网页。

不依赖硬件与网络：发送器、HTTP 都本地模拟。
"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SRC, "src"))

import event_manager  # noqa: E402
import family_center   # noqa: E402
import notifier        # noqa: E402
from guardian import Config, Guardian  # noqa: E402


class EventManagerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guardian_ev_")
        self.db = os.path.join(self.tmp, "events.db")
        self.em = event_manager.EventManager(self.db)

    def test_create_and_persist_across_restart(self):
        ev = self.em.create_event("sos", detail="老人按下了 SOS", ts=1000.0)
        self.assertTrue(ev["event_id"].startswith("EV-"))
        self.assertEqual(ev["event_status"], "open")
        self.assertEqual(ev["notification_status"], "pending")
        self.assertEqual(ev["acknowledged_by"], "")
        # 重启：新实例读同一个库
        em2 = event_manager.EventManager(self.db)
        got = em2.get_event(ev["event_id"])
        self.assertIsNotNone(got)
        self.assertEqual(got["event_type"], "sos")
        self.assertEqual(got["detail"], "老人按下了 SOS")

    def test_ack_only_cannot_close(self):
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True, ts=1001.0)
        self.assertEqual(self.em.get_event(eid)["event_status"], "pending_ack")
        self.em.acknowledge(eid, by="主联系人", ts=1010.0)
        cur = self.em.get_event(eid)
        self.assertEqual(cur["event_status"], "acknowledged")
        self.assertEqual(cur["acknowledged_by"], "主联系人")
        self.assertEqual(cur["acknowledged_at"][11:19], time.strftime(
            "%H:%M:%S", time.localtime(1010.0)))
        # 仅点已收到 / action_taken 为空 -> 拒绝关闭
        with self.assertRaises(ValueError):
            self.em.close_event(eid, "", ts=1020.0)
        with self.assertRaises(ValueError):
            self.em.close_event(eid, "   ", note="老人安好", ts=1020.0)
        # 即使填了 action_taken，未点②/③ 记录响应动作也不能关闭（三阶段不能跳步）
        with self.assertRaises(ValueError):
            self.em.close_event(eid, "联系老人", note="老人安好", ts=1020.0)
        self.assertEqual(self.em.get_event(eid)["event_status"], "acknowledged")

    def test_close_without_ack_rejected(self):
        ev = self.em.create_event("sos", ts=1000.0)
        with self.assertRaises(ValueError):
            self.em.close_event(ev["event_id"], "联系老人", ts=1010.0)

    def test_contact_enroute_close_flow(self):
        ev = self.em.create_event("checkin_missed", ts=1000.0)
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True, ts=1001.0)
        self.em.acknowledge(eid, by="主联系人", ts=1005.0)
        cur = self.em.start_contact(eid, ts=1006.0)
        self.assertEqual(cur["event_status"], "in_progress")
        self.assertEqual(cur["action_taken"], "联系老人")
        cur = self.em.start_enroute(eid, ts=1007.0)
        self.assertEqual(cur["action_taken"], "前往/已联系其他帮助人员")
        # ④ 处理结果说明必填：已点②/③但没填说明仍拒绝关闭
        with self.assertRaises(ValueError):
            self.em.close_event(eid, "前往查看", note="  ", ts=1020.0)
        with self.assertRaises(ValueError):
            self.em.close_event(eid, "前往查看", ts=1020.0)
        cur = self.em.close_event(eid, "前往查看并已联系其他帮助人员",
                                  note="老人已接电话，表示安好", ts=1030.0)
        self.assertEqual(cur["event_status"], "closed")
        self.assertEqual(cur["action_note"], "老人已接电话，表示安好")
        self.assertTrue(cur["closed_at"])
        with self.assertRaises(ValueError):
            self.em.close_event(eid, "再次处理", ts=1040.0)

    def test_escalation_and_unclaimed_never_auto_close(self):
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True, ts=1001.0)
        # 通知未发送成功时不升级（升级出去也没人收到）
        self.em.mark_notify_result(eid, False, error="offline", ts=1002.0)
        self.assertEqual(self.em.sweep_escalation(
            1400.0, primary_timeout=300, backup_timeout=600), [])
        # 恢复发送成功后，主联系人超时 -> 通知备用联系人
        self.em.mark_notify_result(eid, True, ts=1003.0)
        acts = self.em.sweep_escalation(1304.0, primary_timeout=300, backup_timeout=600)
        self.assertEqual(acts, [("notify_backup", eid)])
        self.assertEqual(self.em.get_event(eid)["escalated_to"], "backup")
        self.assertEqual(self.em.sweep_escalation(
            1305.0, primary_timeout=300, backup_timeout=600), [])
        # 备用联系人也超时 -> 标记无人认领，但事件绝不自动关闭
        acts = self.em.sweep_escalation(1905.0, primary_timeout=300, backup_timeout=600)
        self.assertEqual(acts, [("unclaimed", eid)])
        cur = self.em.get_event(eid)
        self.assertEqual(cur["unclaimed"], 1)
        self.assertNotEqual(cur["event_status"], "closed")

    def test_ack_cancels_escalation(self):
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True, ts=1001.0)
        self.em.acknowledge(eid, by="主联系人", ts=1100.0)
        self.assertEqual(self.em.sweep_escalation(
            1400.0, primary_timeout=300, backup_timeout=600), [])

    def test_device_fault_resolved_by_recovery(self):
        ev = self.em.create_event("device_fault", detail="雷达无输出", ts=1000.0)
        eid = ev["event_id"]
        self.assertEqual(self.em.resolve_device_fault(1020.0), eid)
        cur = self.em.get_event(eid)
        self.assertEqual(cur["event_status"], "closed")
        self.assertIn("设备恢复", cur["action_taken"])
        self.assertIsNone(self.em.resolve_device_fault(1030.0))

    def test_status_summary_honest_texts(self):
        self.em.set_state("last_checkin_ok_date", "1970-01-02")
        self.assertEqual(self.em.status_summary(1000.0),
                         event_manager.STATUS_TEXTS["checkin_pending"])
        self.assertNotIn("平安", self.em.status_summary())
        self.em.mark_checkin_ok(ts=time.time())
        self.assertEqual(self.em.status_summary(),
                         event_manager.STATUS_TEXTS["checkin_ok"])
        ev = self.em.create_event("sos", ts=time.time())
        self.em.mark_notify_result(ev["event_id"], False, error="offline")
        self.assertEqual(self.em.status_summary(),
                         event_manager.STATUS_TEXTS["notify_failed"])
        self.em.mark_notify_result(ev["event_id"], True)
        self.assertEqual(self.em.status_summary(),
                         event_manager.STATUS_TEXTS["event_open"])
        self.em.create_event("device_fault", ts=time.time())
        self.assertEqual(self.em.status_summary(),
                         event_manager.STATUS_TEXTS["device_fault"])


class NotificationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guardian_nt_")
        self.em = event_manager.EventManager(os.path.join(self.tmp, "events.db"))

    def test_message_contents(self):
        ev = self.em.create_event("sos", device_id="客厅设备", ts=1000.0)
        text = notifier.event_message(ev)
        self.assertIn("SOS 主动求助", text)
        self.assertIn("老人按下了红色求助键", text)
        self.assertIn(ev["event_id"], text)
        self.assertNotIn("补发", text)
        backup = notifier.event_message(ev, to_backup=True)
        self.assertIn("备用联系人", backup)

    def test_late_resend_message_marks_original_time(self):
        ev = self.em.create_event("sos", device_id="客厅设备", ts=1000.0)
        hhmm = ev["created_at"][11:16]
        late = notifier.event_message(ev, late=True)
        self.assertIn("补发", late)
        self.assertIn(hhmm, late)
        self.assertIn("非实时", late)
        calls = []

        def sender(text, event_id=None, to_backup=False):
            calls.append(text)
            return True

        nt = notifier.EventNotifier(self.em, sender=sender)
        # 2 秒内发出：正常提醒，不标补发
        nt.send(ev["event_id"], ts=1002.0)
        self.assertNotIn("补发", calls[-1])
        # 超过 20 秒才发出：标记补发 + 原始时间
        nt.send(ev["event_id"], ts=1000.0 + notifier.LATE_NOTIFY_S + 5)
        self.assertIn("补发", calls[-1])
        self.assertIn(hhmm, calls[-1])
        # 备用联系人属于超时升级后的首次通知，不是补发
        nt.send(ev["event_id"], to_backup=True, ts=2000.0)
        self.assertNotIn("补发", calls[-1])

    def test_sos_offline_then_recover_resends(self):
        calls = []

        def sender(text, event_id=None):
            calls.append(text)
            return len(calls) >= 2       # 第一次失败（断网），第二次成功

        nt = notifier.EventNotifier(self.em, sender=sender)
        ev = self.em.create_event("sos", ts=1000.0)
        eid = ev["event_id"]
        worker = notifier.NotificationWorker(nt)
        worker.submit_event(eid)
        res = self._wait_result(worker)
        self.assertFalse(res["ok"])
        cur = self.em.get_event(eid)
        self.assertEqual(cur["notification_status"], "failed")
        self.assertEqual(cur["event_status"], "open")     # 未送达不算等待认领
        # 断网恢复后重试
        worker.submit_event(eid)
        res = self._wait_result(worker)
        self.assertTrue(res["ok"])
        cur = self.em.get_event(eid)
        self.assertEqual(cur["notification_status"], "sent")
        self.assertEqual(cur["event_status"], "pending_ack")

    def _wait_result(self, worker, timeout=2.0):
        end = time.time() + timeout
        while time.time() < end:
            out = worker.drain_results()
            if out:
                return out[0]
            time.sleep(0.01)
        self.fail("通知线程没有返回结果")

    def test_pending_notifications_query(self):
        ev1 = self.em.create_event("sos", ts=1000.0)
        ev2 = self.em.create_event("checkin_missed", ts=1001.0)
        self.em.mark_notify_result(ev1["event_id"], False, error="offline")
        self.em.mark_notify_result(ev2["event_id"], True)
        pending = [e["event_id"] for e in self.em.pending_notifications()]
        self.assertEqual(pending, [ev1["event_id"]])


class CheckinConfigTest(unittest.TestCase):
    def test_parse_checkin_times(self):
        self.assertEqual(Config(checkin_times="7:30,21:15").checkin_times,
                         (7.5, 21.25))
        self.assertEqual(Config(checkin_times=(9, 20)).checkin_times, (9.0, 20.0))

    def test_configured_checkin_triggers_and_honest_text(self):
        cfg = Config(silence=20, answer_window=8, suppress_short=20,
                     checkin_times="7:30")
        g = Guardian(cfg, t0=0.0)
        log = []
        t = 0.0
        for minute in range(7 * 60, 7 * 60 + 40):
            pressed = (minute == 7 * 60 + 32)
            for k, text in g.update(t, seen=True, pressed=pressed,
                                    now_tod=float(minute * 60)):
                log.append((minute, k, text))
            t += 60.0
        kinds = [k for _, k, _ in log]
        self.assertIn("checkin", kinds)
        first = [m for m, k, _ in log if k == "checkin"][0]
        self.assertTrue(7 * 60 + 30 <= first <= 7 * 60 + 31)
        self.assertIn("checkin_ok", kinds)
        ok_text = [x for _, k, x in log if k == "checkin_ok"][0]
        self.assertIn("今日已完成主动确认", ok_text)
        self.assertNotIn("平安", ok_text)
        self.assertFalse(any(k == "escalate" for k in kinds))

    def test_missed_checkin_escalates_with_own_text(self):
        cfg = Config(silence=20, answer_window=8, suppress_short=20,
                     checkin_times="20:00")
        g = Guardian(cfg, t0=0.0)
        log = []
        t = 0.0
        for minute in range(19 * 60 + 55, 20 * 60 + 10):
            for k, text in g.update(t, seen=True, now_tod=float(minute * 60)):
                log.append((minute, k, text))
            t += 60.0
        esc = [x for _, k, x in log if k == "escalate"]
        self.assertTrue(esc)
        self.assertIn("今日尚未完成主动确认", esc[0])
        self.assertEqual(g.ask_kind, "checkin")


class FamilyCenterTest(unittest.TestCase):
    TOKEN = "test-token"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guardian_web_")
        self.em = event_manager.EventManager(os.path.join(self.tmp, "events.db"))
        self.srv = family_center.make_server(self.em, "127.0.0.1", 0, self.TOKEN)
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

    def test_page_and_auth(self):
        req = urllib.request.Request(self.base + "/",
                                     headers={"X-Guardian-Token": self.TOKEN})
        with urllib.request.urlopen(req, timeout=3) as r:
            html = r.read().decode("utf-8")
        self.assertIn("守护星 · 家庭事件中心", html)
        code, data = self._req("/api/state", token="wrong")
        self.assertEqual(code, 401)
        code, data = self._req("/api/state")
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])

    def test_family_flow_via_http(self):
        self.em.mark_checkin_ok()
        ev = self.em.create_event("sos", detail="老人按下了 SOS 红色求助键")
        eid = ev["event_id"]
        self.em.mark_notify_result(eid, True)
        code, data = self._req("/api/state")
        self.assertEqual(data["status_text"], event_manager.STATUS_TEXTS["event_open"])
        self.assertEqual(len(data["events"]), 1)
        # ① 我已收到通知
        code, data = self._req("/api/events/%s/ack" % eid, {"role": "primary"})
        self.assertEqual(code, 200)
        self.assertEqual(data["event"]["event_status"], "acknowledged")
        self.assertEqual(data["event"]["acknowledged_by"], "主联系人")
        # 仅收到不能关闭：空 action_taken 被拒
        code, data = self._req("/api/events/%s/close" % eid,
                               {"action_taken": "", "note": "老人安好"})
        self.assertEqual(code, 400)
        # 填了 action_taken 但还没点②/③ -> 仍被拒（不能把已收到当成已处理）
        code, data = self._req("/api/events/%s/close" % eid,
                               {"action_taken": "联系老人", "note": "老人安好"})
        self.assertEqual(code, 400)
        self.assertIn("②", data["error"])
        # ② 联系老人
        code, data = self._req("/api/events/%s/contact" % eid, {})
        self.assertEqual(code, 200)
        self.assertEqual(data["event"]["event_status"], "in_progress")
        self.assertEqual(data["event"]["action_taken"], "联系老人")
        # ③ 前往 / 已联系其他帮助人员
        code, data = self._req("/api/events/%s/enroute" % eid, {})
        self.assertEqual(code, 200)
        self.assertEqual(data["event"]["action_taken"], "前往/已联系其他帮助人员")
        # ⑤ 处理结果说明必填：填了动作但说明为空仍拒绝
        code, data = self._req("/api/events/%s/close" % eid,
                               {"action_taken": "联系老人", "note": "  "})
        self.assertEqual(code, 400)
        self.assertIn("处理结果说明", data["error"])
        # ④ 已确认处理结果（必须有处理动作 + 处理结果说明）
        code, data = self._req("/api/events/%s/close" % eid,
                               {"action_taken": "联系老人", "note": "老人已接电话，表示安好"})
        self.assertEqual(code, 200)
        self.assertEqual(data["event"]["event_status"], "closed")
        self.assertTrue(data["event"]["closed_at"])
        self.assertEqual(data["event"]["action_note"], "老人已接电话，表示安好")
        code, data = self._req("/api/events/EV-NOPE/ack", {"role": "primary"})
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
