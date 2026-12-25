#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""守护星 · 家庭事件中心（第一代极简家属端，标准库网页服务，无额外依赖）。

  python src/family_center.py                      # 本机 http://127.0.0.1:8080
  python src/family_center.py --host 0.0.0.0 --port 8080 --token 123456

规则（三阶段分别留痕，不把发送成功当成家属已处理）：
  - 阶段0 设备通知：推送平台已受理（notification_status=sent，不等于家属已读）；
  - 阶段1 家属确认：点「① 我已收到通知」写入 acknowledged_by/acknowledged_at；
  - 阶段2 响应动作：点「② 我正在联系老人」或「③ 我正在前往/已联系其他帮助人员」写入 contacted_at / enroute_at；
  - 阶段3 完成处理：点「④ 已确认处理结果」必须已点①且已点②或③，并填写处理动作（action_taken）
    与处理结果说明（action_note，均非空）。
  - 后端同样强制校验：仅点已收到、或没记录②/③，都拒绝关闭事件。
  - 事件与设备端共用同一个 SQLite 事件库（data/guardian_events.db）。
  - 默认只监听 127.0.0.1；要让同一局域网里的手机访问，显式 --host 0.0.0.0 并设 --token；
    跨网络（老人与家属不在同一局域网）访问由 cpolar 内网穿透转发到本地 0.0.0.0:8080 并校验 token
    （cpolar 免费档后台常驻 cpolar.service + 开机自启；2026-12-23 起地址由 deploy/cpolar_url_sync.py +
    5 分钟 timer 自动同步，外网 401/手机 5G 可用）；免费档地址重启会变，固定地址未做；
    Tailscale 国内不可用已弃用；不要把 8080 做路由器端口映射。
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from event_manager import (DEFAULT_DB, EVENT_TITLES, STATUS_TEXTS,  # noqa: E402
                           EventManager)
import voice  # noqa: E402

