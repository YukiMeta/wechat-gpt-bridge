# 微信断线排查：不重装、不盲重发

本工具使用一次来自本人目标 Dot 的真实 `get_weixin_status` 结果；它仅判断状态，不联网、不登录、不读原生历史、不创建第二消费者、不发送微信或更改订阅。

将它的 JSON 结果在本人私有宿主内输入：

```sh
python3 recovery_doctor.py < YOUR_PRIVATE_STATUS_JSON
```

输出只保留计数、布尔量与固定的下一步操作，剥离私人 ID、正文、路径、详细错误。不要把原始状态文件上传到仓库。直接调用真实 MCP 状态工具和 CLI 诊断仍是排查的前提。若 `bridge_ready:false`，依下列顺序处理；`bridge_ready:true` 也不能证明手机已收到或主动推送可用。

| 输出 | 处理 |
| --- | --- |
| verify_binding_with_owner | 核对本人实际绑定，不用别人的二维码 |
| check_existing_host_channel_do_not_start_second | 核对原宿主进程与连接；不要另起实例 |
| inspect_existing_subscription_do_not_duplicate / renew_same_subscription_if_supported | 查阅原订阅及实际支持的续期接口，不重复注册 |
| verify_subscription_expiry_not_assume_permanent | 缺少明确的 refreshBefore 字段时不能称永久订阅 |
| list_pending_read_exact_owner_id_check_generation | 用 list_pending_weixin_messages 找未完成工作，再核对当前 generation 和所有者，继续原任务，不重做 |
| inspect_send_status_never_blind_resend | 受理、未知及部分送达必须分开；查询既有发送状态，不盲重发 |
| owner_send_dot_to_refresh_context_verify_new_reply | 本人发送单个英文句点刷新上下文；新消息仍要按真实状态验收 |
| owner_verify_binding_before_relogin | 只有明确认证失败才考虑本人重新登录 |
| inspect_existing_operation_before_authorized_retry | 查原操作，遵循显式失败及已有已受理部分的重试约束 |
| review_local_diagnostics_without_publishing_logs | 查看本机私有诊断，不发布日志 |

历史失败计数和当前积压分开；已完成消息的历史事件失败不能作为盲重启依据。若本人收到唯一合成文本回复且不重复，才记录手机验收。实际的主动提醒还要求独立的授权通知接口，以及本人手机确认。

## 20 小时续期观察

只有从已授权来源核实了最近一次**本人入站时间**时，才传入 Unix 秒数：

```sh
python3 recovery_doctor.py --last-owner-message-at VERIFIED_UNIX_SECONDS < YOUR_PRIVATE_STATUS_JSON
```

20 小时起标记 `renewal_due`，24 小时起标记 `possibly_expired`，无数据或时间异常返回 unknown。它不假定成功续期，也不把已完成旧 message_id 当通知接口。真正预警需调用另行授权的通知机制并确认；该脚本绝不发送任何内容。参考固定上游 [通知文档](https://github.com/cd233ljx/wechat-dot-bridge/blob/3a7595d17dae95afadbda5cbc22573fff96727a9/docs/NOTIFICATIONS.md)。

14 项合成回归测试及 1 项真实固定版 Store/MCP 合成重启与重复消息、未知送达保护测试覆盖状态缺失、重复订阅、续约、历史失败、未知发送、隐私脱敏及空闲阈值。无真实账号操作；不代表新用户扫码、重启与手机收件已验收。
