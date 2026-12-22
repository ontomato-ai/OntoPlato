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
