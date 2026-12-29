# macOS 接入（实验版）

与 Linux 路线共享同一个固定 MIT 上游通信运行时。macOS 适配器由项目维护者提供，并经审查加强。它**不是**正在运行私人生产服务的配置备份。无需使用作者的 Mac mini。

## 0. 选择真正会常驻的宿主

推荐独立、长期在线的 Linux VPS；也可以用你自己的常驻 Mac。LaunchAgent 在 GUI 用户登录后运行，不能承诺未登录、休眠或机器断电时仍在线。开启自动登录等系统行为不属于项目授权；需要全天候服务优先 Linux。

## 1. 准备运行时

在自己的 Mac 上从仓库根目录运行：
```sh
python3 prepare_runtime.py --fetch
python3 prepare_runtime.py --test
```
请使用官方来源下载与你系统匹配的 [tunnel-client](https://github.com/openai/tunnel-client/releases/latest)，按官方发行页核验 SHA-256。按 [RUNTIME.md](RUNTIME.md) 核实账号权限和私人 Tunnel 配置。只有本人能授权账号，勿将 key 发给 Agent。

## 2. 准备独立目录和 LaunchAgent

在终端安全录入本人运行密钥（不放进 shell 参数或聊天）：
```sh
cd bridge-runtime
uv run --locked --all-extras python scripts/save_runtime_key.py --path "$HOME/.config/wechat-dot-bridge/tunnel-runtime-key"
cd ..
```

确保下面占位符均由本人从真实官方界面取得（不要照抄），然后生成配置：
```sh
python3 install_macos.py \
  --source-dir "$PWD/bridge-runtime" \
  --tunnel-bin "/absolute/path/to/official/tunnel-client" \
  --tunnel-id "<YOUR_VERIFIED_TUNNEL_ID>" \
  --key-file "$HOME/.config/wechat-dot-bridge/tunnel-runtime-key"
```

可选 `--run-at-login`，仅在自己选择时使 LaunchAgent 设置 RunAtLoad；安装器仍不会启动服务。可选 `--proxy`、`--callback-proxy` 仅接受本机 127.0.0.1 的 HTTP 代理；`--callback-dns` 仅允许 system 或已审阅的 google。不得默认放开网络限制或关闭 TLS/SSRF 防护。

### 系统代理环境排查要点（macOS）

1. **Webhook 回调偶发 `callback_tls_failed`**：当本机仅启用系统代理（未开 TUN）且系统 DNS 对回调域名返回被污染的 AAAA/A 记录时，固定 IP 校验会直接触发不可重试的 `callback_tls_failed`。若使用了 `--callback-proxy`，应显式同时启用 `--callback-dns google`（经本机回环代理走 Google DoH 解析）。
2. **ChatGPT / Codex 桌面端远程控制 WebSocket 超时**：若代理仅开系统代理、未开 TUN，`codex app-server` 的远程控制 WebSocket 可能直连超时。请在终端执行 `codex features enable respect_system_proxy`（或在代理客户端开启 TUN）后重启 `ChatGPT.app`。
3. **本机通知接口返回 `rate_limited`**：超过 24 小时无新入站消息时，微信上游可能拒绝主动推送；按上游说明在绑定私聊中单独发送英文句点 `.` 即可静默刷新发送上下文，无需重新扫码。

本安装器拒绝覆盖任何旧 wrapper、配置、LaunchAgent，且校验固定上游辅助脚本。已有安装需单独审计、备份和迁移，不强行覆盖。如果需要非默认目录，请显式设置服务脚本的 BRIDGE_SOURCE_DIR、BRIDGE_CONFIG_DIR、BRIDGE_STATE_DIR、BRIDGE_KEY_FILE、BRIDGE_WRAPPER、BRIDGE_PLIST 对应环境变量。

## 3. 绑定、私人插件与端到端

请依 [上游固定扫码指南](https://github.com/cd233ljx/wechat-dot-bridge/blob/3a7595d17dae95afadbda5cbc22573fff96727a9/docs/INSTALL.md) 在进程未运行时扫码登录，**保持接收暂停**。不使用作者绑定、也不并行消费旧账号。启动自己的 LaunchAgent：
```sh
bash macos_service.sh start
bash macos_service.sh status
```
按 [DOT_AUTO_SETUP.md](DOT_AUTO_SETUP.md) 及上游 [Dot 配置](https://github.com/cd233ljx/wechat-dot-bridge/blob/3a7595d17dae95afadbda5cbc22573fff96727a9/docs/DOT_SETUP.md)设置本人私人 MCP 插件与唯一订阅、核验回调。确认无第二消费者后，停止自己的新服务、执行上游明确的 resume、重新启动，再进行手机可见回复验收。Status 返回真实健康检查状态；显式 restart 会停机，请在有授权且非生产使用时执行。

## 4. 证据

10 个本地合成测试（plist、文件权限、拒绝覆盖、代理校验、服务启停及健康检查退出码）通过；这些是在 Linux 用真实固定上游辅助函数和模拟 launchctl 验证，不是 macOS 真人服务测试。Mac 原始私有试验的生产部署由维护者交接说明已跑通，采用这组改进版的实际 Mac、独立用户账号与手机闭环仍须验证。 
