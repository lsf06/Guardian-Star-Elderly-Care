#!/usr/bin/env bash
# 开机自启（systemd）验证脚本 —— 在树莓派真机上运行
#
# 用法：
#   bash deploy/verify_autostart.sh
#   bash deploy/verify_autostart.sh --restart-test
#
# 验证内容：guardian.service / family-center.service 已 enable 且 active、
# 服务在本次开机后启动、~/guardian.env 权限不收组/其他人可读、家属端端口监听。
# --restart-test 会 kill 掉 guardian.service 主进程，验证 Restart=always 能拉起
#（约中断 5 秒，不要在演示或看护中运行）。
#
# 本脚本只验证 systemd 配置与进程状态；硬件链路验收见《从零到一实现步骤》第 3、4 节，
# 硬件看门狗与断电恢复未实现，重启后仍需人工确认。

set -u

GUARDIAN_SVC="guardian.service"
FAMILY_SVC="family-center.service"
FAMILY_PORT="${GUARDIAN_FAMILY_PORT:-8080}"
RESTART_TEST=0
PASS_N=0
WARN_N=0
FAIL_N=0

usage() {
  sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
  case "$arg" in
    --restart-test) RESTART_TEST=1 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数：$arg（可用：--restart-test、--help）" >&2; exit 2 ;;
  esac
done

pass() { PASS_N=$((PASS_N + 1)); printf '  PASS  %s\n' "$*"; }
warn() { WARN_N=$((WARN_N + 1)); printf '  WARN  %s\n' "$*"; }
fail() { FAIL_N=$((FAIL_N + 1)); printf '  FAIL  %s\n' "$*"; }

echo "开机自启验证（systemd）"

if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
  fail "当前环境没有运行 systemd（Windows / 容器 / 仿真环境）；请在树莓派真机上运行本脚本"
  echo
  echo "开机自启验证: FAIL（$FAIL_N 项未通过）"
  exit 1
fi

if [ "$(id -u)" -eq 0 ] && [ -n "${SUDO_USER:-}" ]; then
  TARGET_USER="$SUDO_USER"
else
  TARGET_USER="$(id -un)"
fi
TARGET_HOME="$(getent passwd "$TARGET_USER" 2>/dev/null | cut -d: -f6)"
[ -n "${TARGET_HOME:-}" ] || TARGET_HOME="$HOME"
ENV_FILE="$TARGET_HOME/guardian.env"

check_service() {
  local svc="$1" required="$2"
  local state enabled active pid boot_str boot_ts raw started start_ts

  state="$(systemctl show -p LoadState --value "$svc" 2>/dev/null || true)"
  if [ "$state" = "not-found" ]; then
    if [ "$required" = "1" ]; then
      fail "$svc 未安装（/etc/systemd/system/$svc 不存在；按手册第 5 节部署）"
    else
      warn "$svc 未安装（可选服务；需要家属端网页时按 deploy/README.md 部署）"
    fi
    return
  fi

  enabled="$(systemctl is-enabled "$svc" 2>/dev/null || true)"
  if [ "$enabled" = "enabled" ]; then
    pass "$svc 已设为开机自启（enabled）"
  else
    fail "$svc 未设为开机自启（当前：${enabled:-unknown}；执行 sudo systemctl enable $svc）"
  fi

  active="$(systemctl is-active "$svc" 2>/dev/null || true)"
  pid="$(systemctl show -p MainPID --value "$svc" 2>/dev/null || echo 0)"
  if [ "$active" = "active" ] && [ "${pid:-0}" -gt 0 ]; then
    pass "$svc 正在运行（active，PID $pid）"
  else
    fail "$svc 未在运行（当前：${active:-unknown}，MainPID=${pid:-0}；看 journalctl -u $svc -n 50）"
  fi

  boot_str="$(uptime -s 2>/dev/null || true)"
  raw="$(systemctl show -p ActiveEnterTimestamp --value --timestamp=unix "$svc" 2>/dev/null || true)"
  start_ts=""
  case "$raw" in
    @*) start_ts="${raw#@}"; start_ts="${start_ts%%.*}" ;;
  esac
  started=""
  if [ -z "$start_ts" ]; then
    started="$(systemctl show -p ActiveEnterTimestamp --value "$svc" 2>/dev/null || true)"
    if [ -n "$started" ]; then
      start_ts="$(date -d "$started" +%s 2>/dev/null || true)"
    fi
  fi
  boot_ts=""
  if [ -n "$boot_str" ]; then
    boot_ts="$(date -d "$boot_str" +%s 2>/dev/null || true)"
  fi
  if [ -n "$start_ts" ] && [ -n "$boot_ts" ]; then
    if [ "$start_ts" -ge "$((boot_ts - 2))" ]; then
      pass "$svc 在本次开机后启动（$(date -d "@$start_ts" '+%H:%M:%S')）"
    else
      fail "$svc 启动时间早于本次开机（$(date -d "@$start_ts" '+%m-%d %H:%M:%S')）；请重启后再验证"
    fi
  else
    warn "$svc 无法比对开机时间（ActiveEnterTimestamp=${started:-$raw}），请 reboot 后重跑本脚本确认"
  fi
}

