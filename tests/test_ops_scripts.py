# -*- coding: utf-8 -*-
"""运维脚本回归：cpolar 配置改写 / 三阶段自动验证 / 补发真机补测辅助 / helper 菜单与安全清理。

均为本地离线测试，不连树莓派、不真的操作 iptables/systemctl。
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

import event_manager  # noqa: E402
import family_center  # noqa: E402
import notifier       # noqa: E402


def _load(rel, name):
    path = os.path.join(ROOT, rel)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


cpolar_config = _load("deploy/cpolar_config.py", "deploy_cpolar_config")
verify_family_flow = _load("tools/verify_family_flow.py", "tool_verify_family_flow")
verify_ab = _load("tools/verify_ab_resend.py", "tool_verify_ab_resend")


SAMPLE_2 = """authtoken: dummy-token-not-real
region: cn
tunnels:
  web:
    proto: http
    addr: 8080
  ssh:
    proto: tcp
    addr: 22
"""

SAMPLE_4 = """authtoken: dummy-token-not-real
tunnels:
    ssh:
        proto: tcp
        addr: 22
    other:
        proto: http
        addr: 8080
"""


class TestCpolarConfig(unittest.TestCase):
    def test_keep_http_drop_ssh(self):
        out, info = cpolar_config.transform(SAMPLE_2, port=8080)
        self.assertEqual(info["removed"], ["ssh"])
        self.assertEqual(info["added"], [])
        self.assertIn("web", info["kept"])
        self.assertIn("authtoken: dummy-token-not-real", out)
        self.assertIn("addr: 8080", out)
        self.assertNotIn("ssh:", out)
        self.assertNotIn("addr: 22", out)
        self.assertTrue(cpolar_config.has_authtoken(out))

    def test_add_family_when_no_http8080(self):
        txt = ("authtoken: t\n"
               "tunnels:\n"
               "  ssh:\n"
               "    proto: tcp\n"
               "    addr: 22\n")
        out, info = cpolar_config.transform(txt, port=8080)
        self.assertEqual(info["removed"], ["ssh"])
        self.assertEqual(info["added"], ["family"])
        self.assertIn("family:", out)
        self.assertIn("proto: http", out)
        self.assertIn("addr: 8080", out)
        self.assertNotIn("ssh", out)
        self.assertTrue(out.endswith("\n"))

    def test_subdomain_applied_to_http_tunnel(self):
        out, info = cpolar_config.transform(SAMPLE_2, port=8080, subdomain="myfixed")
        self.assertIn("subdomain: myfixed", out)
        self.assertIn("addr: 8080", out)
        self.assertNotIn("addr: 22", out)
        # 只应有 1 个 subdomain，且在 http 隧道内
        self.assertEqual(out.count("subdomain:"), 1)

    def test_four_space_indent_supported(self):
        out, info = cpolar_config.transform(SAMPLE_4, port=8080)
        self.assertIn("other", info["kept"])
        self.assertEqual(info["removed"], ["ssh"])
        self.assertNotIn("ssh", out)
        self.assertIn("addr: 8080", out)

    def test_no_tunnels_section_appended(self):
        out, info = cpolar_config.transform("authtoken: t\nregion: cn\n", port=8080)
        self.assertEqual(info["added"], ["family"])
        self.assertIn("tunnels:", out)
        self.assertIn("addr: 8080", out)

    def test_has_authtoken_detection(self):
        self.assertTrue(cpolar_config.has_authtoken("authtoken: abc\n"))
        self.assertFalse(cpolar_config.has_authtoken("tunnels:\n  web:\n"))


class TestVerifyFamilyFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "events.db")
        self.em = event_manager.EventManager(self.db)
        self.eid = self.em.create_event("sos", device_id="客厅设备", ts=time.time())["event_id"]
        self.em.mark_notify_result(self.eid, True, ts=time.time())
        self.token = "test-token-local"
        self.srv = family_center.make_server(self.em, "127.0.0.1", 0, self.token, "")
        self.port = self.srv.server_address[1]
        self.base = "http://127.0.0.1:%d" % self.port
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.tmp.cleanup()

    def test_flow_passes_and_closes_with_note_required(self):
        lines = []
        res = verify_family_flow.verify(self.base, self.token, self.eid,
                                        action="联系老人", note="老人已接电话，表示安好",
                                        out=lines.append)
        self.assertTrue(res["ok"], "\n".join(lines))
        ev = self.em.get_event(self.eid)
        self.assertEqual(ev["event_status"], "closed")
        self.assertEqual(ev["action_taken"], "联系老人")
        self.assertEqual(ev["action_note"], "老人已接电话，表示安好")
        self.assertTrue(ev["acknowledged_at"] and ev["contacted_at"] and ev["closed_at"])
        joined = "\n".join(lines)
        self.assertIn("结果说明留空被拒绝（后端 400）", joined)
        self.assertIn("三阶段时间与处理动作/说明分别落库", joined)

        # 访问日志脱敏：?token=... 不得明文写进 stderr/journal
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            with urllib.request.urlopen(self.base + "/?token=" + self.token, timeout=3) as r:
                r.read()
        logs = err.getvalue()
        self.assertNotIn(self.token, logs)
        self.assertIn("token=***", logs)

        # 启动输出不得打印 token
        out = io.StringIO()

        class _FakeSrv:
            def serve_forever(self):
                raise KeyboardInterrupt()

            def server_close(self):
                pass

        argv = ["family_center.py", "--host", "127.0.0.1", "--port", "18080",
                "--token", "secret-start-token", "--db",
                os.path.join(self.tmp.name, "startup.db")]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(family_center, "make_server", return_value=_FakeSrv()), \
                contextlib.redirect_stdout(out):
            family_center.main()
        self.assertNotIn("secret-start-token", out.getvalue())
        self.assertIn("http://127.0.0.1:18080/", out.getvalue())

    def test_wrong_token_fails(self):
        lines = []
        res = verify_family_flow.verify(self.base, "wrong-token", self.eid,
                                        out=lines.append)
        self.assertFalse(res["ok"])
        self.assertIn("HTTP 401", "\n".join(lines))

    def test_load_token_from_explicit_and_envfile(self):
        self.assertEqual(verify_family_flow.load_token("abc"), "abc")
        envp = os.path.join(self.tmp.name, "guardian.env")
        with open(envp, "w", encoding="utf-8") as f:
            f.write("GUARDIAN_FAMILY_TOKEN=fromenvfile\nOTHER=1\n")
        old_home = os.environ.get("HOME")
        old_profile = os.environ.get("USERPROFILE")
        os.environ["HOME"] = self.tmp.name
        os.environ["USERPROFILE"] = self.tmp.name
        os.environ.pop("GUARDIAN_FAMILY_TOKEN", None)
        try:
            self.assertEqual(verify_family_flow.load_token(""), "fromenvfile")
        finally:
            if old_home is not None:
                os.environ["HOME"] = old_home
            if old_profile is not None:
                os.environ["USERPROFILE"] = old_profile
            os.environ.pop("GUARDIAN_FAMILY_TOKEN", None)


class TestVerifyAbHelpers(unittest.TestCase):
    def test_late_resend_text_has_prefix(self):
        ev = {"event_type": "sos", "created_at": "2026-12-22T14:40:11",
              "device_id": "客厅设备", "event_id": "EV-20261222-144011-009512"}
        txt = verify_ab.expected_resend_text(ev, late=True)
        self.assertTrue(txt.startswith("【补发｜原始时间 14:40，非实时】"), txt)
        self.assertIn("EV-20261222-144011-009512", txt)
        live = verify_ab.expected_resend_text(ev, late=False)
        self.assertNotIn("补发", live)

    def test_new_sos_after_detects_only_new(self):
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "events.db")
            em = event_manager.EventManager(db)
            e1 = em.create_event("sos", ts=1000.0)["event_id"]
            self.assertEqual(verify_ab.new_sos_after(db, set())["event_id"], e1)
            self.assertIsNone(verify_ab.new_sos_after(db, {e1}))
            e2 = em.create_event("sos", ts=2000.0)["event_id"]
            self.assertEqual(verify_ab.new_sos_after(db, {e1})["event_id"], e2)

    def test_prefix_uses_notifier_same_rule(self):
        # 与 notifier 的 LATE_NOTIFY_S / 前缀文案保持单一来源
        self.assertEqual(verify_ab.LATE_NOTIFY_S, notifier.LATE_NOTIFY_S)
        ev = {"event_type": "sos", "created_at": "2026-12-22T09:05:00",
              "device_id": "客厅设备", "event_id": "EV-X"}
        direct = notifier.event_message(ev, late=True)
        self.assertEqual(verify_ab.expected_resend_text(ev, True), direct)
        # 附外网处理页入口时只带协议+主机，不带 query/token
        with mock.patch.dict(os.environ, {"GUARDIAN_PUBLIC_URL": ""}):
            self.assertNotIn("处理页入口", notifier.event_message(ev))
        with mock.patch.dict(os.environ, {
                "GUARDIAN_PUBLIC_URL": "https://example.cpolar.top/?token=SHOULD_NOT_LEAK#x"}):
            msg = notifier.event_message(ev)
            self.assertIn("处理页入口（不含 token，需另配访问 token）：https://example.cpolar.top/。", msg)
            self.assertNotIn("SHOULD_NOT_LEAK", msg)
            self.assertNotIn("token=", msg)

    def test_test_a_flow_with_stubbed_network(self):
        """桩掉 iptables，模拟按红键→断网失败→恢复→≤60s补发，验证 test_a 判定逻辑。"""
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "events.db")
            event_manager.EventManager(db)  # 先初始化事件库（真机上事件库已存在）
            flags = {"blocked": False}
            lines = []

            def fake_block():
                flags["blocked"] = True

            def fake_unblock():
                was = flags["blocked"]
                flags["blocked"] = False
                return 1 if was else 0

            def actor():
                end = time.time() + 5
                while not flags["blocked"] and time.time() < end:
                    time.sleep(0.05)
                em = event_manager.EventManager(db)
                ev = em.create_event("sos", device_id="客厅设备", ts=time.time())
                em.mark_notify_result(ev["event_id"], False, error="offline")
                end = time.time() + 5
                while flags["blocked"] and time.time() < end:
                    time.sleep(0.05)
                time.sleep(0.2)
                # 用 +25 秒时间戳模拟“超过 20 秒才补发”，覆盖【补发】前缀校验分支
                em.mark_notify_result(ev["event_id"], True, ts=time.time() + 25.0)

            t = threading.Thread(target=actor, daemon=True)
            with mock.patch.object(verify_ab, "block_443", fake_block), \
                 mock.patch.object(verify_ab, "unblock_443", fake_unblock), \
                 mock.patch.object(verify_ab, "is_blocked", lambda: flags["blocked"]):
                t.start()
                ok, eid = verify_ab.test_a(db, key_timeout=5.0, max_resend=60.0,
                                           out=lines.append)
                t.join(timeout=3)
            joined = "\n".join(lines)
            self.assertTrue(ok, joined)
            self.assertTrue(eid.startswith("EV-"), joined)
            self.assertIn("恢复联网后 ≤60 秒内自动补发", joined)
            self.assertIn("补发文案带【补发｜原始时间 HH:MM，非实时】", joined)
            self.assertIn("通知尝试次数增加", joined)

    def test_test_b_no_duplicate_after_restart(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "events.db")
            em = event_manager.EventManager(db)
            ev = em.create_event("sos", ts=time.time())
            em.mark_notify_result(ev["event_id"], True)
            lines = []

            class _R:
                returncode = 0
                stdout = "active\n"
                stderr = ""

            with mock.patch.object(verify_ab, "_run", lambda *a, **k: _R()):
                ok = verify_ab.test_b(db, ev["event_id"], wait_s=0, out=lines.append)
            joined = "\n".join(lines)
            self.assertTrue(ok, joined)
            self.assertIn("通知受理时间未变", joined)
            self.assertIn("通知尝试次数未增加", joined)


class TestHelperAndDeployScripts(unittest.TestCase):
    def _read(self, rel):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            return f.read()

    def test_helper_has_auto_cleanup_and_menu10(self):
        s = self._read("tools/guardian_helper.sh")
        self.assertIn("cleanup443", s)
        self.assertIn("trap 'cleanup443' EXIT", s)
        self.assertIn("trap 'cleanup443; exit 130' INT TERM", s)
        self.assertIn("11) setup_cpolar", s)
        self.assertIn("10) restore_normal", s)
        self.assertIn("setup_cpolar_daemon.sh", s)
        self.assertIn("family-center.service", s)
        self.assertIn("Address already in use", s)  # 注释里说明为何不再起第二个实例
        self.assertNotIn("?token=${GUARDIAN_FAMILY_TOKEN", s)  # helper 不打印真实 token
        self.assertIn("本菜单不打印 token", s)
        # cpolar 地址自动同步脚本：解析隧道、只接受 https、原子更新 env、单位文件
        sync = _load("deploy/cpolar_url_sync.py", "deploy_cpolar_url_sync")
        sample = {"data": {"items": [
            {"name": "website", "public_url": "http://abc.r49.cpolar.top"},
            {"name": "website", "public_url": "https://abc.r49.cpolar.top/?token=x"},
            {"name": "other", "public_url": "https://other.r49.cpolar.top"},
        ]}}
        self.assertEqual(sync.normalize_url("https://abc.r49.cpolar.top/?token=x"),
                         "https://abc.r49.cpolar.top")
        self.assertEqual(sync.normalize_url("http://abc.r49.cpolar.top"), "")
        self.assertEqual(sync.pick_tunnel_url(sample, "website"),
                         "https://abc.r49.cpolar.top")
        self.assertIn("cpolar_url_sync.py --quiet", self._read("deploy/guardian-cpolar-sync.service"))
        self.assertIn("OnCalendar=*:0/5", self._read("deploy/guardian-cpolar-sync.timer"))
        self.assertIn("cpolar.env", self._read("deploy/install_cpolar_url_sync.sh"))
        setup_s = self._read("deploy/setup_cpolar_daemon.sh")
        self.assertIn('CPOLAR_USER="$(systemctl show -p User --value cpolar.service', setup_s)
        self.assertIn('install -m 600 -o "$CPOLAR_USER"', setup_s)
        self.assertIn('chmod 600 "$BAK"', setup_s)
        self.assertIn('message=%s', self._read("deploy/cpolar_url_sync.py"))
        with tempfile.TemporaryDirectory() as d:
            envp = os.path.join(d, "guardian.env")
            with open(envp, "w", encoding="utf-8") as f:
                f.write("A=1\nGUARDIAN_PUBLIC_URL=https://old.r49.cpolar.top\nB=2\n")
            os.chmod(envp, 0o600)
            self.assertTrue(sync.update_env_url(envp, "https://new.r49.cpolar.top"))
            body = open(envp, encoding="utf-8").read()
            self.assertIn("GUARDIAN_PUBLIC_URL=https://new.r49.cpolar.top\n", body)
            self.assertNotIn("old.r49", body)
            self.assertEqual(body.count("GUARDIAN_PUBLIC_URL="), 1)
            self.assertIn("A=1", body)
            self.assertIn("B=2", body)
            if os.name != "nt":
                self.assertEqual(oct(os.stat(envp).st_mode & 0o777), oct(0o600))
            self.assertFalse(sync.update_env_url(envp, "https://new.r49.cpolar.top"))
            self.assertEqual(open(envp, encoding="utf-8").read().count("GUARDIAN_PUBLIC_URL="), 1)

    def test_restore_after_demo_script_is_one_command_safe(self):
        s = self._read("tools/restore_after_demo.sh")
        self.assertIn("systemctl stop guardian.service family-center.service", s)
        self.assertIn('pkill -f "src/guardian_main.py"', s)
        self.assertIn('pkill -f "src/family_center.py"', s)
        self.assertIn("while $SUDO iptables -C OUTPUT -p tcp --dport 443 -j REJECT", s)
        self.assertIn("systemctl start guardian.service family-center.service", s)
        self.assertIn("bash deploy/verify_autostart.sh", s)
        self.assertIn("env -u GUARDIAN_PUBLIC_URL python3 tools/public_health.py", s)
        self.assertIn("tools/event_timeline.py --limit 3", s)
        self.assertIn("event_status != 'closed'", s)
        # 不打印 token、不自动关闭事件、不重启树莓派
        self.assertNotIn("cat ~/guardian.env", s)
        self.assertNotIn(". ~/guardian.env", s)
        self.assertNotIn("GUARDIAN_FAMILY_TOKEN", s)
        self.assertNotIn("WXPUSHER_SPT", s)
        self.assertNotIn("reboot", s)
        self.assertNotIn("close_event", s)
        helper = self._read("tools/guardian_helper.sh")
        self.assertIn('bash "$ROOT/tools/restore_after_demo.sh"', helper)
        # 场景④ 输入全角冒号时自动转半角
        self.assertIn('t="${t//：/:}"', helper)

    def test_setup_script_exists_and_safe(self):
        s = self._read("deploy/setup_cpolar_daemon.sh")
        self.assertIn("Restart=always", s)
        self.assertIn("cpolar_config.py", s)
        self.assertIn("systemctl enable cpolar.service", s)
        self.assertIn("GUARDIAN_PUBLIC_URL", s)
        self.assertIn("CPOLAR_SUBDOMAIN", s)
        # 不把配置文件原样打印出来
        self.assertNotIn("cat \"$CONF\"", s)
        self.assertNotIn("cat $CONF", s)
        # 自动识别地址（多来源 + 可达性校验 + 重试）与健康检查 timer 安装
        self.assertIn("detect_url()", s)
        self.assertIn("url_is_live()", s)
        self.assertIn("guardian-public-health.timer", s)
        timer = self._read("deploy/guardian-public-health.timer")
        self.assertIn("OnUnitActiveSec=15min", timer)
        self.assertIn("Unit=guardian-public-health.service", timer)
        svc = self._read("deploy/guardian-public-health.service")
        self.assertIn("tools/public_health.py --quiet", svc)
        # 健康检查工具：只探根路径、401=正常、不带 token；env 读取只取 GUARDIAN_PUBLIC_URL
        health = _load("tools/public_health.py", "tool_public_health")
        self.assertEqual(health._clean_url("https://x.cpolar.top/?token=abc"), "https://x.cpolar.top")
        self.assertEqual(health._clean_url("ftp://x"), "")
        with tempfile.TemporaryDirectory() as d:
            envp = os.path.join(d, "guardian.env")
            with open(envp, "w", encoding="utf-8") as f:
                f.write("GUARDIAN_PUBLIC_URL=https://health.example.cpolar.top/\nTOKEN=secret\n")
            from unittest import mock
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("GUARDIAN_PUBLIC_URL", None)
                self.assertEqual(health.read_env_url(envp), "https://health.example.cpolar.top")
        # 本地起一个返回 401 的假服务验证 check()
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        class _H(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(401)
                self.end_headers()
            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            ok, code, err = health.check("http://127.0.0.1:%d" % srv.server_address[1],
                                         timeout=3, expect=401)
            self.assertTrue(ok)
            self.assertEqual(code, 401)
            self.assertEqual(err, "")
            ok2, code2, err2 = health.check("http://127.0.0.1:%d" % srv.server_address[1],
                                            timeout=3, expect=200)
            self.assertFalse(ok2)
            self.assertEqual(code2, 401)
            self.assertIn("期望 HTTP 200", err2)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
