# -*- coding: utf-8 -*-
"""事件通知：把事件账本里的通知真正发出去，并把结果写回事件。

区分三件事（不能混）：
  1. 通知请求成功（平台已受理）-> notification_status = sent
  2. 家属确认收到 -> acknowledged
  3. 事件关闭 -> 必须有 action_taken
本模块只负责第 1 件。没配推送通道时 sender 返回 False，事件保持
notification_status = failed，本地会明确播报「通知未成功发送」。
"""
import inspect
import os
import queue
import threading
import time

from event_manager import EVENT_TITLES

# 事件创建后超过这个秒数才发给家属，就在文案里标「补发｜原始时间」，
# 避免断网很久后恢复时，把旧的求助提醒当成刚刚发生的新事件。
# 与 delivery.RECOVERED_DELAY_S（20 秒）同口径。
LATE_NOTIFY_S = 20.0


def public_page_url():
    """返回外网处理页入口（只取协议+主机，不含 token/查询串）；未配置或非 http(s) 返回空。"""
    raw = (os.environ.get("GUARDIAN_PUBLIC_URL") or "").strip()
    if not raw:
        return ""
    raw = raw.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if not raw.startswith(("https://", "http://")):
        return ""
    if len(raw) <= len("https://"):
        return ""
    return raw


def event_message(ev, to_backup=False, backup_independent=True, late=False):
    title = EVENT_TITLES.get(ev["event_type"], ev["event_type"])
    hhmm = ev["created_at"][11:16] if len(ev["created_at"]) >= 16 else ""
    if to_backup and backup_independent:
        prefix = "【备用联系人｜主联系人超时未认领】"
    elif to_backup:
        prefix = "【备用联系人｜主联系人超时未认领｜未配置独立备用通道，经主通道重发】"
    else:
        prefix = ""
    late_prefix = ("【补发｜原始时间 %s，非实时】" % (hhmm or "未知")) if late else ""
    if ev["event_type"] == "sos":
        body = "老人按下了红色求助键，请立即联系老人；如无应答请拨打 120。"
    elif ev["event_type"] == "checkin_missed":
        body = "老人在约定时间未按键回应主动确认，请联系老人核实。"
    elif ev["event_type"] == "radar_anomaly":
        body = "雷达较长时间未观测到老人且门未开，请语音确认老人是否安好（这是异常迹象，非跌倒判定）。"
    else:
        body = "设备当前故障，无法提供有效观测，请检查设备。"
    text = "%s%s【%s】%s %s（事件 %s）。处理结果请在家庭事件中心记录。" % (
        prefix, late_prefix, title, ev["device_id"], body, ev["event_id"])
    page = public_page_url()
    if page:
        # 只附不含 token 的入口；token 仍只放 ~/guardian.env，绝不写进推送/日志。
        text += " 处理页入口（不含 token，需另配访问 token）：%s/。" % page
    return text


