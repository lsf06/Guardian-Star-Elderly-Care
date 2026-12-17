#!/usr/bin/env bash
# 守护星常用操作菜单（把手册里要敲的命令集中到一处）
# 用法：在树莓派终端执行  bash ~/Guardian-Star-Elderly-Care/tools/guardian_helper.sh
# 说明：只能替代“敲命令”；按红/绿键、遮挡雷达、拔 TX 线、网页点击仍需人工操作。

set -u
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 1
if [ -f "$HOME/guardian.env" ]; then
  set -a
  . "$HOME/guardian.env"
  set +a
fi
if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

line() { printf '\n----------------------------------------\n'; }
pause() { read -r -p "按回车继续..." _; }

start_guardian() {
  line
  echo "将启动整机（窗口保持开着；Ctrl+C 停止）"
  echo "参数：--door-open-level 0 --checkin-times 9:00,20:00"
  exec python3 src/guardian_main.py \
    --port /dev/ttyAMA0 --pin-door 18 --pin-button 17 --pin-sos 27 \
    --door-open-level 0 --device-name 客厅设备
}

start_family() {
  line
  echo "树莓派 IP：$(hostname -I | awk '{print $1}')"
  echo "页面地址：http://$(hostname -I | awk '{print $1}'):8080/?token=${GUARDIAN_FAMILY_TOKEN:-（未设置，请检查 ~/guardian.env）}"
  echo "将启动家属端（窗口保持开着；Ctrl+C 停止）"
  exec python3 src/family_center.py --host 0.0.0.0 --port 8080
}

checkin_test() {
  local t
  read -r -p "输入点名时间 HH:MM（直接回车 = 自动设为当前时间 +1 分钟）: " t
  if [ -z "${t:-}" ]; then
    t="$(date -d '+1 minute' +%H:%M)"
  fi
  line
  echo "整机将在 $t 触发定时平安确认。"
  echo "  正常回应：到点播 checkin.wav 后 30 秒内按【绿键】→ 播 resolved.wav"
  echo "  无人回应：到点什么都不按 → 15 秒后二次提醒 → 30 秒后创建未完成主动确认事件并推送"
  echo "（如果整机已在别的窗口运行，请先在那里 Ctrl+C 停掉）"
  sleep 2
  exec python3 src/guardian_main.py \
    --port /dev/ttyAMA0 --pin-door 18 --pin-button 17 --pin-sos 27 \
    --door-open-level 0 --checkin-times "$t" --device-name 客厅设备
}

block443() {
  line
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" && echo "(上面是已有 REJECT 规则)" || echo "当前没有 REJECT 规则"
  $SUDO iptables -I OUTPUT -p tcp --dport 443 -j REJECT
  echo "已阻断外网 HTTPS(443)（SSH 和 8080 不受影响）。"
  echo "现在到整机窗口【按一下红键】，等 5~10 秒，应看到："
  echo "  [SOS] 事件 EV-... 已创建并落盘 / [EVENT] SOS 通知未成功发送 / 音箱播 sos_offline.wav"
  echo "微信此时收不到；页面出现新事件且通知状态为失败/待发送。"
  echo "然后按回车，脚本会解除阻断："
  pause
  $SUDO iptables -D OUTPUT -p tcp --dport 443 -j REJECT
  echo "已解除阻断。当前 OUTPUT 里剩余的 REJECT："
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "  无（已清干净）"
  echo "之后回到整机窗口：按 Ctrl+C 停掉整机 → 重新启动 → 看恢复未关闭事件与自动补发。"
}

check_rules() {
  line
  echo "当前 OUTPUT 规则里的 REJECT："
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "  无（干净）"
}

autostart() {
  line
  echo "先停掉手动运行的 guardian_main.py 和 family_center.py（各自窗口 Ctrl+C），否则会抢串口/端口。"
  pause
  $SUDO cp deploy/guardian.service deploy/family-center.service /etc/systemd/system/
  $SUDO systemctl daemon-reload
  $SUDO systemctl enable --now guardian.service family-center.service
  systemctl status guardian.service family-center.service --no-pager || true
  echo ""
  bash deploy/verify_autostart.sh || true
  echo ""
  echo "期望上面最后一行是：开机自启验证: PASS"
  echo "如需验证重启后自启，请执行：sudo reboot；重新登录后再运行 bash deploy/verify_autostart.sh"
}

capture_all() {
  line
  echo "采集日：capture.py 要占用 /dev/ttyAMA0。"
  echo "请先停掉整机：已配 systemd → sudo systemctl stop guardian.service；否则在窗口1按 Ctrl+C。"
  echo "采集共约 2 小时 20 分钟，过程中按屏幕提示做动作（空房/坐着/走动/躺下/出门/遮挡）。"
  pause
  for args in \
    "empty --minutes 2" \
    "sit --minutes 120" \
    "moving --minutes 3" \
    "lie --minutes 3 --event-at 20" \
    "exit --minutes 3 --event-at 20 --pin-door 18 --door-open-level 0" \
    "occlusion --minutes 3 --session occl_sofa"; do
    read -r -p "按回车开始 capture --label $args （中途可 Ctrl+C 退出）..." _
    python3 src/capture.py --label $args || true
  done
  python3 src/sweep.py data/guardian.csv || true
  echo "采集完成。恢复整机：sudo systemctl start guardian.service（或手动重新运行整机）"
}

show_status() {
  line
  echo "树莓派 IP：$(hostname -I | awk '{print $1}')"
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "iptables OUTPUT：无 REJECT 规则"
  echo "systemd 服务（未安装会提示 not-found）："
  systemctl is-active guardian.service family-center.service 2>/dev/null || true
  echo "最近 5 条事件："
  python3 - <<'PY'
import sqlite3
con = sqlite3.connect("data/guardian_events.db")
for row in con.execute("select event_id,event_type,event_status,notification_status,created_at from events order by created_ts desc limit 5"):
    print(" ", row)
PY
}

while true; do
  line
  echo "守护星常用操作菜单"
  echo "  1) 启动整机 guardian_main（前台，Ctrl+C 停止）"
  echo "  2) 启动家属端 family_center（前台，Ctrl+C 停止）"
  echo "  3) 场景③ 定时平安确认：自动设 1 分钟后的时间启动整机（可手输 HH:MM）"
  echo "  4) 场景② 断网测试：阻断 443 → 你去按红键 → 按回车解除阻断"
  echo "  5) 检查有没有残留的 iptables 443 REJECT 规则"
  echo "  6) 安装并启用 systemd 开机自启 + 运行 verify_autostart.sh"
  echo "  7) 采集日：依次运行 empty/sit/moving/lie/exit/occlusion + sweep"
  echo "  8) 查看当前状态（IP / iptables / systemd / 最近 5 条事件）"
  echo "  0) 退出"
  read -r -p "输入编号后回车: " choice
  case "${choice:-}" in
    1) start_guardian ;;
    2) start_family ;;
    3) checkin_test ;;
    4) block443 ;;
    5) check_rules ;;
    6) autostart ;;
    7) capture_all ;;
    8) show_status ;;
    0|q|Q) exit 0 ;;
    *) echo "无效编号：${choice:-}" ;;
  esac
done
