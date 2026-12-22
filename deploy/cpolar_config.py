# -*- coding: utf-8 -*-
"""cpolar.yml 最小化改写：删除样例 ssh 隧道、保证有指向 8080 的 http 隧道。

只做文本级处理，不打印/不改动 authtoken 与其它顶层配置。
供 deploy/setup_cpolar_daemon.sh 调用；也可单独 --check。

用法：
  python3 deploy/cpolar_config.py --check /usr/local/etc/cpolar/cpolar.yml
  python3 deploy/cpolar_config.py --in old.yml --out new.yml [--port 8080] [--subdomain 你的保留子域]
"""
import argparse
import re
import sys

_CHILD_KEY = re.compile(r"^([A-Za-z0-9_.-]+):\s*(#.*)?$")


def has_authtoken(text):
    return re.search(r"^authtoken:\s*\S+", text, re.M) is not None


def _split_tunnels(lines):
    """返回 (tunnels 行号, block_end)。没有 tunnels 段返回 (None, None)。"""
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^tunnels:\s*(#.*)?$", ln):
            start = i
            break
    if start is None:
        return None, None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        ln = lines[j]
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if len(ln) - len(ln.lstrip(" ")) == 0:
            end = j
            break
    return start, end


def _child_indent(block_lines):
    ind = [len(ln) - len(ln.lstrip(" ")) for ln in block_lines
           if ln.strip() and not ln.lstrip().startswith("#")]
    return min(ind) if ind else 2


def _parse_children(block_lines, indent=None):
    """把 tunnels 段（不含 tunnels 行）拆成 [(name, [lines...])]。支持 2/4 空格缩进。"""
    if indent is None:
        indent = _child_indent(block_lines)
    children = []
    cur_name, cur = None, []
    for ln in block_lines:
        stripped = ln[indent:] if ln.startswith(" " * indent) else ""
        m = _CHILD_KEY.match(stripped)
        if m and (len(ln) - len(ln.lstrip(" "))) == indent:
            if cur_name is not None:
                children.append((cur_name, cur))
            cur_name, cur = m.group(1), [ln]
        else:
            if cur_name is not None:
                cur.append(ln)
    if cur_name is not None:
        children.append((cur_name, cur))
    return children


def _is_http_on_port(lines, port):
    t = "\n".join(lines)
    proto = re.search(r"^\s+proto:\s*['\"]?http['\"]?\s*(#.*)?$", t, re.M)
    addr = re.search(r"^\s+addr:\s*['\"]?%d['\"]?\s*(#.*)?$" % int(port), t, re.M)
    return bool(proto and addr)


def _set_subdomain(lines, subdomain):
    out = []
    for ln in lines:
        if re.match(r"^\s+subdomain:\s*", ln):
            continue
        out.append(ln)
        m = re.match(r"^(\s+)proto:\s*", ln)
        if m:
            out.append("%ssubdomain: %s" % (m.group(1), subdomain))
    return out


def transform(text, port=8080, subdomain=None):
    """返回 (new_text, info)。info 含 kept/removed/added 隧道名，不含任何令牌。"""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    start, end = _split_tunnels(lines)
    info = {"kept": [], "removed": [], "added": []}

    if start is None:
        # 没有 tunnels 段：追加
        block = ["tunnels:", "  family:", "    proto: http", "    addr: %d" % int(port)]
        if subdomain:
            block.append("    subdomain: %s" % subdomain)
        while lines and lines[-1].strip() == "":
            lines.pop()
        new_lines = lines + ([""] if lines else []) + block
        info["added"].append("family")
        return "\n".join(new_lines) + "\n", info

    block_lines = lines[start + 1:end]
    indent = _child_indent(block_lines)
    pad = " " * indent
    children = _parse_children(block_lines, indent)
    kept = []
    for name, blines in children:
        if name.lower() == "ssh":
            info["removed"].append(name)
            continue
        kept.append([name, blines])
        info["kept"].append(name)

    has_http = any(_is_http_on_port(bl, port) for _, bl in kept)
    if not has_http:
        blk = [pad + "family:", pad + "  proto: http", pad + "  addr: %d" % int(port)]
        if subdomain:
            blk.append(pad + "  subdomain: %s" % subdomain)
        kept.append(["family", blk])
        info["added"].append("family")
    elif subdomain:
        for idx, (name, bl) in enumerate(kept):
            if _is_http_on_port(bl, port):
                kept[idx] = [name, _set_subdomain(bl, subdomain)]
                break

    new_block = ["tunnels:"]
    for _, bl in kept:
        # 去掉块尾多余空行，块间保留一行空行
        while bl and bl[-1].strip() == "":
            bl.pop()
        new_block.extend(bl)
        new_block.append("")
    if new_block and new_block[-1] == "":
        new_block.pop()

    tail = lines[end:]
    out = lines[:start] + new_block
    if tail:
        out.append("")
        out.extend(tail)
    return "\n".join(out) + "\n", info


def main(argv=None):
    ap = argparse.ArgumentParser(description="cpolar.yml 隧道最小化改写（不打印 token）")
    ap.add_argument("--check", metavar="YML", help="只检查存在 authtoken（存在退出 0）")
    ap.add_argument("--in", dest="src", help="输入 cpolar.yml")
    ap.add_argument("--out", dest="dst", help="输出文件")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--subdomain", default=None, help="可选：保留子域名（需 cpolar 支持/付费档）")
    args = ap.parse_args(argv)

    if args.check:
        try:
            with open(args.check, encoding="utf-8") as f:
                ok = has_authtoken(f.read())
        except OSError as e:
            print("无法读取配置：%s" % e)
            return 2
        if ok:
            print("已配置 authtoken：是")
            return 0
        print("未找到 authtoken：请先在树莓派执行 sudo cpolar authtoken 你的authtoken")
        return 2

    if not args.src or not args.dst:
        ap.error("需要 --in 和 --out（或用 --check）")
    with open(args.src, encoding="utf-8") as f:
        text = f.read()
    if not has_authtoken(text):
        print("输入配置里没有 authtoken，拒绝改写。")
        return 2
    new_text, info = transform(text, port=args.port, subdomain=args.subdomain)
    with open(args.dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(new_text)
    print("隧道改写完成：保留 %s ｜ 删除 %s ｜ 新增 %s" % (
        ",".join(info["kept"]) or "无", ",".join(info["removed"]) or "无",
        ",".join(info["added"]) or "无"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
