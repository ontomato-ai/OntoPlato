# 应用个人文件空间

本文说明面板通过 SDK 保存个人文件、交接会话文件，以及向编辑器提供带相对路径的授权资源的接口。

## 范围与身份

`useApplicationFiles` 从当前已登记的应用入口取得文件空间，按数据域、稳定应用 ID、当前用户隔离。服务端校验登录身份与入口准入；调用方不能指定文件所有者。预览和智能体运行凭据不能访问此接口。标准面板与可信组件在平台页面内执行；此接口不提供恶意同源脚本之间的浏览器隔离。

文件保存到 Workbench PostgreSQL，元数据、内容、版本和配额同时提交，不需要额外文件服务或三维后台。文件不会随会话删除；属于某个会话、应随会话删除的页面状态请用[会话状态](agent-session-state.md)。文件也不会随上传暂存过期、组件升级或应用源码发布而删除。删除应用登记也保留文件，但无法再通过已删除入口访问。重新创建同名应用不会获得旧应用文件；恢复访问必须恢复原稳定应用身份。文件不包含在应用源码包导出中。删除整个数据域时，既有域清理流程会删除该域的文件、配额和资源授权。

## SDK

在已登记面板的 Vue `setup` 中调用：

```ts
import { useApplicationFiles } from "@ontomato/sdk/panel";

const files = useApplicationFiles();
const root = `scenes/${crypto.randomUUID()}/`;
await files.writeFile(root + "models/model.glb", transformedModel, { ifNoneMatch: "*" });
const saved = await files.writeFile(root + "scene.json", JSON.stringify(scene), { ifNoneMatch: "*" });
const current = await files.readFile(root + "scene.json");
await files.writeFile(root + "scene.json", JSON.stringify(editedScene), { ifMatch: current.metadata.revision });
const url = await files.getResourceUrl(root + "scene.json");
```

示例中的 `transformedModel`、`scene` 和 `editedScene` 由应用提供。平台不解析场景内容。应用先保存不可变资源路径，最后保存入口文件；只修改配置时只写入口文件。

| 方法 | 行为 |
| --- | --- |
| `writeFile(path, data, options)` | 接受 File、Blob、ArrayBuffer、Uint8Array、UTF-8 字符串；必须指定 `ifNoneMatch: "*"` 或 `ifMatch: revision` |
| `readFile(path)` | 返回 `{ data: Blob, metadata }`，元数据与本次内容来自同一个版本 |
| `statFile(path)` | 返回文件路径、大小、类型、修改时间和版本，不读取文件内容 |
| `listFiles({ prefix, cursor, limit })` | 返回直接子文件、虚拟子目录和 `nextCursor`；默认 50，最多 200；前缀为空或以 `/` 结尾 |
| `readSource(ref)` | 鉴权读取当前用户的会话附件或 Skill 产物，返回 Blob |
| `getResourceUrl(path)` | 返回保留完整逻辑路径的临时授权资源 URL，同目录调用复用访问授权 |
| `openResourceAccess(root)` | 返回 `{ id, baseUrl, expiresAt }`；根为空或以 `/` 结尾 |
| `revokeResourceAccess(id)` | 撤销当前用户与应用的一次资源授权 |
| `copy(source, destination)` / `move(source, destination)` | 复制或移动文件及整个虚拟目录，目标存在时拒绝；目录操作在同一事务内完成 |
| `remove(path, { recursive?, ifMatch? })` | 删除文件；非空目录必须显式 `recursive: true`；可用 `ifMatch` 防止删除已变化文件 |

写入自动产生虚拟目录，不需要创建空目录。路径采用 NFC Unicode，禁止绝对路径、空片段、`.`、`..`、反斜线、控制字符及 `% ? # :`。目录复制或移动不能以自身或子目录为目标。移动仅在完整写入目标后删除源，失败则回滚。用户修改显示名称时无需移动目录。

## 会话交接与资源访问

附件引用为 `{ kind: "attachment", sessionId, path: "inputs/model.glb" }`；产物引用为 `{ kind: "artifact", sessionId, artifactId }`。引用必须来自当前用户有权读取的 Workbench 会话。读取后由应用转换，再通过 `writeFile` 保存；接口不接受任意 URL 或服务器文件路径。源文件已删除或过期时无法再导入，已保存副本不受影响。读取不自动触发浏览器文件选择器。

