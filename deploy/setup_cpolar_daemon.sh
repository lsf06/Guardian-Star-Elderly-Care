#!/usr/bin/env bash
# 把 cpolar 配成后台常驻（systemd 开机自启），并删除默认样例 ssh 22 隧道。
# 用法（树莓派仓库目录）：sudo bash deploy/setup_cpolar_daemon.sh
# 可选环境变量：
#   CPOLAR_SUBDOMAIN=你的保留子域  → 写入 cpolar.yml 的 subdomain（免费档通常不可用，需付费/保留子域）
# 安全：不打印 cpolar.yml 内容与 authtoken；改动前自动备份为 cpolar.yml.bak.时间戳。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SUDO_USER_HOME=""
if [ "$(id -u)" -ne 0 ]; then
  echo "请用 sudo 运行：sudo bash deploy/setup_cpolar_daemon.sh"
  exit 1
fi

CONF=""
for p in /usr/local/etc/cpolar/cpolar.yml /etc/cpolar/cpolar.yml; do
  [ -f "$p" ] && CONF="$p" && break
done

line() { printf '\n----------------------------------------\n'; }

line
if ! command -v cpolar >/dev/null 2>&1; then
  echo "未找到 cpolar。请先按手册 4.8 安装 cpolar 并完成 sudo cpolar authtoken <你的authtoken>。"
  exit 1
fi
if [ -z "$CONF" ]; then
  echo "未找到 cpolar.yml（/usr/local/etc/cpolar/cpolar.yml 或 /etc/cpolar/cpolar.yml）。"
  echo "请先执行：sudo cpolar authtoken <你的authtoken>"
  exit 1
fi
if ! python3 "$ROOT/deploy/cpolar_config.py" --check "$CONF" >/dev/null; then
  echo "$CONF 里没有 authtoken。请先执行：sudo cpolar authtoken <你的authtoken>"
  exit 1
fi
echo "cpolar 配置：$CONF"

# cpolar 服务实际运行用户（本机为 nobody）：配置必须让它可读写，否则 Web API 登录会报
# open /usr/local/etc/cpolar/cpolar.yml: permission denied；备份只给 root 600（含 authtoken）。
CPOLAR_USER="$(systemctl show -p User --value cpolar.service 2>/dev/null || true)"
[ -n "$CPOLAR_USER" ] || CPOLAR_USER="nobody"
if ! id "$CPOLAR_USER" >/dev/null 2>&1; then CPOLAR_USER="nobody"; fi
CPOLAR_GROUP="$(id -gn "$CPOLAR_USER" 2>/dev/null || echo nogroup)"

# 1) 备份并改写：删 ssh 样例隧道，保留/补上指向 8080 的 http 隧道
BAK="$CONF.bak.$(date +%Y%m%d-%H%M%S)"
cp -a "$CONF" "$BAK"
chown root:root "$BAK" 2>/dev/null || true
chmod 600 "$BAK" 2>/dev/null || true
TMP="$(mktemp /tmp/cpolar.YAML.XXXXXX)"
rm -f "$TMP"
EXTRA_ARGS=()
if [ -n "${CPOLAR_SUBDOMAIN:-}" ]; then
  EXTRA_ARGS=(--subdomain "$CPOLAR_SUBDOMAIN")
fi
python3 "$ROOT/deploy/cpolar_config.py" --in "$CONF" --out "$TMP" --port 8080 "${EXTRA_ARGS[@]}"
install -m 600 -o "$CPOLAR_USER" -g "$CPOLAR_GROUP" "$TMP" "$CONF"
rm -f "$TMP"
# 收紧历史备份（旧版可能 666 世界可写且含 authtoken）
for f in "$CONF".bak.*; do
  [ -e "$f" ] || continue
  chown root:root "$f" 2>/dev/null || true
  chmod 600 "$f" 2>/dev/null || true
done
echo "配置属主：$CPOLAR_USER:$CPOLAR_GROUP（600）；历史备份已收紧为 root:root 600。"
echo "已改写隧道配置（原文件备份：$BAK）。"

# 2) systemd drop-in：异常退出自动重启 + 等网络就绪
mkdir -p /etc/systemd/system/cpolar.service.d
cat > /etc/systemd/system/cpolar.service.d/override.conf <<'EOF'
[Unit]
After=network-online.target
Wants=network-online.target

[Service]
Restart=always
RestartSec=10
EOF
systemctl daemon-reload
systemctl enable cpolar.service >/dev/null 2>&1 || true
systemctl restart cpolar.service
sleep 6
if ! systemctl is-active --quiet cpolar.service; then
  echo "cpolar.service 未启动成功。查看日志（不含令牌）：sudo journalctl -u cpolar.service -n 30 --no-pager"
  exit 1
fi
echo "cpolar.service：active（已设开机自启 + 异常自动重启）。"

