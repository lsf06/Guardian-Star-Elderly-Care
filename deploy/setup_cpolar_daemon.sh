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

# 1) 备份并改写：删 ssh 样例隧道，保留/补上指向 8080 的 http 隧道
BAK="$CONF.bak.$(date +%Y%m%d-%H%M%S)"
cp -a "$CONF" "$BAK"
TMP="$(mktemp /tmp/cpolar.YAML.XXXXXX)"
rm -f "$TMP"
EXTRA_ARGS=()
if [ -n "${CPOLAR_SUBDOMAIN:-}" ]; then
  EXTRA_ARGS=(--subdomain "$CPOLAR_SUBDOMAIN")
fi
python3 "$ROOT/deploy/cpolar_config.py" --in "$CONF" --out "$TMP" --port 8080 "${EXTRA_ARGS[@]}"
install -m 644 -o root -g root "$TMP" "$CONF"
rm -f "$TMP"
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
URL="$(journalctl -u cpolar.service --no-pager -n 300 2>/dev/null | grep -oE 'https://[A-Za-z0-9.-]+\.cpolar\.(top|cn)' | tail -1 || true)"
if [ -z "$URL" ]; then
  URL="$(curl -fsS --max-time 3 http://127.0.0.1:9200/api/v1/tunnels 2>/dev/null | grep -oE 'https://[A-Za-z0-9.-]+\.cpolar\.(top|cn)' | head -1 || true)"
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
