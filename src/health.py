# -*- coding: utf-8 -*-
"""设备心跳客户端：让家属端/服务端能区分「设备离线」与「老人异常」。

两种模式：
  - 本地模式（默认）：设备端与家属端共享同一个 SQLite 事件库，
    HeartbeatClient 直接写 device_health 表；家属端按心跳超时判定 DEVICE_OFFLINE。
  - HTTP 模式：设备与家属端不在同一台机器时，向 /api/heartbeat POST 心跳。

心跳失败只记录、不抛异常、不影响 SOS 与本地主动确认。
"""
import json
import threading
import time
import urllib.request

DEFAULT_INTERVAL = 15.0


class HeartbeatClient:
    def __init__(self, manager=None, device_id="客厅设备", interval=DEFAULT_INTERVAL,
                 url=None, token="", boot_count=None, boot_at=None):
        self.manager = manager
        self.device_id = device_id
        self.interval = float(interval)
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.boot_count = boot_count
        self.boot_at = boot_at
        self.last_error = ""
        self.last_ok_ts = 0.0
        self._stop = threading.Event()
        self._thread = None

    def beat_once(self, radar_ok=True, note="", ts=None):
        """发送一次心跳；返回是否成功。任何异常都被吞掉并记入 last_error。"""
        now = float(ts if ts is not None else time.time())
        try:
            if self.url:
                body = json.dumps({
                    "device_id": self.device_id,
                    "radar_ok": bool(radar_ok),
                    "note": note[:200],
                    "boot_count": self.boot_count,
                    "boot_at": self.boot_at,
                    "ts": now,
                }, ensure_ascii=False).encode("utf-8")
                headers = {"Content-Type": "application/json"}
                if self.token:
                    headers["X-Guardian-Token"] = self.token
                req = urllib.request.Request(
                    self.url + "/api/heartbeat", data=body, headers=headers, method="POST")
                with urllib.request.urlopen(req, timeout=5) as r:
                    if r.status != 200:
                        raise RuntimeError("HTTP %s" % r.status)
                ok = True
            elif self.manager is not None:
                self.manager.record_heartbeat(
                    self.device_id, ts=now, radar_ok=radar_ok, note=note,
                    boot_at=self.boot_at, boot_count=self.boot_count)
                ok = True
            else:
                raise RuntimeError("未配置 manager 或 url")
            self.last_error = ""
            self.last_ok_ts = now
            return ok
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)
            return False

    def start(self, radar_ok_provider=None):
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()

        def run():
            while not self._stop.is_set():
                try:
                    radar_ok, note = True, ""
                    if radar_ok_provider is not None:
                        val = radar_ok_provider()
                        if isinstance(val, tuple):
                            radar_ok, note = val
                        else:
                            radar_ok = bool(val)
                    self.beat_once(radar_ok=radar_ok, note=note)
                except Exception as e:  # noqa: BLE001
                    self.last_error = str(e)
                self._stop.wait(self.interval)

        self._thread = threading.Thread(target=run, daemon=True, name="heartbeat-client")
        self._thread.start()

    def stop(self, timeout=2.0):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
