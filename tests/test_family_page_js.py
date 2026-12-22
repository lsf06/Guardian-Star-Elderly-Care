# -*- coding: utf-8 -*-
"""回归测试：家属端页面脚本的 onclick 引号转义必须保留。

2026-12-17 真机现象：页面一直显示「加载中…」。原因是 PAGE 普通三引号字符串把
`\'` 吃成 `'`，渲染出的 JS 变成 onclick="act('' + esc(ev.event_id) + '','ack')"，
浏览器 SyntaxError，refresh() 不会执行。修复：PAGE 改为 raw 字符串 r\"\"\"...\"\"\"。
"""
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import family_center  # noqa: E402


class FamilyPageJsTest(unittest.TestCase):
    def test_onclick_escapes_survive_rendering(self):
        m = re.search(r"<script>(.*?)</script>", family_center.PAGE, re.S)
        self.assertIsNotNone(m)
        js = m.group(1)
        self.assertNotIn('onclick="act(\'\'', js,
                         "渲染后的 JS 引号转义丢失，onclick 会报 SyntaxError")
        self.assertIn('onclick="act(\\\'\'', js,
                      "渲染后的 JS 应保留 \\' 转义")

    def test_three_stage_buttons_require_ack_and_response(self):
        js = re.search(r"<script>(.*?)</script>", family_center.PAGE, re.S).group(1)
        self.assertIn("ev.contacted_at || ev.enroute_at", js)
        self.assertIn("handled_to_close", js)
        self.assertIn("closed || !acked || !handled", js)
        self.assertIn("closed || !acked)", js)
        self.assertIn("平台已受理", family_center.PAGE)
        self.assertIn("≠ 家属已读", family_center.PAGE)
        self.assertIn("三阶段", family_center.__doc__)

    def test_close_dialog_requires_action_and_result_note(self):
        js = re.search(r"<script>(.*?)</script>", family_center.PAGE, re.S).group(1)
        self.assertIn("处理结果说明（必填）", js)
        self.assertIn("处理动作不能为空", js)
        self.assertIn("处理结果说明不能为空", js)
        # 处理动作不再预填“联系老人”，必须家属自己填写真实动作
        self.assertIn("其他（需先点②或③记录响应）', '');", js)
        self.assertNotIn("其他（需先点②或③记录响应）', '联系老人');", js)
        # 后端校验：必须填写处理结果说明
        self.assertIn("处理结果说明", family_center.__doc__)
        with open(os.path.join(ROOT, "src", "event_manager.py"), encoding="utf-8") as f:
            self.assertIn("必须填写处理结果说明", f.read())


if __name__ == "__main__":
    unittest.main(verbosity=2)
