#!/usr/bin/env bash
# 演示完一条命令恢复原样：
#   bash ~/Guardian-Star-Elderly-Care/tools/restore_after_demo.sh
# 动作：停手动进程 → 清 443 阻断 → 启动 systemd（含 cpolar，如已安装）
#       → verify_autostart.sh → public_health.py → 最近事件/未关闭提示。
# 不关闭事件、不打印 token、不重启树莓派。退出码 0=核心恢复通过，1=有项目需处理。

set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi
FAIL=0
WARN=0

step() { printf '\n=== %s ===\n' "$*"; }
ok()   { printf '  [OK] %s\n' "$*"; }
warn() { WARN=$((WARN + 1)); printf '  [注意] %s\n' "$*"; }
bad()  { FAIL=$((FAIL + 1)); printf '  [失败] %s\n' "$*"; }

is_active() { systemctl is-active --quiet "$1" 2>/dev/null; }
unit_exists() {
  local state
  state="$(systemctl show -p LoadState --value "$1" 2>/dev/null || true)"
  [ -n "$state" ] && [ "$state" != "not-found" ]
}

step "1/6 停止手动演示进程（systemd 服务先停，稍后统一重新拉起）"
$SUDO systemctl stop guardian.service family-center.service 2>/dev/null || true
$SUDO pkill -f "src/guardian_main.py" 2>/dev/null || true
$SUDO pkill -f "src/family_center.py" 2>/dev/null || true
sleep 1
if pgrep -f "src/guardian_main.py" >/dev/null 2>&1 || pgrep -f "src/family_center.py" >/dev/null 2>&1; then
  warn "仍有手动进程未退出（可回到对应窗口按 Ctrl+C）"
else
  ok "没有手动整机/家属端进程残留"
fi

step "2/6 清除 443 阻断残留"
removed=0
if command -v iptables >/dev/null 2>&1; then
  while $SUDO iptables -C OUTPUT -p tcp --dport 443 -j REJECT 2>/dev/null; do
    $SUDO iptables -D OUTPUT -p tcp --dport 443 -j REJECT 2>/dev/null || break
    removed=$((removed + 1))
  done
  if [ "$removed" -gt 0 ]; then
    ok "已移除 $removed 条 443 REJECT 规则"
  else
    ok "没有 443 REJECT 残留"
  fi
else
  warn "未找到 iptables，跳过 443 检查"
fi

step "3/6 启动 systemd 服务"
$SUDO systemctl start guardian.service family-center.service 2>/dev/null || true
if unit_exists cpolar.service; then
  $SUDO systemctl start cpolar.service 2>/dev/null || true
fi
if unit_exists guardian-cpolar-sync.timer; then
  $SUDO systemctl start guardian-cpolar-sync.timer 2>/dev/null || true
fi
sleep 2

if is_active guardian.service; then
  ok "guardian.service active"
else
  bad "guardian.service 未运行（看 systemctl status guardian.service / journalctl -u guardian.service -n 50）"
fi
if is_active family-center.service; then
  ok "family-center.service active"
else
  bad "family-center.service 未运行（看 systemctl status family-center.service / journalctl -u family-center.service -n 50）"
fi
if unit_exists cpolar.service; then
  if is_active cpolar.service; then
    ok "cpolar.service active"
  else
    warn "cpolar.service 未运行（外网处理页会打不开；稍后按 0.7 重启 cpolar）"
  fi
else
  warn "未安装 cpolar.service（只影响外网处理页，不影响局域网页面与本地恢复）"
fi
if unit_exists guardian-cpolar-sync.timer; then
  if is_active guardian-cpolar-sync.timer; then
    ok "guardian-cpolar-sync.timer active"
  else
    warn "guardian-cpolar-sync.timer 未运行（地址变化不会自动同步；执行 sudo systemctl start guardian-cpolar-sync.timer）"
  fi
fi

step "4/6 校验开机自启与端口（deploy/verify_autostart.sh）"
if bash deploy/verify_autostart.sh; then
  ok "verify_autostart.sh 通过（末行应为 PASS）"
else
  bad "verify_autostart.sh 未通过，按上面 FAIL 行处理"
fi

step "5/6 检查 443 残留与公网入口"
if command -v iptables >/dev/null 2>&1; then
  if $SUDO iptables -C OUTPUT -p tcp --dport 443 -j REJECT 2>/dev/null; then
    bad "仍有 443 REJECT 残留；执行 sudo iptables -D OUTPUT -p tcp --dport 443 -j REJECT"
  else
    ok "无 443 REJECT 残留"
  fi
  other="$($SUDO iptables -nL OUTPUT 2>/dev/null | grep "REJECT" || true)"
  if [ -n "$other" ]; then
    warn "OUTPUT 里还有其他 REJECT 规则（未自动删除，确认是否演示残留）："
    printf '%s\n' "$other" | sed 's/^/    /'
  fi
fi
if command -v python3 >/dev/null 2>&1; then
  # 旧终端可能还留着旧 GUARDIAN_PUBLIC_URL；env -u 强制按当前 ~/guardian.env 检查。
  if env -u GUARDIAN_PUBLIC_URL python3 tools/public_health.py; then
    ok "外网处理页可达且无 token 被拒（HTTP 401）"
  else
    warn "外网处理页检查未通过（不影响本地恢复）；可等 5 分钟自动同步后重跑本脚本，或按 0.7 重启 cpolar"
  fi
else
  warn "未找到 python3，跳过外网健康检查"
fi

step "6/6 最近 3 条事件与未关闭提醒"
if command -v python3 >/dev/null 2>&1; then
  python3 tools/event_timeline.py --limit 3 2>/dev/null || warn "读取事件时间线失败"
  python3 - <<'PY'
import os
import sqlite3

path = "data/guardian_events.db"
if not os.path.exists(path):
    print("  [OK] 还没有事件库")
    raise SystemExit(0)
con = sqlite3.connect(path)
try:
    rows = con.execute(
        "select event_id, event_type, event_status from events "
        "where event_status != 'closed' order by created_ts desc"
    ).fetchall()
finally:
    con.close()
if rows:
    print("  [注意] 还有 %d 条未关闭事件，请用手机处理页按 ①→②/③→④ 关闭：" % len(rows))
    for row in rows[:5]:
        print("    %s  %s  %s" % row)
else:
    print("  [OK] 没有未关闭事件（全部已闭环）")
PY
else
  warn "未找到 python3，跳过事件检查"
fi

echo
if [ "$FAIL" -eq 0 ]; then
  echo "=== 恢复完成：核心检查通过（警告 $WARN 项）==="
  echo "对照：guardian/family-center 两行 active + verify_autostart PASS + 无残留 REJECT + 最近事件 closed。"
  echo "如果上面提示有未关闭事件，用手机处理页按 ①→②/③→④ 关闭，即回到原样。"
  exit 0
fi
echo "=== 恢复未完全通过：$FAIL 项失败，$WARN 项警告 ==="
echo "请把上面 [失败] 行发我；或按 docs/答辩稿_现场演示.md 十五、事故预案处理。"
exit 1