if [ -f "$ENV_FILE" ]; then
  mode="$(stat -c %a "$ENV_FILE" 2>/dev/null || true)"
  if [ -n "$mode" ] && printf '%s' "$mode" | grep -Eq '^[0-7]{3,4}$'; then
    if [ "$((8#$mode & 8#077))" -eq 0 ]; then
      pass "$ENV_FILE 权限 $mode（组/其他人不可读）"
    else
      fail "$ENV_FILE 权限 $mode 过宽；执行 chmod 600 $ENV_FILE"
    fi
  else
    warn "$ENV_FILE 权限无法读取（stat 输出：${mode:-空}）"
  fi
else
  warn "未找到 $ENV_FILE（设备端可不配推送，但 family-center 没 token 会拒绝启动；按手册 3.5 创建）"
fi

check_service "$GUARDIAN_SVC" 1
check_service "$FAMILY_SVC" 0

if command -v ss >/dev/null 2>&1; then
  port_up() { ss -ltn 2>/dev/null | awk '{print $4}' | grep -qE "[:.]${FAMILY_PORT}$"; }
  for _ in 1 2 3 4 5 6; do
    port_up && break
    sleep 0.5
  done
  if port_up; then
    pass "家属端端口 ${FAMILY_PORT} 正在监听"
  elif systemctl is-active --quiet "$FAMILY_SVC" 2>/dev/null; then
    fail "家属端服务 active 但端口 ${FAMILY_PORT} 未监听（查 guardian.env 与 journalctl -u $FAMILY_SVC）"
  else
    warn "家属端端口 ${FAMILY_PORT} 未监听（服务未启用时正常）"
  fi
else
  warn "系统没有 ss 命令，跳过端口 ${FAMILY_PORT} 监听检查"
fi

if [ "$RESTART_TEST" -eq 1 ]; then
  if ! systemctl is-active --quiet "$GUARDIAN_SVC" 2>/dev/null; then
    warn "跳过 --restart-test：$GUARDIAN_SVC 当前未运行"
  else
    old_pid="$(systemctl show -p MainPID --value "$GUARDIAN_SVC" 2>/dev/null || echo 0)"
    if ! kill -9 "$old_pid" 2>/dev/null; then
      fail "无法向 $GUARDIAN_SVC（PID $old_pid）发送 SIGKILL；请用 $TARGET_USER 用户或 root 运行"
    else
      new_pid=0
      ok=0
      for _ in $(seq 1 20); do
        sleep 1
        new_pid="$(systemctl show -p MainPID --value "$GUARDIAN_SVC" 2>/dev/null || echo 0)"
        if systemctl is-active --quiet "$GUARDIAN_SVC" 2>/dev/null \
          && [ "${new_pid:-0}" -gt 0 ] && [ "$new_pid" != "$old_pid" ]; then
          ok=1
          break
        fi
      done
      if [ "$ok" -eq 1 ]; then
        pass "$GUARDIAN_SVC 主进程被 kill 后自动拉起（PID $old_pid → $new_pid）"
      else
        fail "$GUARDIAN_SVC 被 kill 后 20 秒内未自动拉起（检查 Restart=always 与 journalctl -u $GUARDIAN_SVC）"
      fi
    fi
  fi
fi

echo
if [ "$FAIL_N" -eq 0 ]; then
  echo "开机自启验证: PASS（$PASS_N 项通过，$WARN_N 项警告）"
  echo "提示：部署后先跑一次；sudo reboot 后再跑一次，确认所有服务仍为本次开机后启动。"
  exit 0
fi
echo "开机自启验证: FAIL（$FAIL_N 项未通过，$PASS_N 项通过，$WARN_N 项警告）"
exit 1
