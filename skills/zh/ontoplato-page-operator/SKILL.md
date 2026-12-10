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
- `observe_display` 是唯一的完整只读通道，返回当前显示、选择、已声明状态以及所有打开表单的完整 `values` 与未保存状态。
- `fill_form` 填写明确字段路径；若报告已有未保存修改，不要静默覆盖。
- `page_action` 只调用生成页面说明中已声明的操作。它使用与登录用户相同的权限和确认边界；不要直接调用底层写端点。

### 读取精简回执与按需重看

`present`、`fill_form`、`page_action` 返回**精简回执**，只包含本步结果与本步引起变化的字段，不再原样带回整张表单 `values`：

- `fill_form` 请求并原样落地的字段只列在 `filledFields` 中，不重复回显值；只有被表单或属主改写（规范化、默认值覆盖）或因联动/条件分支变化而改动的字段，才会进入 `changedFields`、`removedFields`（被移除的键，区别于清空为 `null` / `""`）或 `truncatedFields`。
- 保密字段绝不回传值；已填状态变化只记在 `changedSecretFields` 路径列表中。
- 本步新打开或切换目标后的表单带 `valuesOmitted: true`（仅含 `member`、`target`、`dirty`、`dirtyFields` 等元信息）。
- 单个变化字段序列化超过 512 字符、或单张表单变化总长超过 2048 字符时，该字段不进 `changedFields`，改以 `{ path, type, size, preview }` 写入 `truncatedFields`（`preview` 仅作前 120 字符预览，不是完整值）。
- **何时必须调用 `observe_display`**：需要查看整张表单、读取 `valuesOmitted: true` 的初始/重载值、获取 `truncatedFields` 的全文、对当前表单内容拿不准，或者回执返回 `reobserveRequired: true`（附 `drift`）/ `reason: "stale"` 时，先调用 `observe_display` 重新查看完整页面并重新对齐，再决定下一步。

最小示例（修改嵌套字段 `/function/name` 触发联动与大字段截断）：

```json
// fill_form({ values: { "/function/name": "calc_revenue" } }) 回执节选
{
  "status": "filled",
  "reason": "form_updated",
  "member": "form",
  "filledFields": ["/function/name"],
  "current": {
    "known": true,
    "target": {
      "kind": "page",
      "url": "/ontology/metric-views/new",
      "forms": [
        {
          "member": "form",
          "dirty": true,
          "dirtyFields": ["/function/name", "/function/returnType", "/function/files"],
          "changedFields": { "/function/returnType": "table" },
          "truncatedFields": [
            { "path": "/function/files", "type": "object", "size": 1480, "preview": "{\"main.py\":\"def calc_revenue..." }
          ]
        }
      ]
    }
  }
}
```

上例中 `/function/name` 原样落地故只见于 `filledFields`；联动产生的 `/function/returnType` 在 `changedFields`；超长的 `/function/files` 落入 `truncatedFields`，若需查看其完整代码，调用一次 `observe_display()` 读取完整 `forms[].values`。

写操作返回 `awaiting_confirmation` 时不要轮询或重试：结束本轮或继续做独立工作，宿主会在用户回答后恢复。等待确认期间，重渲染、关掉抽屉或弹窗、离开页面再回来都不会作废确认；用户在对话里点执行时，执行的是冻结的那一版。只有页面上该入口仍打开且用户在页面上改过值时，对话里点执行才两版都不执行，只显示平台提示请用户在页面上提交或让智能体按新值重新发起，并了结这条确认。用户在页面上自行完成同一操作，或在对话里选择不执行，也会了结确认。以上平台提示都不会唤醒智能体。用户要求放弃未保存修改时使用声明的丢弃操作。

写给用户的平台链接使用以单个 `/` 开头的站内相对路径。页面准入、面板/投影使用权限、对象/数据权限、写权限和本人确认都由平台执行；本技能不授予额外访问。目录或检索没有列出的入口按发起用户不可用处理。
