# 经验积累

## 2026-12-14 · 平台项目按需开通、同步读取按域归属

- 现象：平台用户打开工作台带 `projectId=2` 时 502「项目不存在或不可用」；数据同步页显示 0 条。
- 根因：治理项目只在人工建时存在；同步页读接口靠静态「域→项目」映射，换域即失效。
- 修复：`/api/v1/platform/session` 首次访问幂等创建项目（id=平台 projectId，`config.platform_domain_id` 记录归属）；
  桥接改调 `/api/v1/platform/projects?subject=域:用户`，只读该域所属项目；部署脚本 `ensure_sync_worker/bridge` 参数化。
- 防再犯：新环境先跑 `post_deploy.sh` 的 worker/bridge/自检三步；映射错误只会返回空列表，不会报错。

## 2026-12-22 · 格物原生会话与同步面板的生命周期边界

- 现象：原生建模对话显示“过程 N 步”却只有叙述、没有工具卡且多出空块；数据同步刷新或重新挂载时显示“已有数据同步面板打开，请先关闭后再切换。”
- 根因：原生 `conversationTurns` 只读 `AgentSession.history.messages`，忽略 `runs[].process` 里的工具/思考且保留空 assistant 输出；同步平台桥是模块单例，keyed 刷新时新旧实例的生命周期可重叠，旧清理还可能误清新桥。
- 修复：按 `process.order` 将 tool/thinking 与 assistant 文本一起投影到 ChatView 并跳过空 assistant；同步桥按实例身份保存为栈，最新挂载者生效，清理只移除自己的桥。
- 防再犯：原生格物聊天必须同时消费 `messages` 与 `runs[].process`；跨重挂载的模块级上下文不能只存一个可变单例，也不能把正常刷新重叠抛成业务错误。

## 2026-12-22 · 原生格物对话的思考显示与首次发送状态

- 现象：模型未开启 reasoning 时仍出现“已完成思考/正在思考”；首条消息发送初期出现“加载历史中…”与“执行中/本轮生成中…”并存、标题仍是“新会话”、已输入内容还留在禁用输入框。
- 根因：`runs[].process` 的 `thinking` 被原生投影无条件映射为 ChatView 的 reasoning；首次发送没有本地乐观用户轮，`session.set` 触发 `loading=true`，且标题/模型芯片只读服务端快照；原生无用量投影却保留了底部运行占位。
- 修复：原生投影不再暴露 `thinking`；新会话首个发送立即清空草稿、显示乐观用户消息/标题，该 id 的初始历史读取不置 loading；服务端回显后同 tick 替换；失败清乐观并恢复草稿；新会话 shell 未就绪时 composer 暂用入口 agent；原生隐藏无数据底部统计和重复上下文提示。
- 防再犯：原生聊天不要把 provider 的隐藏推理直接当产品状态；发送中状态要由本地 pending 与权威回显一致驱动，不能用服务端加载态覆盖乐观消息。
