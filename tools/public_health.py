#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""外网处理页健康检查（只探活，不发送 token、不改数据）。

检查目标：读取 GUARDIAN_PUBLIC_URL（环境变量或 ~/guardian.env，绝不打印 token），
请求外网根路径 `/`，期望返回 HTTP 401（隧道通且无 token 被拒）。
不请求带 token 的链接，也不读取/输出任何令牌值。

用法：
  python3 tools/public_health.py
  python3 tools/public_health.py --url https://xxx.cpolar.top --json
  python3 tools/public_health.py --quiet          # 仅异常/提示输出（systemd timer 用）

退出码：0 = 正常（HTTP 401 或指定期望码）；1 = 无法读取/访问地址；2 = 状态码不符（含 000）。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _clean_url(raw):
    raw = (raw or "").strip().split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if not raw.startswith(("https://", "http://")) or len(raw) <= len("https://"):
        return ""
    return raw


def read_env_url(env_file=None):
    """从环境变量或 env 文件读取 GUARDIAN_PUBLIC_URL（仅该键，不输出其它行）。"""
    if os.environ.get("GUARDIAN_PUBLIC_URL"):
        return _clean_url(os.environ["GUARDIAN_PUBLIC_URL"])
    candidates = []
    if env_file:
        candidates.append(os.path.expanduser(env_file))
    else:
        candidates.append(os.path.expanduser("~/guardian.env"))
    for path in candidates:
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("GUARDIAN_PUBLIC_URL="):
                        return _clean_url(line.split("=", 1)[1])
        except OSError:
            continue
    return ""


def check(url, timeout=8.0, expect=401):
    """返回 (ok, status_code, error)。只请求根路径，不跟带 token 的 URL。"""
    base = _clean_url(url)
    if not base:
        return False, None, "未配置或无效的 GUARDIAN_PUBLIC_URL"
    req = urllib.request.Request(base + "/", method="GET",
                                 headers={"User-Agent": "GuardianStarHealth/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            code = resp.getcode()
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception as e:  # noqa: BLE001
        return False, None, "%s: %s" % (type(e).__name__, str(e)[:120])
    ok = (int(expect) == int(code))
    return ok, code, ("" if ok else "期望 HTTP %s，实际 %s" % (expect, code))


def main(argv=None):
    ap = argparse.ArgumentParser(description="守护星外网处理页健康检查（不发送 token）")
    ap.add_argument("--url", default="", help="覆盖 GUARDIAN_PUBLIC_URL（只填协议+主机，不带 token）")
    ap.add_argument("--env-file", default="", help="guardian.env 路径（默认 ~/guardian.env）")
    ap.add_argument("--timeout", type=float, default=8.0)
    ap.add_argument("--expect", type=int, default=401, help="期望的根路径 HTTP 状态码（默认 401）")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    ap.add_argument("--quiet", action="store_true",
                    help="只在异常时输出（成功时不输出；供 systemd timer 使用）")
    args = ap.parse_args(argv)

    url = _clean_url(args.url) or read_env_url(args.env_file)
    ok, code, err = check(url, timeout=args.timeout, expect=args.expect)
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    result = {"ok": ok, "url": url, "http_code": code, "expect": args.expect,
              "error": err, "checked_at": ts}
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    elif not ok:
        print("[ALERT] %s 外网处理页健康检查失败：%s %s"
              % (ts, url or "(未配置 GUARDIAN_PUBLIC_URL)", err))
    elif not args.quiet:
        print("[OK] %s 外网处理页可达且无 token 被拒：%s/ -> HTTP %s"
              % (ts, url, code))
    if ok:
        return 0
    return 1 if code is None else 2


if __name__ == "__main__":
    sys.exit(main())
