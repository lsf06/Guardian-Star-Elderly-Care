# -*- coding: utf-8 -*-
"""SOS 独立性、音频打断、通知幂等与正常退出排空测试。

不依赖硬件/网络：GPIO、串口、语音进程都用本地模拟。
"""
import os
import sys
import tempfile
import threading
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import event_manager  # noqa: E402
import guardian_main   # noqa: E402
import notifier        # noqa: E402
import sos_service     # noqa: E402
import voice           # noqa: E402


def wait_until(pred, timeout=2.0, interval=0.01):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(interval)
    return pred()


class SosServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="guardian_sos_")
        self.db = os.path.join(self.tmp, "events.db")
        self.em = event_manager.EventManager(self.db)
        self.sent = []
        self.announced = []

        def sender(text, event_id=None):
            self.sent.append((text, event_id))
            return True

        self.nt = notifier.EventNotifier(self.em, sender=sender)
        self.worker = notifier.NotificationWorker(self.nt)

        def announce(text, kind, interrupt=False):
            self.announced.append((text, kind, interrupt))

        self.sos = sos_service.SosService(
            self.em, self.worker, announce, device_id="客厅设备", dedup_window=10.0)

    def tearDown(self):
        self.sos.close()
        self.worker.close(timeout=2.0)

    def test_sos_persists_without_radar_or_main_loop(self):
        # 没有串口、没有雷达主循环，红键仍需创建事件、落 SQLite、提交通知、本地播报
        self.assertTrue(self.sos.trigger(ts=1000.0))
        self.assertTrue(wait_until(lambda: len(self.em.open_events()) == 1))
        evs = self.em.open_events()
        self.assertEqual(evs[0]["event_type"], "sos")
        # 通知线程可能已经先一步把状态推进到 pending_ack，不依赖时序
        self.assertIn(evs[0]["event_status"], ("open", "pending_ack"))
        # 重启可读：新实例读同一个 SQLite 文件
        em2 = event_manager.EventManager(self.db)
        self.assertIsNotNone(em2.get_event(evs[0]["event_id"]))
        # 通知提交并写回结果
        self.assertTrue(wait_until(
            lambda: self.em.get_event(evs[0]["event_id"])["notification_status"] == "sent"))
        self.assertEqual(self.sent[0][1], evs[0]["event_id"])
        # 本地播报调用带 interrupt=True
        self.assertTrue(wait_until(lambda: bool(self.announced)))
        self.assertEqual(self.announced[0][1], "sos")
        self.assertTrue(self.announced[0][2])

    def test_sos_event_created_while_normal_speech_blocked(self):
        # 模拟主循环正被普通语音阻塞（独立线程里睡 3 秒）
        blocked_until = threading.Event()
        started = threading.Event()

        def slow_normal_speech():
            started.set()
            blocked_until.wait(3.0)

        t = threading.Thread(target=slow_normal_speech, daemon=True)
        t.start()
        started.wait(1.0)

        t0 = time.time()
        self.sos.trigger()
        self.assertTrue(wait_until(lambda: len(self.em.open_events()) == 1, timeout=1.0))
        self.assertLess(time.time() - t0, 1.0)
        # 普通播报仍未结束，SOS 事件已经落盘
        self.assertFalse(blocked_until.is_set())
        blocked_until.set()

    def test_duplicate_sos_press_single_event_single_push(self):
        self.sos.trigger(ts=1000.0)
        self.sos.trigger(ts=1000.5)
        self.sos.trigger(ts=1001.0)
        self.assertTrue(wait_until(lambda: len(self.sent) >= 1))
        time.sleep(0.2)
        sos_events = [e for e in self.em.list_events() if e["event_type"] == "sos"]
        self.assertEqual(len(sos_events), 1)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.announced), 1)

    def test_sos_offline_saves_event_and_retry_reuses_event(self):
        attempts = {"n": 0}

        def offline_then_online(text, event_id=None):
            attempts["n"] += 1
            return attempts["n"] >= 2

        self.nt.sender = offline_then_online
        self.sos.trigger(ts=1000.0)
        self.assertTrue(wait_until(lambda: len(self.em.open_events()) == 1))
        eid = self.em.open_events()[0]["event_id"]
        self.assertTrue(wait_until(
            lambda: self.em.get_event(eid)["notification_status"] == "failed"))
        # 网络恢复后按同一 event_id 重试
        self.worker.submit_event(eid)
        self.assertTrue(wait_until(
            lambda: self.em.get_event(eid)["notification_status"] == "sent"))
        self.assertEqual(attempts["n"], 2)
        # 事件没有因为重试产生第二条
        self.assertEqual(len(self.em.list_events()), 1)

    def test_announce_failure_does_not_lose_event_or_notification(self):
        def broken_announce(text, kind, interrupt=False):
            raise RuntimeError("speaker broken")

        sos = sos_service.SosService(self.em, self.worker, broken_announce,
                                     dedup_window=10.0)
        try:
            sos.trigger(ts=1000.0)
            self.assertTrue(wait_until(lambda: len(self.em.open_events()) == 1))
            eid = self.em.open_events()[0]["event_id"]
            self.assertTrue(wait_until(lambda: bool(self.sent)))
            self.assertEqual(self.sent[0][1], eid)
        finally:
            sos.close()


