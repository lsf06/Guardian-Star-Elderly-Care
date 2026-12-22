#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动同步 cpolar 当前公网地址到 ~/guardian.env 的 GUARDIAN_PUBLIC_URL。

为什么需要：
  cpolar 免费档每次重开隧道地址会变（例如 502467b6 → 571be8bb → 69740821 → 449c2913）。
  本脚本通过 cpolar 本机 Web UI API（http://127.0.0.1:9200）用你自己的
  cpolar 账号登录，读取在线隧道列表里的 https 地址，校验外网根路径返回 401
  后，原子更新 ~/guardian.env 的 GUARDIAN_PUBLIC_URL，并重启 guardian.service。

凭据与安全：
  - cpolar 账号只放 ~/cpolar.env（chmod 600，不进 Git，不被 guardian.service 加载），
    不放在 ~/guardian.env，不打印、不写日志：
        CPOLAR_EMAIL=你的cpolar登录邮箱
        CPOLAR_PASSWORD=你的cpolar登录密码
        CPOLAR_TUNNEL_NAME=website   # 可选，默认 website
  - 本脚本只请求 127.0.0.1:9200 与要校验的 https 地址（GET /，不带 token）。
  - 若未配置 ~/cpolar.env，退出 0 并提示（定时器静默跳过），不会改任何配置。

用法：
  python3 deploy/cpolar_url_sync.py --dry-run   # 只看识别到的地址，不写不重启
  sudo python3 deploy/cpolar_url_sync.py        # 写回并重启 guardian.service
  sudo bash deploy/install_cpolar_url_sync.sh   # 安装每 5 分钟自动检查的 systemd timer
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_API = "http://127.0.0.1:9200"
_URL_RE = re.compile(r"https://[A-Za-z0-9.-]+\.cpolar\.(?:top|cn)(?::\d+)?(?:/[^\s\"'<>]*)?")


def _geteuid():
    fn = getattr(os, "geteuid", None)
    return fn() if fn else -1


def repo_owner_home():
    """systemd 以 root 运行时，按仓库目录属主定位 /home/lsf（避免写成 /root）。"""
    if _geteuid() == 0:
        try:
            import pwd
            st = os.stat(ROOT)
            return pwd.getpwuid(st.st_uid).pw_dir
        except Exception:  # noqa: BLE001
            pass
    return os.path.expanduser("~")


