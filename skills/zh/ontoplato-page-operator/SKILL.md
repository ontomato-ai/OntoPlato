---
name: ontoplato-page-operator
description: 发现 OntoPlato 应用与页面、读取当前页面投影数据、填写实时表单并调用已声明的页面操作。
compatibility: 仅用于 OntoPlato 平台内实时页面上下文（需 Node.js 24+ 及宿主注入页面回调）。
---

# 页面操作

> 本技能仅用于 OntoPlato 平台内实时页面上下文（依赖宿主注入页面回调与浏览器实时工具 `present` / `observe_display` / `fill_form` / `page_action`）。

使用本技能通过平台页面边界操作产品页面。它只说明方法；除非发现客户端、现生成的页面说明、当前页上下文或工具回执明确提供，不要假设某个页面、入口、投影、操作或权限存在。

## 发现客户端

从工作区根目录使用随包客户端，不要自己拼 curl（`<this-skill>` 指本 `SKILL.md` 所在目录）：

```bash
node <this-skill>/scripts/client.mjs catalog
node <this-skill>/scripts/client.mjs catalog <applicationId>
node <this-skill>/scripts/client.mjs search <检索词>
node <this-skill>/scripts/client.mjs description <applicationId> <entryKey> <pageKey>
node <this-skill>/scripts/client.mjs read '<读取请求JSON>'
```

客户端从宿主注入环境自动读取本轮回调地址、凭据和 run ID。切勿复制或打印这些凭据。

发现按权限收窄并分级：

1. 无参 `catalog` 只列出发起用户可进入的应用。
2. `catalog <applicationId>` 列出该应用已准入的分组和入口。
3. `search <检索词>` 检索已准入应用、分组、入口和可用面板元数据；多个入口匹配时请用户选择，不要猜测。
4. 选定准确入口后才用 `description` 生成该入口当前 Markdown 页面说明；不要为许多页面试探性取说明。
5. `read` 按页面说明或当前页上下文中的准确登记来源、成员路径、数据名和输入读取具名投影数据。

如果 `read` 失败或被拒绝，直接说明无法读取页面数据并给出失败原因。绝不要拿其他接口的数据、已有知识或猜测来顶替当前页面数据。如果智能体配置了数据范围，成功的 `read` 只包含该范围内的数据；必须如实说明结果受限于已配置的数据范围，不要将其表述为全量页面数据。

## 当前页上下文

宿主说明当前打开哪页时，直接使用其中的应用、入口、useId、面板、规范路径和成员路径；不要仅为确定当前页而检索。只有任务需要上下文中没有的投影、表单、做法或操作细节时才取页面说明。

## 打开、观察、填写和调用

本轮暴露平台工具时：

- `present({ target })` 在对话旁打开规范入口；`present({ target, state })` 同时更新已声明公开页面状态。以回执为实际结果，被拒绝就停止并报告。
- `observe_display` 重新读取实时显示、选择、打开的表单和未保存内容。
- `fill_form` 填写明确字段路径；若报告已有未保存修改，不要静默覆盖。
- `page_action` 只调用生成页面说明中已声明的操作。它使用与登录用户相同的权限和确认边界；不要直接调用底层写端点。

写操作返回 `awaiting_confirmation` 时不要轮询或重试：结束本轮或继续做独立工作，宿主会在用户回答后恢复。用户要求放弃未保存修改时使用声明的丢弃操作。

写给用户的平台链接使用以单个 `/` 开头的站内相对路径。页面准入、面板/投影使用权限、对象/数据权限、写权限和本人确认都由平台执行；本技能不授予额外访问。目录或检索没有列出的入口按发起用户不可用处理。