PAGE = r"""<!doctype html>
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
  .alert { margin: 12px 18px; padding: 10px 12px; background: #fde8e8; color: #b91c1c;
           border-left: 4px solid #d93025; border-radius: 4px; font-size: 14px; font-weight: 600; }
  .hint { margin: 12px 18px; color: #6b7280; font-size: 12px; line-height: 1.6; }
</style>
</head>
<body>
<header><h1>守护星 · 家庭事件中心</h1></header>
<div id="status" class="status">加载中…</div>
<div id="alert" class="alert" style="display:none"></div>
<div id="devices" class="card">设备与主动确认加载中…</div>
<div id="events"></div>
<div class="hint">
  说明：三阶段分别记录，互不替代 ——「平台已受理」≠ 家属已读；「① 我已收到通知」≠ 已联系老人；
  「② 联系老人 / ③ 前往或已联系其他帮助人员」记录了实际响应；「④ 已确认处理结果」才算关闭。
  必须按 ① →（② 或 ③）→ ④ 的顺序操作：只点已收到、或没点②/③，后端会拒绝关闭；
  ④ 的处理动作和「处理结果说明」都必填（例如 联系老人 + 老人已接电话，表示安好）。
  主联系人超时未认领会自动通知备用联系人；仍无人认领会标记「无人认领」，事件保持待处理。
  设备心跳超时只表示设备可能断电或断网，不等于老人异常。
</div>
<script>
const TOKEN = new URLSearchParams(location.search).get('token') || '';
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => (
    {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
function ts(s) { return s ? String(s).replace('T', ' ').slice(0, 19) : '—'; }
function tsAny(v) {
  if (v == null || v === '') return '—';
  if (typeof v === 'number' || /^[0-9.]+$/.test(String(v))) {
    const n = Number(v);
    if (!n) return '—';
    const d = new Date(n * 1000);
    const p = x => String(x).padStart(2, '0');
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate())
      + ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }
  return ts(v);
}
function secs(v) { return (v == null) ? '—' : (v + ' 秒'); }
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
    body = {};
  } else if (action === 'close') {
    const act = prompt('已确认的处理动作（必填）：例如 联系老人 / 前往查看 / 已联系其他帮助人员 / 其他（需先点②或③记录响应）', '');
    if (act === null) return;
    if (!act.trim()) { alert('处理动作不能为空，请填写实际采取的动作'); return; }
    const note = prompt('处理结果说明（必填）：例如 老人已接电话，表示安好', '');
    if (note === null) return;
    if (!note.trim()) { alert('处理结果说明不能为空，请填写联系/处理后的结果'); return; }
    body = {action_taken: act.trim(), note: note.trim()};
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
function renderDevices(d) {
  const box = document.getElementById('devices');
  let html = '';
  const devs = d.devices || [];
  if (!devs.length) {
    html += '<div class="meta">暂无设备心跳记录（设备端未上报心跳时无法判断在线/离线）。</div>';
  } else {
    html += devs.map(v => {
      const badge = v.online ? '<span class="badge ok">在线</span>'
                             : '<span class="badge warn">离线/心跳超时</span>';
      return '<div class="meta"><b>' + esc(v.device_id) + '</b> ' + badge
        + ' ｜ 最后心跳：' + esc(ts(v.last_seen_at)) + '（' + esc(v.age_s) + ' 秒前）'
        + ' ｜ 雷达：' + (v.radar_ok ? '正常' : '无输出')
        + ' ｜ 启动次数：' + esc(v.boot_count)
        + (v.boot_at ? ' ｜ 最近启动：' + esc(tsAny(v.boot_at)) : '')
        + (v.note ? ' ｜ 备注：' + esc(v.note) : '') + '</div>';
    }).join('');
  }
  const ci = d.checkin || {};
  html += '<div class="meta">主动确认：<b>'
    + (ci.today_done ? '今日已完成' : '今日尚未完成') + '</b>'
    + ' ｜ 最近完成：' + esc(ts(ci.last_ok_at))
    + ' ｜ 最近未完成：' + esc(ts(ci.last_missed_at))
    + ' ｜ 连续未响应：' + esc(ci.missed_streak || 0) + ' 次'
    + '</div>';
  const lm = ci.last_message;
  if (lm) {
    html += '<div class="meta">最近主动确认推送：<b>' + esc(notifyText(lm.status)) + '</b>'
      + ' ｜ 生成：' + esc(ts(lm.created_at))
      + ' ｜ 平台受理：' + esc(ts(lm.notified_at))
      + ' ｜ 尝试 ' + esc(lm.attempts) + ' 次'
      + (lm.last_error ? ' ｜ 最近错误：' + esc(lm.last_error) : '') + '</div>';
  } else {
    html += '<div class="meta">最近主动确认推送：暂无记录</div>';
  }
  const nc = d.notify_channels;
  if (nc) {
    const p = (nc.primary || []).join(', ') || '未配置';
    const b = (nc.backup || []).join(', ') || '未配置';
    html += '<div class="meta">通知通道：主联系人 <b>' + esc(p) + '</b>'
      + ' ｜ 备用联系人 <b>' + esc(b) + '</b>';
    if (!nc.primary_configured) {
      html += ' <span class="badge warn">未配置任何推送通道</span>：仅本地语音提醒，不会假装已通知';
    } else if (!nc.backup_configured) {
      html += ' <span class="badge warn">未配置独立备用通道</span>：超时升级通知经主通道重发，消息内已标注';
    }
    html += '</div>';
  }
  if (d.boot && d.boot.last_boot_at) {
    html += '<div class="meta">设备最近启动：' + esc(tsAny(d.boot.last_boot_at))
      + ' ｜ 累计启动 ' + esc(d.boot.boot_count || 0) + ' 次</div>';
  }
  box.innerHTML = html;
}
async function refresh() {
  try {
    const d = await api('/api/state');
    if (!d.ok) { document.getElementById('status').textContent = '错误：' + (d.error || ''); return; }
    document.getElementById('status').textContent = '当前状态：' + d.status_text;
    renderDevices(d);
    const events = (d.events || []).slice().sort((a, b) => {
      const pa = (a.unclaimed && a.event_status !== 'closed') ? 0 : 1;
      const pb = (b.unclaimed && b.event_status !== 'closed') ? 0 : 1;
      if (pa !== pb) return pa - pb;
      return (b.created_ts || 0) - (a.created_ts || 0);
    });
    const unclaimedOpen = events.filter(e => e.unclaimed && e.event_status !== 'closed');
    const alertBox = document.getElementById('alert');
    if (unclaimedOpen.length) {
      alertBox.style.display = 'block';
      alertBox.textContent = '有 ' + unclaimedOpen.length + ' 条事件仍无人认领（主/备联系人均未确认），事件保持待处理，请立即处理。';
    } else {
      alertBox.style.display = 'none';
    }
    const box = document.getElementById('events');
    if (!events.length) {
      box.innerHTML = '<div class="card">暂无事件记录。</div>';
      return;
    }
    box.innerHTML = events.map(ev => {
      const acked = ev.event_status === 'acknowledged' || ev.event_status === 'in_progress' || ev.event_status === 'closed';
      const closed = ev.event_status === 'closed';
      const handled = !!(ev.contacted_at || ev.enroute_at);
      const rt = ev.response_times || {};
      return '<div class="card ' + (ev.event_type === 'sos' ? 'sos ' : '') + (closed ? 'closed' : '') + '">'
        + '<div class="title">' + esc(ev.title) + '<span class="badge">' + esc(statusBadge(ev)) + '</span></div>'
        + '<div class="meta">' + esc(ev.device_id) + ' · 事件 ' + esc(ev.event_id)
        + ' · ' + esc(ts(ev.created_at)) + '</div>'
        + '<div class="detail">' + esc(ev.detail || '（无补充说明）') + '</div>'
        + '<div class="meta">通知状态：<b>' + esc(notifyText(ev.notification_status)) + '</b>'
        + ' ｜ 平台受理：' + esc(ts(ev.notified_at))
        + (ev.acknowledged_by ? ' ｜ 认领人：' + esc(ev.acknowledged_by) + '（' + esc(ts(ev.acknowledged_at)) + '）' : '')
        + (ev.contacted_at ? ' ｜ 联系老人：' + esc(ts(ev.contacted_at)) : '')
        + (ev.enroute_at ? ' ｜ 前往/其他帮助：' + esc(ts(ev.enroute_at)) : '')
        + (ev.escalated_to ? ' ｜ 已升级至备用联系人（' + esc(ts(ev.escalated_at)) + '）' : '')
        + (ev.unclaimed ? ' ｜ <span class="badge warn">无人认领</span>' + (ev.unclaimed_at ? '（' + esc(ts(ev.unclaimed_at)) + '）' : '') : '')
        + '</div>'
        + '<div class="meta">响应时间：受理→认领 ' + esc(secs(rt.notified_to_ack))
        + ' ｜ 认领→联系 ' + esc(secs(rt.ack_to_contact))
        + ' ｜ 联系/前往→关闭 ' + esc(secs(rt.handled_to_close))
        + ' ｜ 认领→关闭 ' + esc(secs(rt.ack_to_close)) + '</div>'
        + '<div class="btns">'
        + '<button ' + (acked ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'ack\')">① 我已收到通知</button>'
        + '<button ' + ((closed || !acked) ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'contact\')">② 我正在联系老人</button>'
        + '<button ' + ((closed || !acked) ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'enroute\')">③ 我正在前往 / 已联系其他帮助人员</button>'
        + '<button class="primary" ' + ((closed || !acked || !handled) ? 'disabled' : '') + ' onclick="act(\'' + esc(ev.event_id) + '\',\'close\')">④ 已确认处理结果</button>'
        + '</div>'
        + (ev.action_taken ? '<div class="result">处理动作：' + esc(ev.action_taken)
            + (ev.action_note ? ' ｜ 说明：' + esc(ev.action_note) : '')
            + (closed ? ' ｜ 关闭时间：' + esc(ts(ev.closed_at)) : '') + '</div>' : '')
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
    out["response_times"] = EventManager.response_times(ev)
    return out


def validate_bind(host, token, backup_token=""):
    """对外监听必须设置 token，否则拒绝启动。返回错误信息或空字符串。"""
    if host not in ("127.0.0.1", "localhost", "::1") and not (token or backup_token):
        return ("拒绝启动：--host %s 会向局域网/公网开放，必须同时设置 --token"
                "（或环境变量 GUARDIAN_FAMILY_TOKEN / GUARDIAN_BACKUP_TOKEN）。" % host)
    return ""


class FamilyHandler(BaseHTTPRequestHandler):
    manager = None
    token = ""
    backup_token = ""

    def log_message(self, fmt, *args):
        msg = fmt % args
        # 访问日志只记录脱敏后的路径，避免 ?token=... 明文落进 journal / 终端
        msg = re.sub(r"(?i)(token=)[^&\s\"']*", r"\1***", msg)
        sys.stderr.write("[family_center] %s\n" % msg)

    def _auth_role(self, parsed):
        """返回认证角色：primary / backup / None。未设 token 时本机模式视为 primary。"""
        if not self.token and not self.backup_token:
            return "primary"
        header = self.headers.get("X-Guardian-Token", "")
        query = parse_qs(parsed.query).get("token", [""])[0]
        provided = header or query
        if self.token and provided == self.token:
            return "primary"
        if self.backup_token and provided == self.backup_token:
            return "backup"
        return None

    def _authorized(self, parsed):
        return self._auth_role(parsed) is not None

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
        try:
            self._handle_get()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("[family_center] GET 异常：%r\n" % (e,))
            try:
                self._json(500, {"ok": False, "error": "服务器内部错误"})
            except Exception:  # noqa: BLE001
                pass

    def _handle_get(self):
        parsed = urlparse(self.path)
        if not self._authorized(parsed):
            return self._json(401, {"ok": False, "error": "需要 token"})
        if parsed.path in ("/", "/index.html"):
            return self._send(200, PAGE, "text/html; charset=utf-8")
        if parsed.path == "/api/state":
            em = self.manager
            events = [event_json(e) for e in em.list_events(limit=50)]
            checkin = em.checkin_summary()
            checkin["last_message"] = em.latest_message("checkin_ok")
            try:
                channels = voice.channel_summary()
            except Exception:  # noqa: BLE001
                channels = {"primary": [], "backup": [],
                            "primary_configured": False, "backup_configured": False}
            return self._json(200, {
                "ok": True,
                "now": datetime.now().isoformat(timespec="seconds"),
                "role": self._auth_role(parsed),
                "status_text": em.status_summary(),
                "events": events,
                "devices": em.list_device_health(),
                "checkin": checkin,
                "notify_channels": channels,
                "boot": {
                    "boot_count": int(em.get_state("boot_count", "0") or 0),
                    "last_boot_at": em.get_state("last_boot_at", ""),
                },
            })
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        try:
            self._handle_post()
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("[family_center] POST 异常：%r\n" % (e,))
            try:
                self._json(500, {"ok": False, "error": "服务器内部错误"})
            except Exception:  # noqa: BLE001
                pass

    def _handle_post(self):
        parsed = urlparse(self.path)
        role = self._auth_role(parsed)
        if role is None:
            return self._json(401, {"ok": False, "error": "需要 token"})
        if parsed.path == "/api/heartbeat":
            return self._handle_heartbeat()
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
                req_role = body.get("role", "primary")
                # 备用联系人 token 不能把自己认领成主联系人
                if role == "backup" or req_role == "backup":
                    by = "备用联系人"
                else:
                    by = "主联系人"
                ev = em.acknowledge(event_id, by=by)
            elif action == "contact":
                ev = em.start_contact(event_id)
            elif action == "enroute":
                ev = em.start_enroute(event_id)
            elif action == "close":
                ev = em.close_event(event_id, body.get("action_taken", ""),
                                    note=body.get("note", ""),
                                    closed_by=("备用联系人" if role == "backup" else "主联系人"))
            else:
                return self._json(404, {"ok": False, "error": "未知操作"})
        except KeyError:
            return self._json(404, {"ok": False, "error": "事件不存在"})
        except ValueError as e:
            return self._json(400, {"ok": False, "error": str(e)})
        self._json(200, {"ok": True, "event": event_json(ev)})

    def _handle_heartbeat(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return self._json(400, {"ok": False, "error": "请求体不是合法 JSON"})
        device_id = str(body.get("device_id") or "客厅设备")[:64]
        try:
            radar_ok = bool(body.get("radar_ok", True))
            note = str(body.get("note", ""))[:200]
            ts = body.get("ts")
            ts = float(ts) if ts is not None else None
            boot_at = body.get("boot_at")
            boot_at = float(boot_at) if boot_at is not None else None
            boot_count = body.get("boot_count")
            boot_count = int(boot_count) if boot_count is not None else None
            health = self.manager.record_heartbeat(
                device_id, ts=ts, radar_ok=radar_ok, note=note,
                boot_at=boot_at, boot_count=boot_count)
        except (TypeError, ValueError) as e:
            return self._json(400, {"ok": False, "error": str(e)})
        self._json(200, {"ok": True, "device": health})


def make_server(manager, host="127.0.0.1", port=8080, token="", backup_token=""):
    handler = type("BoundFamilyHandler", (FamilyHandler,),
                   {"manager": manager, "token": token,
                    "backup_token": backup_token})
    return ThreadingHTTPServer((host, port), handler)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1",
                    help="默认只监听本机；手机访问需 --host 0.0.0.0 并设置 --token")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--db", default=None, help="事件库路径（默认 data/guardian_events.db）")
    ap.add_argument("--token", default=os.environ.get("GUARDIAN_FAMILY_TOKEN", ""),
                    help="主联系人访问令牌；局域网开放时务必设置")
    ap.add_argument("--backup-token",
                    default=os.environ.get("GUARDIAN_BACKUP_TOKEN", ""),
                    help="可选：备用联系人令牌，用该令牌认领会记为「备用联系人」")
    args = ap.parse_args()
    err = validate_bind(args.host, args.token, args.backup_token)
    if err:
        print(err)
        return 2
    em = EventManager(args.db or os.environ.get("GUARDIAN_EVENTS_DB") or DEFAULT_DB)
    srv = make_server(em, args.host, args.port, args.token,
                      backup_token=args.backup_token)
    url_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    print("守护星 · 家庭事件中心已启动：http://%s:%d/"
          % (url_host, args.port))
    if args.token or args.backup_token:
        print("访问令牌已加载（不打印；见 ~/guardian.env）")
    print("事件库：%s ｜ 未关闭事件 %d 条" % (em.db_path, len(em.open_events())))
    if (args.host not in ("127.0.0.1", "localhost", "::1")
            and not (args.token or args.backup_token)):
        print("[警告] 正在对局域网开放且未设 token —— 同一网络内任何人都能操作事件。")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
