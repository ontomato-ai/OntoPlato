# 会话状态

本文说明面板怎样为用户的某个会话保存一份本应用的状态。这份状态随会话删除。

## 三类数据放在哪里

按数据能活多久来选存储：

| 数据 | 放在哪里 | 例子 |
| --- | --- | --- |
| 属于某个会话、随会话删除的页面状态 | 会话状态（本文） | 这段对话正在编辑哪张草稿，每轮分析的视角 |
| 与会话无关、用户要长期保留的文件 | [应用个人文件空间](application-files.md) | 用户保存的场景、地图和模型 |
| 能从会话产物重新生成的缓存 | 浏览器本地缓存，不放服务端 | 根据会话产物画出的预览图 |

应用个人文件不随会话删除。如果把属于某个会话的状态放进去，用户删掉会话后它还会留着，应用只能自己清理。会话状态由平台随会话删除：不管是用户删除会话，还是删除工作区、账号或整个数据域时连带删除，都不需要应用在场。

## 范围与身份

`useAgentSessionState` 从当前已登记的应用入口取得客户端，应用来自入口，面板不能另传。每个会话、每个应用各存一份 JSON。同一应用的不同入口读到的是同一份；不同应用互相读不到。

服务端会校验登录身份和入口准入，并核对会话属于当前用户；会话不存在或不属于当前用户时返回 404。预览、智能体运行凭据和免登录分享链接都不能读写会话状态。

## SDK

在已登记面板的 Vue `setup` 中调用：

```ts
import { useAgentSessionState } from "@ontomato/sdk/panel";

const sessionState = useAgentSessionState();

async function bindDraft(sessionId: string, draftId: string) {
  for (;;) {
    const { value, revision } = await sessionState.read(sessionId);
    try {
      return await sessionState.write(sessionId, { ...(value as object), draftId }, { revision });
    } catch (error) {
      if ((error as { code?: string }).code !== "SESSION_STATE_CONFLICT") throw error;
    }
  }
}
```

| 方法 | 行为 |
| --- | --- |
| `read(sessionId)` | 返回 `{ value, revision }`；本应用从没写过时返回 `{ value: null, revision: null }` |
| `write(sessionId, value, { revision })` | 写入任意 JSON 值；`revision` 填读到的版本，首次写入填 `null`；成功返回新的 `{ revision }` |

每次写入都产生新版本，旧版本随之失效，写入 `null` 清空也一样。版本对不上时返回 412 `SESSION_STATE_CONFLICT`，说明另一处已先写入：重新读取，在新值上重做修改后再写。值按 JSON 序列化后的 UTF-8 字节数上限为 256 KiB。

## HTTP 与错误

请求要求登录凭据，并在查询参数中传 `use=<入口 ID>`。响应使用 `Cache-Control: private, no-store`。

| 方法与路径 | 行为 |
| --- | --- |
| `GET /api/agent-session-state/:appId/:sessionId` | 读取 `{ value, revision }` |
| `PUT /api/agent-session-state/:appId/:sessionId` | JSON 请求体 `{ value, revision }`，两项都必填；返回 `{ revision }` |

| HTTP / 错误码 | 含义 |
| --- | --- |
| `400` / `INVALID_REQUEST` | 会话 ID 或请求体不合法，或缺少 `revision` |
| `401` / `AUTH_REQUIRED`、`AUTH_INVALID` | 登录缺失或过期 |
| `403` / `FORBIDDEN` | 入口或身份不允许访问 |
| `404` / `APPLICATION_UNAVAILABLE` | 应用或入口不存在 |
| `404` / `NOT_FOUND` | 会话不存在、已删除或不属于当前用户 |
| `412` / `SESSION_STATE_CONFLICT` | 版本对不上，或首次写入时已有值 |
| `413` / `SESSION_STATE_TOO_LARGE` | 值超过 256 KiB |
| `422` / `PREVIEW_WRITE_FORBIDDEN` | 在预览中调用 |
| `502` / `APPLICATION_UNAVAILABLE` | 暂时无法核对应用入口 |
| `503` | 存储或依赖不可用；写入结果不确定时先读取版本确认 |

会话状态没有删除接口：平台随会话删除；应用要清空就写入 `null`。

## 相关文档

- [应用个人文件空间](application-files.md)
- [接口入口](interfaces.md)