def read_env(path):
    """读取 KEY=VALUE 文件，返回 dict；忽略注释与空行，去掉首尾引号。"""
    vals = {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
                    v = v[1:-1]
                vals[k] = v
    except OSError:
        return {}
    return vals


def normalize_url(url):
    """只接受 https://<*.cpolar.top|cn>，去掉查询串/片段/尾部斜杠。"""
    if not isinstance(url, str):
        return ""
    url = url.strip().split()[0] if url.strip() else ""
    if not url.startswith("https://"):
        return ""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not re.match(r"^[a-z0-9.-]+\.cpolar\.(?:top|cn)$", host):
        return ""
    netloc = parts.netloc if parts.netloc else host
    # 去掉 userinfo 之类异常形式，只保留 host[:port]
    netloc = netloc.rsplit("@", 1)[-1]
    return "https://%s" % netloc


def pick_tunnel_url(data, want_name="website"):
    """从 cpolar /api/v1/tunnels 的 JSON 里挑 https 公网地址（偏好指定隧道名）。"""
    found = []

    def walk(obj, name=""):
        if isinstance(obj, dict):
            cur = obj.get("name") or obj.get("tunnel_name") or obj.get("tunnelName") or name
            cur = str(cur or "")
            for v in obj.values():
                if isinstance(v, str):
                    for m in _URL_RE.finditer(v):
                        u = normalize_url(m.group(0))
                        if u:
                            found.append((cur, u))
                elif isinstance(v, (dict, list)):
                    walk(v, cur)
        elif isinstance(obj, list):
            for v in obj:
                walk(v, name)

    walk(data)
    uniq = []
    seen = set()
    for n, u in found:
        if u not in seen:
            seen.add(u)
            uniq.append((n, u))
    if want_name:
        for n, u in uniq:
            if n == want_name:
                return u
    return uniq[0][1] if uniq else ""


def _request_json(url, payload=None, token="", timeout=6.0):
    data = None
    headers = {"User-Agent": "GuardianStarSync/1.0"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer %s" % token
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
    return json.loads(raw)


def _find_token(obj):
    if isinstance(obj, dict):
        for key in ("token", "access_token", "accessToken", "jwt"):
            v = obj.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip()
        for v in obj.values():
            if isinstance(v, (dict, list)):
                t = _find_token(v)
                if t:
                    return t
    elif isinstance(obj, list):
        for v in obj:
            t = _find_token(v)
            if t:
                return t
    return ""


def fetch_url_from_cpolar_api(email, password, api_base=DEFAULT_API,
                              tunnel_name="website", timeout=6.0):
    """用 cpolar 本机 Web UI 登录并读取在线隧道；失败抛 RuntimeError（不包含凭据）。"""
    base = (api_base or DEFAULT_API).rstrip("/")
    try:
        login = _request_json(base + "/api/v1/user/login",
                              payload={"email": email, "password": password},
                              timeout=timeout)
    except urllib.error.HTTPError as e:
        raise RuntimeError("cpolar 本机登录被拒 HTTP %s（检查 CPOLAR_EMAIL/CPOLAR_PASSWORD）" % e.code)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("连不上 cpolar 本机 Web API %s：%s" % (base, type(e).__name__))
    token = _find_token(login)
    if not token:
        code = login.get("code") if isinstance(login, dict) else "?"
        message = str(login.get("message") or login.get("msg") or "")[:160] if isinstance(login, dict) else ""
        raise RuntimeError("cpolar 本机登录未返回 token（code=%s，message=%s）" % (code, message or "无说明"))
    try:
        tunnels = _request_json(base + "/api/v1/tunnels", token=token, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise RuntimeError("读取 cpolar 隧道列表失败 HTTP %s" % e.code)
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("读取 cpolar 隧道列表失败：%s" % type(e).__name__)
    url = pick_tunnel_url(tunnels, tunnel_name)
    if not url:
        raise RuntimeError("cpolar 隧道列表里没有找到 https 公网地址")
    return url


def url_returns_401(url, timeout=8.0):
    """校验外网根路径返回 401（隧道通 + 无 token 被拒）；不发送 token。"""
    req = urllib.request.Request(url.rstrip("/") + "/", method="GET",
                                 headers={"User-Agent": "GuardianStarSync/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            code = r.getcode()
    except urllib.error.HTTPError as e:
        code = e.code
    except Exception:  # noqa: BLE001
        return False
    return int(code) == 401


def update_env_url(path, new_url):
    """原子更新/追加 GUARDIAN_PUBLIC_URL，保留其它行、原属主与 600 权限。返回是否改动。"""
    new_url = normalize_url(new_url)
    if not new_url:
        raise ValueError("无效的 https://*.cpolar.top|cn 地址")
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []
    out = []
    replaced = False
    for line in lines:
        if line.strip().startswith("GUARDIAN_PUBLIC_URL="):
            if not replaced:
                out.append("GUARDIAN_PUBLIC_URL=%s" % new_url)
                replaced = True
            continue
        out.append(line)
    if not replaced:
        out.append("GUARDIAN_PUBLIC_URL=%s" % new_url)
    if len(out) == len(lines) and all(a == b for a, b in zip(out, lines)):
        return False
    new_text = "\n".join(out) + "\n"
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".guardian.env.", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(new_text)
        try:
            st = os.stat(path)
            if hasattr(os, "chown") and _geteuid() == 0:
                os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:
            pass
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return True


def restart_guardian(dry_run=False):
    if dry_run:
        return False
    cmd = ["systemctl", "restart", "guardian.service"]
    if os.name != "nt" and _geteuid() != 0:
        cmd = ["sudo", "-n"] + cmd
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=25, text=True)
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def main(argv=None):
    home = repo_owner_home()
    default_env = os.path.join(home, "guardian.env")
    default_cred = os.path.join(home, "cpolar.env")
    ap = argparse.ArgumentParser(description="自动同步 cpolar 当前公网地址到 guardian.env（不打印凭据）")
    ap.add_argument("--env-file", default=default_env, help="guardian.env 路径")
    ap.add_argument("--cred-file", default=default_cred, help="cpolar 账号文件（600，仅本机脚本读取）")
    ap.add_argument("--dry-run", action="store_true", help="只显示，不写文件、不重启")
    ap.add_argument("--no-restart", action="store_true", help="更新后不重启 guardian.service")
    ap.add_argument("--quiet", action="store_true", help="成功/跳过时不打印（systemd timer 用）")
    args = ap.parse_args(argv)

    cred = read_env(args.cred_file)
    email = cred.get("CPOLAR_EMAIL", "")
    password = cred.get("CPOLAR_PASSWORD", "")
    tunnel = cred.get("CPOLAR_TUNNEL_NAME", "website") or "website"
    api_base = cred.get("CPOLAR_API_BASE", DEFAULT_API) or DEFAULT_API
    if not email or not password:
        if not args.quiet:
            print("未配置 cpolar 账号（%s 需要 CPOLAR_EMAIL / CPOLAR_PASSWORD），跳过自动同步；"
                  "仍可手动更新 GUARDIAN_PUBLIC_URL。" % args.cred_file)
        return 0
    try:
        url = fetch_url_from_cpolar_api(email, password, api_base, tunnel)
    except RuntimeError as e:
        print("[WARN] %s" % e)
        return 2
    if not url_returns_401(url):
        print("[WARN] 获取到候选地址 %s，但外网根路径未返回 401（隧道未上线或地址不可达），暂不写入。" % url)
        return 2
    current = normalize_url(read_env(args.env_file).get("GUARDIAN_PUBLIC_URL", ""))
    if current == url:
        if not args.quiet:
            print("[OK] cpolar 地址未变化：%s" % url)
        return 0
    if args.dry_run:
        print("[DRY-RUN] 当前 %s -> 将更新为 %s（未写入）" % (current or "未设置", url))
        return 0
    changed = update_env_url(args.env_file, url)
    print("[UPDATE] GUARDIAN_PUBLIC_URL：%s -> %s" % (current or "未设置", url))
    if changed and not args.no_restart:
        ok = restart_guardian()
        print("[RESTART] guardian.service：%s" % ("已重启（新地址进入推送文案）" if ok
                                                  else "未自动重启成功，请手动 sudo systemctl restart guardian.service"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
