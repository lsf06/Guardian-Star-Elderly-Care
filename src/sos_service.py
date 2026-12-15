# -*- coding: utf-8 -*-
"""红键 SOS 独立服务：不依赖雷达串口、不依赖主循环空闲、不依赖网络。

设计：
  - GPIO 按键回调只调用 trigger() 入队，立即返回；
  - 独立工作线程负责创建事件（先落 SQLite）、提交通知、本地语音反馈；
  - 已有未关闭 SOS，或距上次建单不足 dedup_window 秒的重复按键不再新建事件、
    不重复推送；
  - 本地 SOS 播报用 interrupt=True 打断正在播放的普通语音。
"""
import queue
import threading
import time

SOS_TEXT = "紧急求助！请帮帮这位老人，请帮忙拨打 120 或联系家属！"


class SosService:
    def __init__(self, manager, worker, announce, device_id="客厅设备",
                 dedup_window=10.0, clock=None, logger=print):
        self._manager = manager
        self._worker = worker
        self._announce = announce
        self._device_id = device_id
        self._dedup_window = float(dedup_window)
        self._clock = clock or time.time
        self._logger = logger
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._last_created_ts = 0.0
        self._closed = False
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="sos-worker")
        self._thread.start()

    def trigger(self, ts=None):
        """由按键回调调用：只入队，不做磁盘/网络/音频操作。"""
        if self._closed:
            return False
        self._queue.put(float(ts) if ts is not None else float(self._clock()))
        return True

    def _handle(self, ts):
        with self._lock:
            open_sos = [e for e in self._manager.open_events()
                        if e["event_type"] == "sos"]
            if open_sos:
                self._logger("[SOS] 已有未关闭 SOS 事件 %s，不重复建单/推送"
                             % open_sos[0]["event_id"])
                return None
            if self._last_created_ts and ts - self._last_created_ts < self._dedup_window:
                self._logger("[SOS] %.1f 秒内重复按键，忽略重复事件"
                             % (ts - self._last_created_ts))
                return None
            ev = self._manager.create_event(
                "sos", detail="老人按下了 SOS 红色求助键",
                device_id=self._device_id, ts=ts)
            self._last_created_ts = ts
        self._logger("[SOS] 事件 %s 已创建并落盘" % ev["event_id"])
        try:
            self._worker.submit_event(ev["event_id"])
        except Exception as e:  # noqa: BLE001
            self._logger("[SOS] 提交通知异常：%s" % e)
        try:
            self._announce(SOS_TEXT, "sos", True)
        except Exception as e:  # noqa: BLE001
            # 播报失败不影响已落盘事件与通知
            self._logger("[SOS] 本地播报异常：%s" % e)
        return ev

    def _run(self):
        while True:
            ts = self._queue.get()
            if ts is None:
                return
            try:
                self._handle(ts)
            except Exception as e:  # noqa: BLE001
                self._logger("[SOS] 处理异常：%r" % (e,))

    def close(self, timeout=2.0):
        if self._closed:
            return
        self._closed = True
        self._queue.put(None)
        self._thread.join(timeout)
