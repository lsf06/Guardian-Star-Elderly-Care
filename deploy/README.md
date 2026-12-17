# 进程守护（systemd）部署说明

> 状态：配置文件已提供，**尚未在树莓派真机执行过**。硬件已到货，红键 SOS 等真机场景已跑；本目录的 systemd 开机自启仍属于待配置、待真机验证的部署步骤。

两个 unit：

| 文件 | 启动对象 | 作用 |
|---|---|---|
| `guardian.service` | `src/guardian_main.py` | 设备端：红键 SOS、主动确认、心跳、通知重试 |
| `family-center.service` | `src/family_center.py` | 家属端网页与 API（默认监听 8080） |

## 部署步骤（真机）

1. 两份 unit 已按本机用户名 `lsf`、仓库路径 `/home/lsf/Guardian-Star-Elderly-Care` 写好；换用户名或路径时同步修改 unit 里的 `User=` 与所有 `/home/lsf/...`。
2. 把密钥与推送配置写入仓库**外**的环境文件，并收紧权限：

```bash
cat > /home/lsf/guardian.env <<'EOF'
GUARDIAN_FAMILY_TOKEN=改成你的主联系人token
GUARDIAN_BACKUP_TOKEN=改成备用联系人token（可留空）
# 主联系人推送通道（按需选一组）
# WECOM_WEBHOOK=...
# PUSHPLUS_TOKEN=...
# 备用联系人独立推送通道（可选；不配则升级通知回退主通道并在文案里标注）
# GUARDIAN_BACKUP_WECOM_WEBHOOK=...
EOF
chmod 600 /home/lsf/guardian.env
```

3. 安装并启动：

```bash
sudo cp deploy/guardian.service deploy/family-center.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now guardian.service family-center.service
systemctl status guardian.service family-center.service
journalctl -u guardian.service -f
journalctl -u family-center.service -f
```

4. 修改代码或 unit 后：

```bash
sudo systemctl restart guardian.service family-center.service
```

5. 验证开机自启：

```bash
bash deploy/verify_autostart.sh
# 重启后再跑一次，确认服务仍是本次开机后启动
# 可选：kill guardian 主进程验证 Restart=always（约中断 5 秒，看护/演示时不要跑）
bash deploy/verify_autostart.sh --restart-test
```

预期最后一行 `开机自启验证: PASS`。

## 边界（必须如实说明）

- `Restart=always` / `RestartSec=5` 只解决**进程退出**后的自动拉起；进程卡死、树莓派断电、SD 卡损坏、网络中断都不会被它修复。硬件看门狗（`watchdog` 设备 / 外部看门狗）**未实现、未配置**。
- `verify_autostart.sh` 只验证 systemd 配置与进程状态（enabled/active/本次开机后启动、环境文件权限、端口监听），不验证硬件链路；脚本尚未在真机上运行过。
- 设备端事件、`boot_count` 与心跳写入 SQLite，重启后仍可查；但 systemd 拉起次数本身不进入事件账本。
- 家属端对外监听（`--host 0.0.0.0`）必须设置 token，否则程序拒绝启动。
- 推送 token / webhook 只放 `guardian.env`，不要写进仓库、unit 文件或日志。