class AudioInterruptTest(unittest.TestCase):
    def test_sos_playback_interrupts_normal_playback(self):
        long_cmd = [sys.executable, "-c", "import time; time.sleep(5)"]
        short_cmd = [sys.executable, "-c", "pass"]
        result = {}

        def normal():
            result["normal"] = voice._run_player(long_cmd, interrupt=False, timeout=10)

        t = threading.Thread(target=normal, daemon=True)
        t.start()
        self.assertTrue(wait_until(
            lambda: voice._CURRENT.get("state") is not None, timeout=2.0))
        res_hi = voice._run_player(short_cmd, interrupt=True, timeout=5)
        t.join(3.0)
        self.assertEqual(res_hi, "ok")
        self.assertEqual(result.get("normal"), "interrupted")


class GuardianMainHelperTest(unittest.TestCase):
    def test_open_serial_failure_returns_none_instead_of_exit(self):
        self.assertIsNone(guardian_main.open_serial("COM_NOT_EXIST_9X", 256000, quiet=True))

    def test_retry_backoff_exponential_with_cap(self):
        # 默认封顶 60 秒：断网恢复联网后最多约 60 秒内自动补发
        self.assertEqual(guardian_main.retry_delay(0, 20), 20.0)
        self.assertEqual(guardian_main.retry_delay(1, 20), 20.0)
        self.assertEqual(guardian_main.retry_delay(2, 20), 40.0)
        self.assertEqual(guardian_main.retry_delay(3, 20), 60.0)
        self.assertEqual(guardian_main.retry_delay(20, 20), 60.0)
        # 显式传 --notify-retry-max 时按传入上限封顶
        self.assertEqual(guardian_main.retry_delay(20, 20, max_delay=300.0), 300.0)
        self.assertEqual(guardian_main.retry_delay(20, 20, 60.0), 60.0)

    def test_effective_retry_delay_caps_within_deadline(self):
        # 扫描间隔 1 秒、封顶 60 秒：退避最多排到 59 秒，加上 ≤1 秒扫描 → 最坏 ≤60 秒
        self.assertEqual(guardian_main.effective_retry_delay(1, 20), 20.0)
        self.assertEqual(guardian_main.effective_retry_delay(2, 20), 40.0)
        self.assertEqual(guardian_main.effective_retry_delay(3, 20), 59.0)
        self.assertEqual(guardian_main.effective_retry_delay(20, 20), 59.0)
        self.assertEqual(guardian_main.effective_retry_delay(20, 20, 60.0, 5.0), 55.0)
        self.assertEqual(guardian_main.effective_retry_delay(20, 20, 60.0, 0.0), 60.0)

    def test_no_restart_offline_recovery_resends_within_60s_not_repeated_after_restart(self):
        """补测边界：不重启、仅恢复联网 → 退避补发 ≤60 秒；补发后再重启不重复。

        用真实 EventManager + 网关判定的假时钟模拟主循环：每 1 秒扫描一次，
        退避基数 20 秒、封顶 60 秒（与 guardian_main 默认一致）。
        """
        tmp = tempfile.mkdtemp(prefix="guardian_resend_")
        db = os.path.join(tmp, "events.db")
        em = event_manager.EventManager(db)
        ev = em.create_event("sos", device_id="客厅设备", ts=0.0)
        eid, orig_created = ev["event_id"], ev["created_at"]
        em.mark_notify_result(eid, False, error="offline", ts=0.0)   # 断网首次失败
        scan, base, cap = 1.0, 20.0, 60.0
        network_up_at = 25.0
        sent_at = []
        success_at = None
        for step in range(0, 121):
            now = float(step) * scan
            for pending in em.pending_notifications():
                delay = guardian_main.effective_retry_delay(
                    pending["notify_attempts"], base, cap, scan)
                if now - pending["updated_ts"] >= delay:
                    # 第 1 次（t=20）网络还没恢复；t=60 网络已恢复且是重试 → 补发成功
                    ok = now >= network_up_at
                    em.mark_notify_result(
                        eid, ok, error="" if ok else "offline", ts=now)
                    sent_at.append(now)
                    if ok:
                        success_at = now
        self.assertIsNotNone(success_at)
        self.assertLessEqual(success_at - network_up_at, 60.0)
        self.assertEqual(sent_at, [20.0, 60.0])
        # 恢复后已受理：事件状态推进，原始编号与原始时间未变
        got = em.get_event(eid)
        self.assertEqual(got["notification_status"], "sent")
        self.assertEqual(got["event_status"], "pending_ack")
        self.assertEqual(got["event_id"], eid)
        self.assertEqual(got["created_at"], orig_created)

        # 模拟重启：新实例读同一个库；启动时“待补发”筛选不应再挑中它
        em2 = event_manager.EventManager(db)
        self.assertEqual(em2.pending_notifications(), [])
        restart_resubmit = [
            e for e in em2.open_events()
            if e["notification_status"] in ("pending", "failed", "retrying")]
        self.assertEqual(restart_resubmit, [])

        # 再模拟一次重启后立刻发生新一轮 tick：也不应把该事件重新提交出去
        submitted = []
        for e in em2.pending_notifications():
            submitted.append(e["event_id"])
        self.assertEqual(submitted, [])


class DemoRadarTest(unittest.TestCase):
    def test_read_demo_radar_file(self):
        tmp = tempfile.mkdtemp(prefix="guardian_demo_")
        path = os.path.join(tmp, "demo_radar.txt")
        self.assertIsNone(guardian_main.read_demo_radar(path))
        with open(path, "w", encoding="utf-8") as f:
            f.write("1\n")
        self.assertEqual(guardian_main.read_demo_radar(path), 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write("0\n")
        self.assertEqual(guardian_main.read_demo_radar(path), 0)


class WorkerShutdownTest(unittest.TestCase):
    def test_close_drains_queued_jobs_before_exit(self):
        calls = []

        class FakeNotifier:
            def send_text(self, text):
                time.sleep(0.05)
                calls.append(text)
                return True

        w = notifier.NotificationWorker(FakeNotifier())
        for i in range(3):
            self.assertTrue(w.submit_text("m%d" % i))
        self.assertTrue(w.close(timeout=2.0))
        self.assertEqual(calls, ["m0", "m1", "m2"])
        self.assertFalse(w.submit_text("late"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