class EventNotifier:
    def __init__(self, manager, sender=None):
        self.manager = manager
        self._default_sender = sender is None
        if sender is None:
            from voice import push_family
            sender = push_family
        self.sender = sender

    def _call_sender(self, text, event_id, to_backup=False):
        """调用发送器。默认sender支持to_backup；测试自定义sender可只收event_id。"""
        if self._default_sender:
            return self.sender(text, event_id=event_id, to_backup=to_backup)
        try:
            params = inspect.signature(self.sender).parameters
            accepts = ("to_backup" in params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()))
        except (TypeError, ValueError):
            accepts = False
        if accepts:
            return self.sender(text, event_id=event_id, to_backup=to_backup)
        return self.sender(text, event_id=event_id)

    def _backup_independent(self):
        if not self._default_sender:
            return True
        try:
            from voice import channel_summary
            return bool(channel_summary().get("backup_configured"))
        except Exception:  # noqa: BLE001
            return False

    def send(self, event_id, to_backup=False, ts=None):
        """发送一次并写回结果。返回 (ok, error)。

        传给发送层的 event_id 是投递幂等键：备用通知用 `事件ID#backup`，
        避免同一事件的主通知已送达后把备用通知误判为重复而跳过。
        """
        ev = self.manager.get_event(event_id)
        if ev is None or ev["event_status"] == "closed":
            return False, "event not found or closed"
        backup_independent = self._backup_independent() if to_backup else True
        # 主通知超过 20 秒才发出 → 标记「补发｜原始时间」，不冒充实时；
        # 备用联系人是超时升级后的首次通知，不是补发，不加此标记。
        now_for_late = float(ts) if ts is not None else time.time()
        late = bool((not to_backup) and ev["created_ts"]
                    and (now_for_late - float(ev["created_ts"])) > LATE_NOTIFY_S)
        text = event_message(ev, to_backup=to_backup,
                             backup_independent=backup_independent, late=late)
        notify_key = event_id if not to_backup else "%s#backup" % event_id
        try:
            ok = bool(self._call_sender(text, notify_key, to_backup=to_backup))
            err = ""
        except Exception as e:  # noqa: BLE001
            ok, err = False, str(e)
        self.manager.mark_notify_result(event_id, ok, error=err, ts=ts,
                                        to_backup=to_backup)
        return ok, err

    def send_message(self, msg_id, ts=None):
        """发送主动确认完成等账本内非事件消息（family_messages）。"""
        msg = self.manager.get_message(msg_id)
        if msg is None:
            return False, "message not found"
        if msg["status"] == "sent":
            return True, ""
        notify_key = "MSG-%s" % msg["msg_key"]
        try:
            ok = bool(self._call_sender(msg["text"], notify_key))
            err = ""
        except Exception as e:  # noqa: BLE001
            ok, err = False, str(e)
        self.manager.mark_message_result(msg_id, ok, error=err, ts=ts)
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
        self._closed = False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="notification-worker")
        self._thread.start()

    def submit_event(self, event_id, to_backup=False):
        key = ("event", event_id, bool(to_backup))
        with self._lock:
            if self._closed or key in self._inflight:
                return False
            self._inflight.add(key)
        self.jobs.put(("event", event_id, bool(to_backup)))
        return True

    def submit_message(self, msg_id):
        key = ("message", msg_id)
        with self._lock:
            if self._closed or key in self._inflight:
                return False
            self._inflight.add(key)
        self.jobs.put(("message", msg_id, None))
        return True

    def submit_text(self, text):
        with self._lock:
            if self._closed:
                return False
        self.jobs.put(("text", text, None))
        return True

    def drain_results(self):
        out = []
        while True:
            try:
                out.append(self.results.get_nowait())
            except queue.Empty:
                return out

    def close(self, timeout=5.0):
        """停止接收新任务，按 FIFO 排空已入队任务后退出线程（尽力而为）。

        进程正常退出前调用，避免 daemon 线程里排队的通知被直接丢掉。
        单个任务超过 timeout 时线程仍为 daemon，不会无限阻塞退出。
        """
        with self._lock:
            if self._closed:
                return True
            self._closed = True
        self.jobs.put((None, None, None))
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self):
        while True:
            kind, arg, extra = self.jobs.get()
            if kind is None:
                return
            if kind == "text":
                try:
                    self.notifier.send_text(arg)
                except Exception:  # noqa: BLE001
                    pass
                continue
            if kind == "message":
                msg_id = arg
                try:
                    ok, err = self.notifier.send_message(msg_id)
                    self.results.put({
                        "kind": "message", "msg_id": msg_id,
                        "ok": ok, "error": err,
                    })
                except Exception as e:  # noqa: BLE001
                    self.results.put({
                        "kind": "message", "msg_id": msg_id,
                        "ok": False, "error": str(e),
                    })
                finally:
                    with self._lock:
                        self._inflight.discard(("message", msg_id))
                continue
            event_id, to_backup = arg, extra
            try:
                ev = self.notifier.manager.get_event(event_id)
                if ev is not None and ev["event_status"] != "closed" and \
                        to_backup is False and ev["notification_status"] in ("failed", "retrying"):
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
                    self._inflight.discard(("event", event_id, bool(to_backup)))