# 3) 尝试识别公网地址（只查 HTTPS 地址，不读取令牌）
extract_urls() { grep -oE 'https://[A-Za-z0-9.-]+\.cpolar\.(top|cn)' || true; }
detect_url() {
  local cand=""
  cand="$(journalctl -u cpolar.service --no-pager -n 500 2>/dev/null | extract_urls | tail -1 || true)"
  if [ -z "$cand" ]; then
    local f
    for f in /var/log/cpolar*.log /usr/local/etc/cpolar/*.log /tmp/cpolar*.log; do
      [ -f "$f" ] || continue
      cand="$(tail -n 300 "$f" 2>/dev/null | extract_urls | tail -1 || true)"
      [ -n "$cand" ] && break
    done
  fi
  if [ -z "$cand" ]; then
    local ep
    for ep in \
      http://127.0.0.1:9200/api/v1/tunnels \
      http://127.0.0.1:9200/api/v1/status \
      http://127.0.0.1:9200/status \
      http://127.0.0.1:4040/api/tunnels; do
      cand="$(curl -fsS --max-time 3 "$ep" 2>/dev/null | extract_urls | head -1 || true)"
      [ -n "$cand" ] && break
    done
  fi
  if [ -z "$cand" ]; then
    # 最后尝试 cpolar 自带状态命令（限时 5 秒，只取 URL，不打印配置）
    cand="$(timeout 5 cpolar status 2>/dev/null | extract_urls | tail -1 || true)"
  fi
  printf '%s' "$cand"
}
url_is_live() {
  [ -n "${1:-}" ] || return 1
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 6 "${1%/}/" 2>/dev/null || echo 000)"
  [ "$code" = "401" ] || [ "$code" = "200" ] || [ "$code" = "403" ]
}
URL=""
for i in 1 2 3 4 5 6; do
  URL="$(detect_url)"
  if [ -n "$URL" ] && url_is_live "$URL"; then
    echo "已自动识别公网地址（外网可达）：$URL"
    break
  fi
  [ "$i" -lt 6 ] && sleep 5
done
if [ -n "$URL" ] && ! url_is_live "$URL"; then
  echo "已提取到候选地址 $URL，但外网暂不可达（隧道可能还在上线）；先写入配置，稍后用健康检查复验。"
fi

# 4) 把外网入口写入运行用户的 ~/guardian.env（供菜单 2/8 显示）
TARGET_USER="${SUDO_USER:-$(stat -c %U "$ROOT" 2>/dev/null || echo lsf)}"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6 || true)"
ENVFILE="${TARGET_HOME:-/home/$TARGET_USER}/guardian.env"
if [ -n "$URL" ] && [ -f "$ENVFILE" ]; then
  TMPE="$(mktemp /tmp/guardian.env.XXXXXX)"
  grep -v '^GUARDIAN_PUBLIC_URL=' "$ENVFILE" > "$TMPE" || true
  printf 'GUARDIAN_PUBLIC_URL=%s\n' "${URL%/}" >> "$TMPE"
  chown "$TARGET_USER:$TARGET_USER" "$TMPE" 2>/dev/null || true
  chmod 600 "$TMPE" 2>/dev/null || true
  mv "$TMPE" "$ENVFILE"
  echo "已把外网入口写入 $ENVFILE 的 GUARDIAN_PUBLIC_URL（菜单 2/8 会显示）。"
fi

# 5) 安装/启用外网健康检查 timer（每 15 分钟探活根路径 401；只写 journal，不发送/读取 token）
HEALTH_SVC="$ROOT/deploy/guardian-public-health.service"
HEALTH_TMR="$ROOT/deploy/guardian-public-health.timer"
if [ -f "$HEALTH_SVC" ] && [ -f "$HEALTH_TMR" ]; then
  mkdir -p /etc/systemd/system
  sed -e "s|/home/lsf/Guardian-Star-Elderly-Care|$ROOT|g" \
      -e "s|/home/lsf/guardian.env|${ENVFILE}|g" \
      -e "s|^User=lsf$|User=${TARGET_USER}|" \
      "$HEALTH_SVC" > /etc/systemd/system/guardian-public-health.service
  cp -f "$HEALTH_TMR" /etc/systemd/system/guardian-public-health.timer
  chmod 644 /etc/systemd/system/guardian-public-health.service /etc/systemd/system/guardian-public-health.timer
  systemctl daemon-reload
  if systemctl enable --now guardian-public-health.timer >/dev/null 2>&1; then
    echo "外网健康检查 timer 已启用：systemctl list-timers guardian-public-health.timer"
    echo "  失败查看：sudo journalctl -u guardian-public-health.service -n 20 --no-pager"
  else
    echo "提示：外网健康检查 timer 未能自动启用，可手动执行："
    echo "  sudo systemctl enable --now guardian-public-health.timer"
  fi
fi

line
if [ -n "$URL" ]; then
  CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "${URL%/}/" || echo 000)"
  echo "外网地址：$URL"
  echo "无 token 访问返回：$CODE（401 表示隧道已通、token 校验正常）"
  echo "手机（任意网络）打开：${URL%/}/?token=<你的 GUARDIAN_FAMILY_TOKEN>"
  [ "$CODE" = "401" ] || echo "提示：若返回 000/502，稍等 10~20 秒等隧道上线后重跑本脚本或查看 cpolar 状态页。"
else
  echo "未自动识别公网地址：请登录 https://dashboard.cpolar.com 「状态」页复制 https 地址，"
  echo "然后编辑 $ENVFILE 增加一行：GUARDIAN_PUBLIC_URL=https://你的地址"
fi
echo "说明："
echo "  - 已删除默认样例 ssh(22) 隧道；cpolar 后台常驻后关窗口/重启树莓派隧道仍在。"
echo "  - 免费档每次重启 cpolar 后公网地址仍可能变化；变化后重跑本脚本刷新 GUARDIAN_PUBLIC_URL，"
echo "    或在 cpolar 后台保留固定子域后带 CPOLAR_SUBDOMAIN 重跑（付费/保留子域才保证固定）。"
echo "  - 不要外发/截图 cpolar.yml 或 ~/guardian.env；如地址变了旧的链接作废。"
