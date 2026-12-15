# -*- coding: utf-8 -*-
"""无人认领事件的本地周期提示。

主/备联系人均超时未认领的事件不会被自动关闭，但若家属端一直没人看，
设备端需要有本地提醒。本模块按固定间隔给出仍需提示的事件，
由 guardian_main 主循环用 unclaimed 语音播报（缺失时回退 sos.wav）。

提示时间去重只保存在内存：进程重启后会对仍无人认领的事件重新提示一次，
这是期望行为（重启后老人/邻居需要再次被提醒）。
"""
import time


class UnclaimedReminder:
    def __init__(self, manager, interval=600.0):
        self.manager = manager
        self.interval = float(interval)
        self._last = {}

    def due_events(self, now=None):
        """返回到期待提示的无人认领未关闭事件（按创建时间倒序）。"""
        now = float(now if now is not None else time.time())
        due = []
        open_ids = set()
        for ev in self.manager.open_events():
            if not ev.get("unclaimed"):
                continue
            open_ids.add(ev["event_id"])
            last = self._last.get(ev["event_id"])
            if last is None or now - last >= self.interval:
                due.append(ev)
        for eid in list(self._last):
            if eid not in open_ids:
                del self._last[eid]
        return due

    def mark_reminded(self, event_id, now=None):
        self._last[event_id] = float(now if now is not None else time.time())


def reminder_text(ev):
    return ("事件 %s 仍无人确认处理（主/备联系人均未认领）。"
            "请再次按红色求助键，或请邻居帮忙联系家人。") % ev["event_id"]
