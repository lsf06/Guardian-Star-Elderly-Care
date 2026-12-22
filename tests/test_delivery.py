# -*- coding: utf-8 -*-
"""第17周迁移回归：离线补发队列 + 双时间戳（不依赖硬件/网络）"""
import os
import sys
import tempfile
import unittest
from unittest import mock

SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(SRC, "src"))

import delivery  # noqa: E402


class QueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="delivery_")
        self.db = os.path.join(self.tmp, "q.db")
        self.q = delivery.DeliveryQueue(self.db)

    def test_enqueue_pending(self):
        self.q.enqueue("push", "测试内容")
        self.assertEqual(self.q.pending_count(), 1)
        self.assertIsNone(self.q.last_success())
        self.assertIn("本地已保存 1 条", self.q.dual_state()["text"])
        # 断电耐久：WAL + synchronous=FULL
        c = self.q._conn()
        try:
            self.assertEqual(c.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
            self.assertEqual(c.execute("PRAGMA synchronous").fetchone()[0], 2)
        finally:
            c.close()

    def test_mark_sent_live(self):
        ev = self.q.enqueue("push", "x", original_ts=1000)
        st = self.q.mark_sent(ev, sent_ts=1001)
        self.assertEqual(st, "live")
        self.assertEqual(self.q.pending_count(), 0)
        self.assertIsNotNone(self.q.last_success())

    def test_mark_sent_recovered(self):
        ev = self.q.enqueue("push", "x", original_ts=1000)
        st = self.q.mark_sent(ev, sent_ts=1045)
        self.assertEqual(st, "recovered")
        self.assertEqual(self.q.dual_state()["recovered"], 1)

    def test_failed_keeps_pending(self):
        ev = self.q.enqueue("push", "x")
        self.q.mark_failed(ev, "boom")
        self.assertEqual(self.q.pending_count(), 1)
        row = self.q.pending()[0]
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["last_error"], "boom")

    def test_flush_success_in_order(self):
        ids = [self.q.enqueue("push", "m%d" % i, original_ts=1000 + i) for i in range(3)]
        seen = []

        def sender(ev):
            seen.append(ev["id"])
            return True

        sent, failed, remaining = self.q.flush(sender)
        self.assertEqual((sent, failed, remaining), (3, 0, 0))
        self.assertEqual(seen, ids)

    def test_flush_failure_keeps_pending(self):
        self.q.enqueue("push", "x")
        sent, failed, remaining = self.q.flush(lambda ev: False)
        self.assertEqual((sent, failed, remaining), (0, 1, 1))

    def test_classify_boundary(self):
        # 2026-12-15：阈值 30s → 20s，边界断言同步下移（原 1029/1031 已不适用）
        self.assertEqual(delivery.classify_delivery(1000, 1019), "live")      # 19s <= 20
        self.assertEqual(delivery.classify_delivery(1000, 1021), "recovered")  # 21s > 20
        self.assertEqual(delivery.classify_delivery(1000, 1029), "recovered")  # 29s：本次改动新增的判定变化
        self.assertEqual(delivery.classify_delivery(0, 0), "live")


class VoiceIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="voice_delivery_")
        os.environ["GUARDIAN_DELIVERY_DB"] = os.path.join(self.tmp, "q.db")
        delivery._QUEUE = None
        import voice
        self.voice = voice

    def tearDown(self):
        delivery._QUEUE = None
        os.environ.pop("GUARDIAN_DELIVERY_DB", None)

    def test_no_channel_does_not_fake_send(self):
        with mock.patch.object(self.voice, "_push_channels", return_value=[]):
            self.assertFalse(self.voice.push_family("平安"))
        self.assertEqual(delivery.get_queue().pending_count(), 0)

    def test_success_marks_delivered(self):
        with mock.patch.object(self.voice, "_push_channels", return_value=[("x", "k")]), \
             mock.patch.object(self.voice, "_send_raw", return_value=(True, [])):
            self.assertTrue(self.voice.push_family("平安"))
        q = delivery.get_queue()
        self.assertEqual(q.pending_count(), 0)
        self.assertEqual(q.dual_state()["delivered"], 1)

    def test_failure_then_retry_same_event_id_is_idempotent(self):
        q = delivery.get_queue()
        with mock.patch.object(self.voice, "_push_channels", return_value=[("x", "k")]), \
             mock.patch.object(self.voice, "_send_raw", return_value=(False, ["boom"])) as send, \
             mock.patch.object(self.voice, "_push_record_failure", return_value=None):
            self.assertFalse(self.voice.push_family("异常", event_id="EV-1"))
        self.assertEqual(q.pending_count(), 1)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(q.find_by_event("EV-1")["status"], "pending")
        self.assertEqual(len(q.attempts_for_event("EV-1")), 1)

        with mock.patch.object(self.voice, "_push_channels", return_value=[("x", "k")]), \
             mock.patch.object(self.voice, "_send_raw", return_value=(True, [])) as send:
            self.assertTrue(self.voice.push_family("异常", event_id="EV-1"))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(q.pending_count(), 0)
        self.assertEqual(q.dual_state()["delivered"], 1)
        atts = q.attempts_for_event("EV-1")
        self.assertEqual(len(atts), 2)
        self.assertEqual([a["ok"] for a in atts], [0, 1])

        # 同一事件已送达后再次重试：不再发送，也不新增记录
        with mock.patch.object(self.voice, "_push_channels", return_value=[("x", "k")]), \
             mock.patch.object(self.voice, "_send_raw", return_value=(True, [])) as send:
            self.assertTrue(self.voice.push_family("异常", event_id="EV-1"))
        self.assertEqual(send.call_count, 0)
        self.assertEqual(q.dual_state()["delivered"], 1)
        self.assertEqual(len(q.attempts_for_event("EV-1")), 2)

    def test_failure_keeps_pending_until_flush(self):
        with mock.patch.object(self.voice, "_push_channels", return_value=[("x", "k")]), \
             mock.patch.object(self.voice, "_send_raw", return_value=(False, ["boom"])), \
             mock.patch.object(self.voice, "_push_record_failure", return_value=None):
            self.assertFalse(self.voice.push_family("异常"))
        q = delivery.get_queue()
        self.assertEqual(q.pending_count(), 1)
        # 幂等重试不再隐式补发别的 pending；显式 flush 仍可补发
        sent, failed, remaining = q.flush(lambda ev: True)
        self.assertEqual((sent, failed, remaining), (1, 0, 0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
