#!/usr/bin/env bash
# 安装/启用 cpolar 地址自动同步定时器（每 5 分钟检查一次，地址变了自动写 ~/guardian.env 并重启 guardian）
# 用法（树莓派仓库目录）：sudo bash deploy/install_cpolar_url_sync.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$(id -u)" -ne 0 ]; then
  echo "请用 sudo 运行：sudo bash deploy/install_cpolar_url_sync.sh"
  exit 1
fi

TARGET_USER="${SUDO_USER:-lsf}"
TARGET_HOME="$(getent passwd "$TARGET_USER" | cut -d: -f6 || true)"
TARGET_HOME="${TARGET_HOME:-/home/$TARGET_USER}"
CRED="$TARGET_HOME/cpolar.env"

if [ ! -f "$ROOT/deploy/cpolar_url_sync.py" ]; then
  echo "缺少 $ROOT/deploy/cpolar_url_sync.py，请先把新脚本上传到仓库 deploy/ 目录"
  exit 1
fi

mkdir -p /etc/systemd/system
sed -e "s|/home/lsf/Guardian-Star-Elderly-Care|$ROOT|g" \
    "$ROOT/deploy/guardian-cpolar-sync.service" > /etc/systemd/system/guardian-cpolar-sync.service
cp -f "$ROOT/deploy/guardian-cpolar-sync.timer" /etc/systemd/system/guardian-cpolar-sync.timer
chmod 644 /etc/systemd/system/guardian-cpolar-sync.service /etc/systemd/system/guardian-cpolar-sync.timer

if [ ! -f "$CRED" ]; then
  cat > "$CRED" <<'EOF'
# cpolar 账号（只给 cpolar_url_sync.py 本机读取；不要外发/截图/入 Git）
CPOLAR_EMAIL=
CPOLAR_PASSWORD=
CPOLAR_TUNNEL_NAME=website
EOF
  chown "$TARGET_USER:$TARGET_USER" "$CRED" 2>/dev/null || true
  chmod 600 "$CRED"
  echo "已创建 $CRED（600）；请编辑填入 CPOLAR_EMAIL / CPOLAR_PASSWORD："
  echo "  nano $CRED"
else
  chmod 600 "$CRED" || true
  echo "已存在 $CRED（保留原内容，权限设为 600）。"
fi

systemctl daemon-reload
systemctl enable --now guardian-cpolar-sync.timer >/dev/null 2>&1 || \
  systemctl restart guardian-cpolar-sync.timer
echo "已安装并启用 guardian-cpolar-sync.timer。"
echo "查看：systemctl list-timers guardian-cpolar-sync.timer --no-pager"
echo "手动试跑（不改文件）：sudo python3 $ROOT/deploy/cpolar_url_sync.py --dry-run"
echo "注意：cpolar 账号登录密码只存在 $CRED（600）；未填写时脚本会静默跳过。"
