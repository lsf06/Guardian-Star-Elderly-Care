# -*- coding: utf-8 -*-
"""回归测试：门磁 + 雷达的离家判定，防止 AWAY/HOME 抖动。

真机现象（2026-12-17 整机首跑）：门开超过 10 秒判 AWAY 后，下一帧雷达看到人
又把 mode 改回 HOME；门还开着，下一帧再次判 AWAY —— 日志反复打印
「判定为离家 / 判定已回家」。

约定（见 docs/工程风险与整改清单.md）：门开 + 雷达看不见人 >= away_confirm 才判离家；
门开着但雷达看得见人（开门通风）保持在 HOME，不受影响；AWAY 后雷达看到人不能把
门还开着的状态切回 HOME，只有关门才退出离家。
"""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from guardian import Config, Guardian  # noqa: E402


def kinds(events):
    return [k for k, _ in events]


class AwayNoFlapTest(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(silence=90, away_confirm=10)

    def test_door_open_with_radar_seen_stays_home(self):
        g = Guardian(self.cfg, t0=0.0)
        g.update(0.0, seen=True, door_open=False)
        evs = []
        for i in range(1, 31):
            evs += kinds(g.update(float(i), seen=True, door_open=True))
        self.assertNotIn("away", evs)
        self.assertNotIn("home", evs)
        self.assertEqual(g.mode, "HOME")

    def test_door_open_unseen_away_once_then_close_home(self):
        g = Guardian(self.cfg, t0=0.0)
        g.update(0.0, seen=True, door_open=False)
        evs = []
        for i in range(1, 21):
            evs += kinds(g.update(float(i), seen=False, door_open=True))
        self.assertEqual(evs.count("away"), 1)
        self.assertEqual(g.mode, "AWAY")
        # 门仍然开着，雷达突然看到人：不能切回 HOME，也不能再次 away
        evs2 = []
        for i in range(21, 31):
            evs2 += kinds(g.update(float(i), seen=True, door_open=True))
        self.assertEqual(evs2, [])
        self.assertEqual(g.mode, "AWAY")
        # 关门才退出离家，且只报一次
        evs3 = kinds(g.update(31.0, seen=True, door_open=False))
        self.assertEqual(evs3.count("home"), 1)
        self.assertEqual(g.mode, "HOME")

    def test_door_open_visible_then_unseen_needs_away_confirm(self):
        g = Guardian(self.cfg, t0=0.0)
        g.update(0.0, seen=True, door_open=False)
        # 门开着、人一直可见 30 秒：仍在 HOME
        for i in range(1, 31):
            g.update(float(i), seen=True, door_open=True)
        self.assertEqual(g.mode, "HOME")
        # 人离开视场 5 秒还不够 away_confirm：仍 HOME
        evs = []
        for i in range(31, 36):
            evs += kinds(g.update(float(i), seen=False, door_open=True))
        self.assertNotIn("away", evs)
        self.assertEqual(g.mode, "HOME")
        # 累计看不见满 10 秒才判 AWAY 一次
        for i in range(36, 46):
            evs += kinds(g.update(float(i), seen=False, door_open=True))
        self.assertEqual(evs.count("away"), 1)
        self.assertEqual(g.mode, "AWAY")

    def test_short_door_with_person_keeps_suppress(self):
        g = Guardian(self.cfg, t0=0.0)
        g.update(0.0, seen=True, door_open=False)
        g.update(1.0, seen=True, door_open=True)
        evs = kinds(g.update(3.0, seen=True, door_open=False))
        self.assertIn("short_door", evs)
        self.assertEqual(g.mode, "HOME")


if __name__ == "__main__":
    unittest.main(verbosity=2)
