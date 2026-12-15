#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护星 · 家庭事件中心（第一代极简家属端，标准库网页服务，无额外依赖）。

  python src/family_center.py                      # 本机 http://127.0.0.1:8080
  python src/family_center.py --host 0.0.0.0 --port 8080 --token 123456

规则：
  - 家属操作：我已收到通知 / 我正在联系老人 / 我正在前往或已联系其他帮助人员 / 已确认处理结果。
  - 仅点"我已收到通知"不能关闭事件；关闭必须有处理动作（action_taken）。
  - 事件与设备端共用同一个 SQLite 事件库（data/guardian_events.db）。
  - 默认只监听 127.0.0.1；要让同一局域网里的手机访问，显式 --host 0.0.0.0 并设 --token。
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_manager import (DEFAULT_DB, EVENT_TITLES, STATUS_TEXTS,  # noqa: E402
                           EventManager)

PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>守护星 · 家庭事件中心</title>
<style>
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
         margin: 0; background: #f5f6f8; color: #1f2937; }
  header { background: #1f3864; color: #fff; padding: 14px 18px; }
  header h1 { margin: 0; font-size: 18px; }
  .status { margin: 12px 18px; padding: 10px 12px; background: #fff;
            border-left: 4px solid #2e74b5; border-radius: 4px; font-size: 14px; }
  .card { background: #fff; margin: 12px 18px; padding: 14px; border-radius: 8px;
          box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .card.sos { border-left: 5px solid #d93025; }
  .card.closed { opacity: .65; }
  .title { font-size: 16px; font-weight: 600; }
  .badge { display: inline-block; padding: 2px 8px; border-radius: 10px;
           font-size: 12px; background: #eef2ff; color: #1f3864; margin-left: 6px; }
  .badge.warn { background: #fde8e8; color: #b91c1c; }
  .badge.ok { background: #e6f4ea; color: #137333; }
  .meta { color: #6b7280; font-size: 12px; margin: 4px 0 8px; }
  .detail { font-size: 14px; margin-bottom: 10px; white-space: pre-wrap; }
  .btns button { margin: 0 6px 6px 0; padding: 8px 12px; border: 1px solid #cbd5e1;
                 background: #fff; border-radius: 6px; font-size: 13px; cursor: pointer; }
  .btns button.primary { background: #2e74b5; color: #fff; border-color: #2e74b5; }
  .btns button:disabled { opacity: .4; cursor: not-allowed; }
  .result { margin-top: 8px; font-size: 13px; color: #137333; white-space: pre-wrap; }
  .err { color: #b91c1c; font-size: 13px; margin-top: 6px; }
  .hint { margin: 12px 18px; color: #6b7280; font-size: 12px; line-height: 1.6; }
</style>
</head>
<body>
<header><h1>守护星 · 家庭事件中心</h1></header>
<div id="status" class="status">加载中…</div>
<div id="events"></div>
<div class="hint">
  说明：设备通知成功 ≠ 家属已确认；家属确认收到 ≠ 老人已得到帮助。
  仅点「我已收到通知」不能关闭事件，必须记录实际处理动作。
  主联系人超时未认领会自动通知备用联系人；仍无人认领会标记「无人认领」，事件保持待处理。
</div>
<script>
const TOKEN = new URLSearchParams(location.search).get('token') || '';
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => (
    {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
async function api(path, body) {
  const opt = {method: body ? 'POST' : 'GET',
               headers: {'Content-Type': 'application/json', 'X-Guardian-Token': TOKEN}};
  if (body) opt.body = JSON.stringify(body);
  const r = await fetch(path, opt);
  return await r.json();
}
async function act(id, action) {
  let body = {};
  if (action === 'ack') {
    const role = prompt('请选择认领人：输入 1 = 主联系人，2 = 备用联系人', '1');
    if (role === null) return;
    body = {role: role.trim() === '2' ? 'backup' : 'primary'};
  } else if (action === 'close') {
    const act = prompt('已确认的处理动作（必填）：例如 联系老人 / 前往查看 / 已联系其他帮助人员 / 其他', '联系老人');
    if (act === null) return;
    const note = prompt('处理结果说明（可选）：例如 老人已接电话，表示安好', '') || '';
    body = {action_taken: act, note: note};
  }
  const r = await api('/api/events/' + encodeURIComponent(id) + '/' + action, body);
  if (!r.ok) { alert('操作失败：' + (r.error || '未知错误')); }
  await refresh();
}
function statusBadge(ev) {
  const map = {open:'待处理', pending_ack:'待认领', acknowledged:'家属已收到',
               in_progress:'处理中', closed:'已关闭'};
  return map[ev.event_status] || ev.event_status;
}
function notifyText(s) {
  const map = {pending:'待发送', sent:'已发送（平台已受理）', failed:'发送失败，等待重试',
               retrying:'发送失败，正在重试'};
  return map[s] || s;
}
async function refresh() {
  try {
    const d = await api('/api/state');
    if (!d.ok) { document.getElementById('status').textContent = '错误：' + (d.error || ''); return; }
    document.getElementById('status').textContent = '当前状态：' + d.status_text;
    const box = document.getElementById('events');
    if (!d.events.length) {
      box.innerHTML = '<div class="card">暂无事件记录。</div>';
      return;
    }
    box.innerHTML = d.events.map(ev => {
      const acked = ev.event_status === 'acknowledged' || ev.event_status === 'in_progress' || ev.event_status === 'closed';
      const closed = ev.event_status === 'closed';
      const dis = closed ? 'disabled' : '';
      return '<div class="card ' + (ev.event_type === 'sos' ? 'sos ' : '') + (closed ? 'closed' : '') + '">'
        + '<div class="title">' + esc(ev.title) + '<span class="badge">' + esc(statusBadge(ev)) + '</span></div>'
        + '<div class="meta">' + esc(ev.device_id) + ' · 事件 ' + esc(ev.event_id)
        + ' · ' + esc(ev.created_at.replace('T', ' ').slice(0, 19)) + '</div>'
        + '<div class="detail">' + esc(ev.detail || '（无补充说明）') + '</div>'
        + '<div class="meta">通知状态：<b>' + esc(notifyText(ev.notification_status)) + '</b>'
        + (ev.acknowledged_by ? ' ｜ 认领人：' + esc(ev.acknowledged_by) + '（' + esc(ev.acknowledged_at.replace('T',' ').slice(0,19)) + '）' : '')
        + (ev.escalated_to ? ' ｜ 已升级至备用联系人' : '')
        + (ev.unclaimed ? ' ｜ <span class="badge warn">无人认领</span>' : '')
        + '</div>'
        + '<div class="btns">'
        + '<button ' + (acked ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'ack\')">① 我已收到通知</button>'
        + '<button ' + (closed ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'contact\')">② 我正在联系老人</button>'
        + '<button ' + (closed ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'enroute\')">③ 我正在前往 / 已联系其他帮助人员</button>'
        + '<button class="primary" ' + ((closed || !acked) ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'close\')">④ 已确认处理结果</button>'
        + '</div>'
        + (ev.action_taken ? '<div class="result">处理动作：' + esc(ev.action_taken)
            + (ev.action_note ? ' ｜ 说明：' + esc(ev.action_note) : '')
            + (closed ? ' ｜ 关闭时间：' + esc(ev.closed_at.replace('T',' ').slice(0,19)) : '') + '</div>' : '')
        + '</div>';
    }).join('');
  } catch (e) {
    document.getElementById('status').textContent = '刷新失败：' + e;
  }
}
refresh();
setInterval(refresh, 3000);
</script>
</body>
</html>
"""


def event_json(ev):
    out = dict(ev)
    out["title"] = EVENT_TITLES.get(ev["event_type"], ev["event_type"])
    return out


class FamilyHandler(BaseHTTPRequestHandler):
    manager = None
    token = ""

    def log_message(self, fmt, *args):
        sys.stderr.write("[family_center] %s\n" % (fmt % args))

    def _authorized(self, parsed):
        if not self.token:
            return True
        header = self.headers.get("X-Guardian-Token", "")
        query = parse_qs(parsed.query).get("token", [""])[0]
        return self.token in (header, query)

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        parsed = urlparse(self.path)
        if not self._authorized(parsed):
            return self._json(401, {"ok": False, "error": "需要 token"})
        if parsed.path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if parsed.path == "/api/state":
            em = self.manager
            events = [event_json(e) for e in em.list_events(limit=50)]
            return self._json(200, {
                "ok": True,
                "now": datetime.now().isoformat(timespec="seconds"),
                "status_text": em.status_summary(),
                "events": events,
            })
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        if not self._authorized(parsed):
            return self._json(401, {"ok": False, "error": "需要 token"})
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) != 4 or parts[0] != "api" or parts[1] != "events":
            return self._json(404, {"ok": False, "error": "not found"})
        event_id, action = parts[2], parts[3]
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return self._json(400, {"ok": False, "error": "请求体不是合法 JSON"})
        em = self.manager
        try:
            if action == "ack":
                role = body.get("role", "primary")
                by = "备用联系人" if role == "backup" else "主联系人"
                ev = em.acknowledge(event_id, by=by)
            elif action == "contact":
                ev = em.start_contact(event_id)
            elif action == "enroute":
                ev = em.start_enroute(event_id)
            elif action == "close":
                ev = em.close_event(event_id, body.get("action_taken", ""),
                                    note=body.get("note", ""))
            else:
                return self._json(404, {"ok": False, "error": "未知操作"})
        except KeyError:
            return self._json(404, {"ok": False, "error": "事件不存在"})
        except ValueError as e:
            return self._json(400, {"ok": False, "error": str(e)})
        self._json(200, {"ok": True, "event": event_json(ev)})


def make_server(manager, host="127.0.0.1", port=8080, token=""):
    handler = type("BoundFamilyHandler", (FamilyHandler,),
                   {"manager": manager, "token": token})
    return ThreadingHTTPServer((host, port), handler)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1",
                    help="默认只监听本机；手机访问需 --host 0.0.0.0 并设置 --token")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--db", default=None, help="事件库路径（默认 data/guardian_events.db）")
    ap.add_argument("--token", default=os.environ.get("GUARDIAN_FAMILY_TOKEN", ""),
                    help="访问令牌；局域网开放时务必设置")
    args = ap.parse_args()
    em = EventManager(args.db or os.environ.get("GUARDIAN_EVENTS_DB") or DEFAULT_DB)
    srv = make_server(em, args.host, args.port, args.token)
    url_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print("守护星 · 家庭事件中心已启动：http://%s:%d/%s"
          % (url_host, args.port, ("?token=" + args.token) if args.token else ""))
    print("事件库：%s ｜ 未关闭事件 %d 条" % (em.db_path, len(em.open_events())))
    if args.host not in ("127.0.0.1", "localhost") and not args.token:
        print("[警告] 正在对局域网开放且未设 token —— 同一网络内任何人都能操作事件。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
