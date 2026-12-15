# -*- coding: utf-8 -*-
"""事件通知：把事件账本里的通知真正发出去，并把结果写回事件。

区分三件事（不能混）：
  1. 通知请求成功（平台已受理）-> notification_status = sent
  2. 家属确认收到 -> acknowledged
  3. 事件关闭 -> 必须有 action_taken
本模块只负责第 1 件。没配推送通道时 sender 返回 False，事件保持
notification_status = failed，本地会明确播报「通知未成功发送」。
"""
import queue
import threading

from event_manager import EVENT_TITLES


def event_message(ev, to_backup=False):
    title = EVENT_TITLES.get(ev["event_type"], ev["event_type"])
    hhmm = ev["created_at"][11:16] if len(ev["created_at"]) >= 16 else ""
    prefix = "【备用联系人｜主联系人超时未认领】" if to_backup else ""
    if ev["event_type"] == "sos":
        body = "老人按下了红色求助键，请立即联系老人；如无应答请拨打 120。"
    elif ev["event_type"] == "checkin_missed":
        body = "老人在约定时间未按键回应主动确认，请联系老人核实。"
    elif ev["event_type"] == "radar_anomaly":
        body = "雷达较长时间未观测到老人且门未开，请语音确认老人是否安好（这是异常迹象，非跌倒判定）。"
    else:
        body = "设备当前故障，无法提供有效观测，请检查设备。"
    return "%s【%s】%s %s（事件 %s）。处理结果请在家庭事件中心记录。" % (
        prefix, title, ev["device_id"], body, ev["event_id"])


class EventNotifier:
    def __init__(self, manager, sender=None):
        self.manager = manager
        if sender is None:
            from voice import push_family
            sender = push_family
        self.sender = sender

    def send(self, event_id, to_backup=False, ts=None):
        """发送一次并写回结果。返回 (ok, error)。"""
        ev = self.manager.get_event(event_id)
        if ev is None or ev["event_status"] == "closed":
            return False, "event not found or closed"
        text = event_message(ev, to_backup=to_backup)
        try:
            ok = bool(self.sender(text))
            err = ""
        except Exception as e:  # noqa: BLE001
            ok, err = False, str(e)
        self.manager.mark_notify_result(event_id, ok, error=err, ts=ts)
        return ok, err

    def send_text(self, text):
        try:
            return bool(self.sender(text))
        except Exception:
            return False


class NotificationWorker:
    """后台通知线程：推送可能耗时数秒，不能阻塞 SOS 事件创建与本地反馈。"""

    def __init__(self, notifier):
        self.notifier = notifier
        self.jobs = queue.Queue()
        self.results = queue.Queue()
        self._lock = threading.Lock()
        self._inflight = set()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def submit_event(self, event_id, to_backup=False):
        key = (event_id, bool(to_backup))
        with self._lock:
            if key in self._inflight:
                return False
            self._inflight.add(key)
        self.jobs.put(("event", event_id, bool(to_backup)))
        return True

    def submit_text(self, text):
        self.jobs.put(("text", text, None))

    def drain_results(self):
        out = []
        while True:
            try:
                out.append(self.results.get_nowait())
            except queue.Empty:
                return out

    def _run(self):
        while True:
            kind, arg, extra = self.jobs.get()
            if kind == "text":
                self.notifier.send_text(arg)
                continue
            event_id, to_backup = arg, extra
            try:
                ev = self.notifier.manager.get_event(event_id)
                if ev is not None and ev["event_status"] != "closed" and \
                        extra is False and ev["notification_status"] in ("failed", "retrying"):
                    self.notifier.manager.mark_retrying(event_id)
                ok, err = self.notifier.send(event_id, to_backup=to_backup)
                self.results.put({
                    "event_id": event_id,
                    "event_type": ev["event_type"] if ev else "",
                    "to_backup": to_backup,
                    "ok": ok,
                    "error": err,
                })
            except Exception as e:  # noqa: BLE001
                self.results.put({
                    "event_id": event_id, "event_type": "", "to_backup": to_backup,
                    "ok": False, "error": str(e),
                })
            finally:
                with self._lock:
                    self._inflight.discard((event_id, bool(to_backup)))
