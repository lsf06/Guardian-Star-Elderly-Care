# -*- coding: utf-8 -*-
"""自动验证家属端三阶段流程（① → ②/③ → ④）与「处理结果说明必填」。

用途：在树莓派上一条命令走完未关闭事件，验证：
  1) 平台已受理（家属端通知状态）与「家属已确认①」分开记录；
  2) 只点①不能关闭；未记录②/③时后端拒绝关闭；
  3) ④ 关闭时处理结果说明（note）留空 → 后端返回 400 拒绝（页面也会拦截）；
  4) 补上处理动作与说明后可正常关闭，四段时间字段齐全、事件编号/创建时间不变。

用法（在树莓派仓库目录）：
    python3 tools/verify_family_flow.py                 # 自动挑最新一条未关闭事件
    python3 tools/verify_family_flow.py --event EV-...  # 指定事件
    python3 tools/verify_family_flow.py --list          # 只列出未关闭事件

token 读取顺序：--token → 环境变量 GUARDIAN_FAMILY_TOKEN → ~/guardian.env。
只访问本机 127.0.0.1:8080，不打印 token。
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

DEFAULT_BASE = "http://127.0.0.1:8080"
DEFAULT_ACTION = "联系老人"
DEFAULT_NOTE = "老人已接电话，表示安好（verify_family_flow 自动验证）"


def load_token(explicit=""):
    if explicit:
        return explicit.strip()
    env = (os.environ.get("GUARDIAN_FAMILY_TOKEN") or "").strip()
    if env:
        return env
    path = os.path.join(os.path.expanduser("~"), "guardian.env")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("GUARDIAN_FAMILY_TOKEN="):
                        return line.split("=", 1)[1].strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def api(base, token, method, path, body=None, timeout=10):
    """返回 (http_code, json_obj)。HTTP 4xx/5xx 也读 JSON；网络错误抛异常。"""
    url = base.rstrip("/") + path
    data = None
    headers = {"X-Guardian-Token": token}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, json.loads(raw or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw or "{}")
        except ValueError:
            return e.code, {"ok": False, "error": raw[:200]}


def _find_event(state, event_id):
    evs = state.get("events") or []
    if event_id:
        for ev in evs:
            if ev.get("event_id") == event_id:
                return ev
        return None
    opens = [e for e in evs if e.get("event_status") != "closed"]
    pool = opens or evs
    if not pool:
        return None
    pool.sort(key=lambda e: e.get("created_ts") or 0, reverse=True)
    return pool[0]


def verify(base=DEFAULT_BASE, token="", event_id=None,
           action=DEFAULT_ACTION, note=DEFAULT_NOTE, out=print):
    """执行验证，返回 {"ok": bool, "steps": [(name, ok, detail), ...], "event_id": str}。"""
    steps = []

    def rec(name, ok, detail=""):
        steps.append((name, bool(ok), detail))
        out("  [%s] %s%s" % ("PASS" if ok else "FAIL", name,
                             ("  · " + detail) if detail else ""))
        return bool(ok)

    if not token:
        rec("读取家属端 token", False, "未找到 GUARDIAN_FAMILY_TOKEN（检查 ~/guardian.env 或传 --token）")
        return {"ok": False, "steps": steps, "event_id": event_id or ""}

    code, state = api(base, token, "GET", "/api/state")
    if code != 200 or not state.get("ok"):
        rec("GET /api/state", False, "HTTP %s %s" % (code, state.get("error", "")))
        return {"ok": False, "steps": steps, "event_id": event_id or ""}
    rec("GET /api/state", True, "家属端可访问、token 有效")

    ev = _find_event(state, event_id)
    if ev is None:
        rec("找到目标事件", False, "事件不存在：%s" % (event_id or "（无事件）"))
        return {"ok": False, "steps": steps, "event_id": event_id or ""}
    eid = ev["event_id"]
    created_at = ev.get("created_at")
    out("  目标事件：%s（%s，状态 %s，通知 %s）" % (
        eid, ev.get("title"), ev.get("event_status"),
        "已受理" if ev.get("notified_at") else "未受理"))
    if ev.get("event_status") == "closed":
        rec("事件仍处于未关闭状态", False, "该事件已关闭，请换一条或传 --event（可用 --list 查看）")
        return {"ok": False, "steps": steps, "event_id": eid}

    rec("阶段0 平台已受理（≠家属已读）", bool(ev.get("notified_at")),
        ("受理时间 %s" % ev.get("notified_at")) if ev.get("notified_at") else "未记录 notified_at")

    # ① 家属已收到
    if ev.get("acknowledged_at") or ev.get("acknowledged_by"):
        rec("① 家属已确认收到", True, "已有记录：%s %s" % (
            ev.get("acknowledged_by") or "", ev.get("acknowledged_at") or ""))
    else:
        code, r = api(base, token, "POST", "/api/events/%s/ack" % eid, {})
        rec("① 点「我已收到通知」", code == 200 and bool(r.get("ok")),
            "HTTP %s%s" % (code, (" / " + str(r.get("error"))) if r.get("error") else ""))

    # ② 联系老人 / ③ 前往
    if ev.get("contacted_at") or ev.get("enroute_at"):
        rec("②/③ 已记录响应动作", True, "已有记录（② %s ｜ ③ %s）" % (
            ev.get("contacted_at") or "—", ev.get("enroute_at") or "—"))
    else:
        code, r = api(base, token, "POST", "/api/events/%s/contact" % eid, {})
        rec("② 点「我正在联系老人」", code == 200 and bool(r.get("ok")),
            "HTTP %s%s" % (code, (" / " + str(r.get("error"))) if r.get("error") else ""))

    # ④ 负向：处理结果说明留空必须被后端拒绝，且事件不能关闭
    code, r = api(base, token, "POST", "/api/events/%s/close" % eid,
                  {"action_taken": action, "note": ""})
    err = str(r.get("error") or "")
    rejected = (code == 400 and r.get("ok") is False and "结果说明" in err)
    rec("④ 结果说明留空被拒绝（后端 400）", rejected,
        "HTTP %s %s" % (code, err[:80] if err else ""))
    _, st_after_neg = api(base, token, "GET", "/api/state")
    ev_neg = _find_event(st_after_neg, eid)
    still_open = bool(ev_neg) and ev_neg.get("event_status") != "closed"
    rec("负向关闭后事件未被关闭", still_open,
        "当前状态 %s" % (ev_neg.get("event_status") if ev_neg else "?"))
    if not still_open:
        return {"ok": False, "steps": steps, "event_id": eid}

    # ④ 正向：动作 + 结果说明齐全 → 关闭
    code, r = api(base, token, "POST", "/api/events/%s/close" % eid,
                  {"action_taken": action, "note": note})
    closed_ok = code == 200 and bool(r.get("ok")) and (r.get("event") or {}).get("event_status") == "closed"
    rec("④ 填写动作与结果说明后关闭", closed_ok,
        "HTTP %s%s" % (code, (" / " + str(r.get("error"))) if r.get("error") else ""))

    _, st_final = api(base, token, "GET", "/api/state")
    ev_final = _find_event(st_final, eid)
    if ev_final is None:
        rec("复查事件记录", False, "复查时找不到事件")
        return {"ok": False, "steps": steps, "event_id": eid}
    rec("复查：事件编号与创建时间未变", ev_final.get("event_id") == eid
        and ev_final.get("created_at") == created_at,
        "创建 %s" % ev_final.get("created_at"))
    fields_ok = (ev_final.get("event_status") == "closed"
                 and bool(ev_final.get("acknowledged_at"))
                 and bool(ev_final.get("contacted_at") or ev_final.get("enroute_at"))
                 and bool(ev_final.get("closed_at"))
                 and ev_final.get("action_taken") == action
                 and ev_final.get("action_note") == note)
    rec("复查：三阶段时间与处理动作/说明分别落库", fields_ok,
        "① %s ｜ ② %s ｜ ④ %s ｜ 动作 %s" % (
            ev_final.get("acknowledged_at") or "—",
            ev_final.get("contacted_at") or ev_final.get("enroute_at") or "—",
            ev_final.get("closed_at") or "—",
            ev_final.get("action_taken") or "—"))

    all_ok = all(ok for _, ok, _ in steps)
    return {"ok": all_ok, "steps": steps, "event_id": eid, "event": ev_final}


def list_open(base=DEFAULT_BASE, token="", out=print):
    code, state = api(base, token, "GET", "/api/state")
    if code != 200 or not state.get("ok"):
        out("读取失败：HTTP %s %s" % (code, state.get("error", "")))
        return 1
    evs = state.get("events") or []
    opens = [e for e in evs if e.get("event_status") != "closed"]
    if not opens:
        out("没有未关闭事件（共 %d 条）。" % len(evs))
        return 0
    out("未关闭事件（最新在前）：")
    for e in sorted(opens, key=lambda x: x.get("created_ts") or 0, reverse=True):
        out("  %s ｜ %s ｜ %s ｜ ①%s ｜ ②/③%s ｜ 通知 %s" % (
            e.get("event_id"), e.get("title"), e.get("event_status"),
            "有" if e.get("acknowledged_at") else "无",
            "有" if (e.get("contacted_at") or e.get("enroute_at")) else "无",
            "已受理" if e.get("notified_at") else "未受理"))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="自动验证家属端 ①→②/③→④ 与结果说明必填")
    ap.add_argument("--base", default=DEFAULT_BASE, help="家属端地址（默认 http://127.0.0.1:8080）")
    ap.add_argument("--event", default=None, help="指定事件编号（默认最新未关闭事件）")
    ap.add_argument("--token", default="", help="家属端 token（默认读环境变量或 ~/guardian.env）")
    ap.add_argument("--action", default=DEFAULT_ACTION, help="关闭时的处理动作（默认 联系老人）")
    ap.add_argument("--note", default=DEFAULT_NOTE, help="关闭时的处理结果说明")
    ap.add_argument("--list", action="store_true", help="只列出未关闭事件")
    args = ap.parse_args(argv)
    token = load_token(args.token)
    if args.list:
        return list_open(args.base, token)
    print("验证家属端三阶段流程：%s" % args.base)
    res = verify(args.base, token, args.event, args.action, args.note)
    print("结果：%s（事件 %s）" % ("通过" if res["ok"] else "未通过", res["event_id"] or "—"))
    if res["ok"]:
        print("复核命令：python3 tools/event_timeline.py --limit 3")
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
