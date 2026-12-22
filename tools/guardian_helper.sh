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
  echo "提示：若 systemd 服务在跑，先 sudo systemctl stop guardian.service family-center.service；演示完用菜单 10 恢复原样。"
  echo "将启动整机（窗口保持开着；Ctrl+C 停止）"
  echo "参数：--door-open-level 0 --checkin-times 9:00,20:00"
  exec python3 src/guardian_main.py \
    --port /dev/ttyAMA0 --pin-door 18 --pin-button 17 --pin-sos 27 \
    --door-open-level 0 --device-name 客厅设备
}

start_family() {
  line
  echo "树莓派 IP：$(hostname -I | awk '{print $1}')"
  echo "同一局域网页面：http://$(hostname -I | awk '{print $1}'):8080/?token=${GUARDIAN_FAMILY_TOKEN:-（未设置，请检查 ~/guardian.env）}"
  if [ -n "${GUARDIAN_PUBLIC_URL:-}" ]; then
    echo "外网页面（国内穿透）：${GUARDIAN_PUBLIC_URL%/}/?token=${GUARDIAN_FAMILY_TOKEN:-（未设置，请检查 ~/guardian.env）}"
  else
    echo "外网访问：国内穿透未配置（菜单 9 查看 cpolar 等步骤）"
  fi
  # 已有 systemd 服务在跑时不要再起第二个实例（会端口冲突 Address already in use）
  if systemctl is-active --quiet family-center.service 2>/dev/null; then
    echo "家属端已在后台运行（family-center.service active），无需再启动；"
    echo "直接用手机打开上面的地址即可（打不开先看菜单 8 的状态与日志）。"
    return
  fi
  if command -v ss >/dev/null 2>&1 && ss -ltn 2>/dev/null | grep -q ':8080 '; then
    echo "8080 端口已被占用（可能是残留的 family_center.py 进程）。"
    echo "查看占用：ss -ltnp | grep 8080"
    return
  fi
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

cleanup443() {
  local n=0
  while $SUDO iptables -C OUTPUT -p tcp --dport 443 -j REJECT 2>/dev/null; do
    $SUDO iptables -D OUTPUT -p tcp --dport 443 -j REJECT 2>/dev/null || break
    n=$((n + 1))
  done
  if [ "$n" -gt 0 ]; then
    echo "已解除 443 阻断（移除 $n 条 REJECT 规则，含本次及之前残留）。"
  fi
}

block443() {
  line
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" && echo "(上面是已有 REJECT 规则，结束时会一并清除)" || echo "当前没有 REJECT 规则"
  $SUDO iptables -I OUTPUT -p tcp --dport 443 -j REJECT
  # 防残留：无论是正常按回车、Ctrl+C 还是直接关窗口，退出时都自动移除 443 REJECT。
  # 否则残留规则会阻断所有外网 HTTPS：微信推送发不出、cpolar 隧道也连不上（外网页面打不开）。
  trap 'cleanup443' EXIT
  trap 'cleanup443; exit 130' INT TERM
  echo "已阻断外网 HTTPS(443)（SSH 和 8080 不受影响）。"
  echo "注意：微信推送和 cpolar 隧道都需要 443，测试期间收不到提醒/外网页面打不开属正常；"
  echo "退出或按 Ctrl+C 会自动解除阻断，不会残留。"
  echo "【复测：断网按红键 → 重启设备 → 恢复网络 → 自动补发】"
  echo "  1) 现在到整机窗口【按一下红键】，等 5~10 秒，应看到："
  echo "     [SOS] 事件 EV-... 已创建并落盘 / [EVENT] SOS 通知未成功发送 / 音箱播 sos_offline.wav"
  echo "     微信此时收不到；事件库已有该事件（notification_status=failed）。"
  echo "  2) 保持 443 仍阻断，回到整机窗口按 Ctrl+C 停掉整机（模拟重启；或用菜单 6 的 systemd 则 sudo reboot）。"
  echo "  3) 重新启动整机，启动日志应出现：[EVENT] 恢复未关闭事件 1 条：EV-..."
  echo "  4) 现在按回车解除 443 阻断（模拟恢复联网）。"
  echo "     整机重试退避 20 → 40 → 59 秒封顶（--notify-retry 20，--notify-retry-max 60，--notify-scan 1），"
  echo "     恢复联网后 ≤60 秒内应看到补发成功日志（原事件仍是同一个 EV-...，不新建）；"
  echo "     补发的微信文案开头带【补发｜原始时间 HH:MM，非实时】，不会冒充实时提醒。"
  echo "  5) 留证：bash 里运行 python3 tools/event_timeline.py --limit 3"
  echo "     核对 创建/平台已受理/家属已确认/响应/关闭 各阶段时间分开记录。"
  echo "  补测 A（不重启、只恢复网络）：新按一次红键 → 等失败后【不重启】，回车解除阻断，"
  echo "     等 ≤60 秒应自动补发成功（退避 20 → 40 → 59 秒封顶，扫描 1 秒）。"
  echo "  补测 B（补发成功后再次重启不重复）：补发成功后把整机重启一次，"
  echo "     等 30 秒后微信不应再收到同一条提醒（同一 event_id 已送达不再发送）。"
  echo "  注：④ 关闭事件时处理动作与处理结果说明均必填（后端校验）。"
  pause
  cleanup443
  trap - EXIT INT TERM
  echo "当前 OUTPUT 里剩余的 REJECT："
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "  无（已清干净）"
  echo "若刚才没重启整机：回到整机窗口等它自动补发（≤60 秒），看到 [PUSH]/已发送 即补发成功。"
  echo "补发后再重启一次整机，同一事件不应重复推送（已送达的不会再次发送）。"
}

tunnel_helper() {
  line
  echo "外网访问：老人与家属不在同一局域网时，家属处理网页怎么打开"
  echo "说明：微信推送（WxPusher）本身走公网，异地能收到提醒；要打通的是 8080 处理网页。"
  echo "推荐：国内内网穿透（先 cpolar 或樱花 frp 免费档演示；稳定/固定地址再花生壳或轻量云+frp）。"
  echo "Tailscale 国内实测不可用，已不作为方案。核心代码不用改：family_center 已监听 0.0.0.0:8080 并校验 token。"
  echo ""
  echo "cpolar 快速步骤（本菜单只打印指引，注册/实名/登录需你在浏览器完成）："
  echo "  1) 浏览器打开 https://dashboard.cpolar.com 注册登录，在「验证」页复制 authtoken"
  echo "  2) 树莓派安装：curl -L https://www.cpolar.com/static/downloads/install-release-cpolar.sh | sudo bash"
  echo "  3) 认证：cpolar authtoken 你的authtoken（提示没权限就在前面加 sudo）"
  echo "  4) 菜单 11 一键配置后台常驻（删样例 ssh 隧道 + 开机自启 + 识别地址）"
  echo "  5) 手机关 Wi-Fi 用移动数据打开：https://当前地址/?token=你的GUARDIAN_FAMILY_TOKEN（当前地址见 ~/guardian.env 或 python3 tools/public_health.py）"
  echo "     然后走一次 ①我已收到 → ②联系老人 或 ③前往 → ④关闭"
  echo "  6) 树莓派核对：python3 tools/event_timeline.py --limit 3；python3 tools/public_health.py 应输出 [OK] ... HTTP 401"
  echo "  后台常驻（推荐）：菜单 11 或 sudo bash deploy/setup_cpolar_daemon.sh；另装 5 分钟地址自动同步与 15 分钟健康检查 timer（见手册 4.8 第 10–11 步）。"
  echo "  地址变了不用手工改：deploy/cpolar_url_sync.py + guardian-cpolar-sync.timer 每 5 分钟读本机 9200 API 更新 ~/guardian.env（凭据在独立 ~/cpolar.env 600）。"
  echo "  备选（未做未实测）：樱花 frp / natapp / 花生壳 / frp+国内轻量云（详见 docs/从零到一实现步骤.md 4.8）。"
  echo "安全底线：GUARDIAN_FAMILY_TOKEN 已于 2026-12-21 21:41 轮换（如再暴露需重新生成）；不要把 8080 明文做路由器端口映射；"
  echo "  令牌只放 ~/guardian.env，不发群/不截图/不进文档。"
  echo "状态（2026-12-23）：cpolar 免费档后台常驻（cpolar.service active + 开机自启）+ 地址自动同步真机通过（00:42）；"
  echo "  当前地址以 ~/guardian.env 的 GUARDIAN_PUBLIC_URL 为准（免费档重启会变，已自动同步）；手机 5G 与 401 截图已留（12-22 23:45–46）；"
  echo "  历史：2026-12-21 临时隧道 + 手机 5G 通过（EV-20261221-204834-CFB27B）；固定地址需付费/保留子域，未做。"
}

setup_cpolar() {
  line
  echo "配置 cpolar 后台常驻：会改写 /usr/local/etc/cpolar/cpolar.yml（先自动备份），"
  echo "删除默认样例 ssh(22) 隧道，启用 cpolar.service 开机自启，并尝试把公网地址写入 ~/guardian.env。"
  echo "不打印配置内容与 authtoken。"
  $SUDO bash "$ROOT/deploy/setup_cpolar_daemon.sh" || echo "配置未完成，请按上面提示处理。"
  pause
}

check_rules() {
  line
  echo "当前 OUTPUT 规则里的 REJECT："
  if $SUDO iptables -nL OUTPUT | grep -n "REJECT"; then
    echo "发现残留的 443 REJECT 规则：它会让微信推送发不出、cpolar 隧道连不上（外网页面打不开）。"
    read -r -p "输入 y 回车立即清除这些 443 REJECT 规则（其他不删）: " ans
    if [ "${ans:-}" = "y" ] || [ "${ans:-}" = "Y" ]; then
      cleanup443
      echo "清除后剩余 REJECT："
      $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "  无（已清干净）"
      echo "如果刚才外网页面/微信推送因此中断：cpolar 已后台常驻，清除后通常自动恢复；"
      echo "若外网入口仍异常：sudo systemctl restart cpolar.service，等 10 秒后 sudo systemctl start guardian-cpolar-sync.service 同步新地址；"
      echo "待补发通知会在下一轮重试自动补发（≤60 秒）。"
    else
      echo "未清除。可稍后手动执行：sudo iptables -D OUTPUT -p tcp --dport 443 -j REJECT"
    fi
  else
    echo "  无（干净）"
  fi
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

restore_normal() {
  line
  echo "演示完恢复原样：停手动进程 → 清 443 阻断 → 启动 systemd → 校验 → 看最近事件"
  echo "手动窗口请先各自 Ctrl+C（没关也没关系，下面会按需清理）。"
  pause
  if [ "$(systemctl is-active guardian.service 2>/dev/null || true)" != "active" ]; then
    pkill -f "src/guardian_main.py" 2>/dev/null || true
  fi
  if [ "$(systemctl is-active family-center.service 2>/dev/null || true)" != "active" ]; then
    pkill -f "src/family_center.py" 2>/dev/null || true
  fi
  sleep 1
  cleanup443
  echo "OUTPUT 剩余 REJECT："
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "  无（干净）"
  echo ""
  $SUDO systemctl start guardian.service family-center.service || true
  sleep 2
  echo "服务状态（应为两行 active）："
  systemctl is-active guardian.service family-center.service 2>/dev/null || true
  echo ""
  bash deploy/verify_autostart.sh || true
  echo ""
  echo "最近 3 条事件（状态应为 closed；未关闭的去页面按 ①→②/③→④ 关闭）："
  python3 tools/event_timeline.py --limit 3 2>/dev/null || echo "  （还没有事件或读取失败）"
  echo ""
  echo "期望：两行 active、verify 末行 PASS、无残留 REJECT、事件 closed；手机刷新页面「设备在线」。"
  echo "cpolar 已是后台常驻服务（无需窗口）；清 443 后若外网入口异常，执行 sudo systemctl start guardian-cpolar-sync.service，并用 python3 tools/public_health.py 确认 [OK] 401。"
  pause
}

show_status() {
  line
  echo "树莓派 IP：$(hostname -I | awk '{print $1}')"
  $SUDO iptables -nL OUTPUT | grep -n "REJECT" || echo "iptables OUTPUT：无 REJECT 规则"
  echo "systemd 服务（未安装会提示 not-found）："
  systemctl is-active guardian.service family-center.service 2>/dev/null || true
  echo "最近 5 条事件（创建/平台受理/家属确认/响应/关闭各阶段）："
  python3 - <<'PY'
import os, sqlite3
if not os.path.exists("data/guardian_events.db"):
    print("  （还没有 data/guardian_events.db：尚未产生事件）")
else:
    con = sqlite3.connect("data/guardian_events.db")
    for row in con.execute("select event_id,event_type,event_status,notification_status,created_at,notified_at,acknowledged_by,acknowledged_at,contacted_at,enroute_at,closed_by,closed_at from events order by created_ts desc limit 5"):
        print(" ", row)
PY
  if command -v cpolar >/dev/null 2>&1; then
    echo "cpolar：已安装（$(cpolar version 2>/dev/null | head -1)）；cpolar 服务：$(systemctl is-active cpolar 2>/dev/null || true)"
  else
    echo "cpolar：未安装（菜单 9 查看国内穿透步骤）"
  fi
  if [ -n "${GUARDIAN_PUBLIC_URL:-}" ]; then
    echo "外网入口（GUARDIAN_PUBLIC_URL）：${GUARDIAN_PUBLIC_URL}"
  else
    echo "外网入口：未配置（可选：~/guardian.env 加 GUARDIAN_PUBLIC_URL=https://你的隧道地址）"
  fi
}

while true; do
  line
  echo "守护星常用操作菜单"
  echo "  1) 启动整机 guardian_main（前台，Ctrl+C 停止）"
  echo "  2) 启动家属端 family_center（前台，Ctrl+C 停止）"
  echo "  3) 场景③ 定时平安确认：自动设 1 分钟后的时间启动整机（可手输 HH:MM）"
  echo "  4) 场景② 断网测试（含重启/恢复联网补发）：阻断 443 → 按红键 → 重启整机 → 恢复网络等补发（退出自动解除阻断）"
  echo "  5) 检查并清除残留的 iptables 443 REJECT 规则（残留会导致微信推送发不出、外网页面打不开）"
  echo "  6) 安装并启用 systemd 开机自启 + 运行 verify_autostart.sh"
  echo "  7) 采集日：依次运行 empty/sit/moving/lie/exit/occlusion + sweep"
  echo "  8) 查看当前状态（IP / iptables / systemd / 最近 5 条事件各阶段时间）"
  echo "  9) 外网访问（国内穿透 cpolar/樱花 frp 等）步骤指引"
  echo " 10) 演示完恢复原样（停手动进程 → 清 443 → 启动 systemd → 校验 → 看最近事件）"
  echo " 11) cpolar 后台常驻 + 地址自动同步：删样例 ssh 隧道 + 开机自启 + 每 5 分钟自动刷新 ~/guardian.env"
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
    9) tunnel_helper ;;
    10) restore_normal ;;
    11) setup_cpolar ;;
    0|q|Q) exit 0 ;;
    *) echo "无效编号：${choice:-}" ;;
  esac
done