资源授权持续 15 分钟，只允许读取指定目录及其后代。URL 中的票据属于受限凭据，不应持久保存、写进场景文件或发送给模型。JSON、模型和贴图中只保存相对路径；模型加载器可以使用 `./` 与 `../`，但请求不能离开授权根。编辑器无需登录令牌。面板销毁时 SDK 尝试撤销其授权；到期后需重新调用 SDK 取得地址，已加载的浏览器内容无法被撤回。显式撤销立即阻止后续请求。

Workbench 与内置网关的访问日志隐藏资源票据。自建代理、监控与编辑器日志也必须隐藏票据。原始资源响应使用 `private, no-store`、`nosniff`、受限 CSP 和禁止 Referrer；未知文件类型作为附件返回。

## HTTP 与错误

普通接口要求登录凭据，并在查询参数中传 `use=<入口 ID>`；应用 ID 只是服务端需要重新验证的定位参数。写入请求使用 `application/octet-stream`，包括 JSON 文件内容。部署前缀由 SDK 和服务端处理。

| 方法与路径 | 行为 |
| --- | --- |
| `GET /api/application-files/:appId` | 目录列表，支持 `prefix`、`cursor`、`limit` |
| `GET /api/application-files/:appId/stat/*` | 文件元数据 |
| `GET /api/application-files/:appId/files/*` | 文件内容；`ETag` 与 URI 编码的 `X-File-Metadata` 对应本次读取 |
| `PUT /api/application-files/:appId/files/*` | 条件写入：`If-None-Match: *` 或 `If-Match: "revision"` |
| `POST /api/application-files/:appId/source` | 读取结构化来源引用 |
| `POST /api/application-files/:appId/resource-access` | 创建授权，JSON 请求体为 `{ root }` |
| `DELETE /api/application-files/:appId/resource-access/:id` | 撤销授权 |
| `GET /api/application-file-resources/:ticket/*` | 用目录票据读取文件，不传递登录凭据 |
| `POST /api/application-files/:appId/copy` / `move` | JSON 请求体为 `{ source, destination }` |
| `POST /api/application-files/:appId/remove` | JSON 请求体为 `{ path, recursive?, ifMatch? }` |

| HTTP / 错误码 | 含义 |
| --- | --- |
| `401` / `AUTH_REQUIRED`、`AUTH_INVALID` | 登录缺失或过期 |
| `403` / `FILE_FORBIDDEN` | 入口、身份或目录范围不允许访问 |
| `403` / `FILE_ACCESS_EXPIRED` | 资源票据过期、无效或已撤销 |
| `404` / `FILE_NOT_FOUND` | 当前空间没有该文件 |
| `412` / `FILE_REVISION_CONFLICT` | 文件已存在，或更新/删除版本不匹配 |
| `428` / `FILE_PRECONDITION_REQUIRED` | 写入未指定唯一前置条件 |
| `409` / `FILE_PATH_CONFLICT`、`DIRECTORY_NOT_EMPTY` | 路径冲突或缺少递归删除选项 |
| `413` / `FILE_TOO_LARGE`、`FILE_QUOTA_EXCEEDED` | 文件大小或配额超限 |
| `429` / `FILE_ACCESS_LIMIT` | 同一空间超过 64 个同时有效的资源授权 |
| `503` | 存储或依赖不可用；网络中断时先读取版本确认写入结果 |

## 限额与运维

文件上限为 50 MiB，`.json` 为 2 MiB。聊天附件原有限额仍为 20 MiB，面板操作上传暂存仍为 50 MiB、15 分钟；这些上传通道不等同于持久文件空间。模型转换可能增大文件，应用应在保存前检查输出大小。目录列表不加载模型内容，复制则会增加实际存储用量。

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `APPLICATION_FILES_APP_QUOTA_BYTES` | `1073741824` | 每个数据域、用户、应用的总配额 |
| `APPLICATION_FILES_USER_QUOTA_BYTES` | `5368709120` | 同一数据域内用户所有应用的总配额 |

配额为正整数字节数且不得小于单文件上限；配置变更后重启 Workbench。并发配额检查由数据库事务锁保护。启动迁移新增独立文件表，不迁移或删除原有数据。备份 PostgreSQL 即包含文件内容；容量规划应计入 WAL 和备份开销。普通写入失败没有半成品记录；已成功保存但未被入口引用的资源保留并占用配额，需应用显式清理。空目录、历史版本、共享和分片续传不在此接口范围内。

## 相关文档

- [会话状态](agent-session-state.md)
- [应用与工作台](../capabilities/apps-and-workbench.md)
- [接口入口](interfaces.md)
