# Ontomato 5.0 身份认证与花名册同步插件契约（v1）

本文档定义 Ontomato 5.0 企业版与进程外 HTTP 身份插件之间的唯一稳定契约（`contractVersion: "v1"`）。任何遵循本契约的独立容器（不限开发语言，官方维护 Node.js/TypeScript 共享包 `@ontomato/identity-plugin-sdk`）均可接入平台，实现**账密认证（`password`）**、**外部单点跳转登录（`redirect`）**与**组织/花名册目录同步（`directory`）**，无需修改产品源码或打包定制版产品镜像。

---

## 一、运行形态与接口可达范围

插件是部署编排里多出来的一个普通容器，与 OntoPlato 产品服务（`data-engine`、`gateway` 等）同处 `ontoplato-network` 内部网络，对外**不新开宿主端口**。部署者在 `./backend_data/identity-plugins.yaml`（容器内路径 `/deploy/identity-plugins.yaml`）中登记插件 ID、内网地址、每插件独立密钥与授权策略。

| 接口 | 调用方向 | 可达范围 | 认证与防护机制 |
| --- | --- | --- | --- |
| `GET /v1/manifest` | 平台 Java → 插件 | 仅 `ontoplato-network` 内网 | 平台 HMAC-SHA256 签名；插件验签 + 300s 时间窗 + Nonce 防重放 |
| `POST /v1/auth/password` | 平台 Java → 插件 | 仅 `ontoplato-network` 内网 | 平台 HMAC-SHA256 签名；密码仅在本地口令失败且账号非内置管理员时透传，双方禁写日志 |
| `POST /v1/directory/snapshot` | 平台 Java → 插件 | 仅 `ontoplato-network` 内网 | 平台 HMAC-SHA256 签名；**必须始终只读**，绝不接收 `mode` 参数 |
| `POST /internal/identity-plugins/{pluginId}/assertions` | 插件 → 平台 Java | 仅 `ontoplato-network` 内网（网关对 `/internal/*` 外网返回 `404`） | 每插件独立密钥 HMAC-SHA256 签名 + 300s 时间窗 + 按插件分桶 Nonce 防重放；硬禁内置账号；校验 `redirect` 仅限站内相对路径 |
| `GET/POST ${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}/*` | 浏览器 → 网关 Nginx → 插件 `/v1/redirect/*` | 经产品既有对外入口公网可达，不多开端口 | 网关 `auth_request` 调 Java `/internal/identity-plugins/route` 仲裁（只返 `204`/`403`）；路径强锁定在 `/v1/redirect/*`；剥离 `X-Ontomato-*` / `tk` / `x-api-key`；`proxy_cookie_path` 将插件 Cookie 限在 `${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}/` |
| `GET /sso/providers` | 浏览器 → 平台 Java | 公开（无认证，`Cache-Control: no-store`） | 只返回 `hasPasswordPlugin` 与已就绪跳转插件的展示元数据，绝不含密钥或内网地址 |
| `GET/POST /platform/identity-plugins/**` | 超管控制台 → 平台 Java | 管理口可达 | 仅限无域 `superAdmin`，零密钥回显，目录同步进程内按插件互斥防重入 |

---

## 二、双向 HMAC-SHA256 签名规范

Platform → Plugin 与 Plugin → Platform 均采用完全一致的请求头与签名算法：

- **必带请求头**：
  - `X-Ontomato-Contract-Version: v1`
  - `X-Ontomato-Plugin-Id: <pluginId>`（正则 `^[a-z0-9][a-z0-9-]{0,31}$`）
  - `X-Ontomato-Timestamp: <unix_epoch_seconds>`（与服务端时钟偏差 ≤ 300 秒）
  - `X-Ontomato-Nonce: <8~128 字符随机值>`（300 秒窗内防重放）
  - `X-Ontomato-Signature: v1=<lowercase_hex(HMAC-SHA256(sharedSecret, canonical))>`
- **密钥要求**：每个启用插件独立配置 `sharedSecret`，UTF-8 长度至少 **32 字节**。
- **规范签名串（`canonical`）**：
  ```text
  {HTTP_METHOD}\n{PATH_AND_QUERY}\n{PLUGIN_ID}\n{TIMESTAMP}\n{NONCE}\n{LOWERCASE_HEX_SHA256(RAW_BODY_BYTES)}
  ```
  - 空请求体（如 `GET /v1/manifest`）的摘要固定为 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`。
  - 签名比对必须使用常量时间比较。

---

## 三、版本、错误体与状态码约定

- **版本机制**：路径前缀 `/v1/...`、请求头 `X-Ontomato-Contract-Version: v1`、JSON 顶层 `"contractVersion": "v1"` 三处一致。`@ontomato/identity-plugin-sdk` 主版本号与契约对齐（契约 `v1` 对应包 `1.x`）。`v1` 内双方忽略未知可选字段；不兼容插件自动标 `INCOMPATIBLE` 并降级停用，不影响本地登录。
- **统一非 2xx 错误体**：
  ```json
  {
    "contractVersion": "v1",
    "error": {
      "code": "UPSTREAM_UNAVAILABLE",
      "message": "LDAP server timed out after 5000ms",
      "retryable": true,
      "details": {}
    }
  }
  ```
- **状态码语义**：
  - `200 OK`：协议与业务执行完成（**用户账密错误必须返回 `200 OK` + `"authenticated": false`**，绝不返回 `401`）；
  - `400 Bad Request`：`INVALID_REQUEST`（如非法 JSON、`redirect` 非站内相对路径）；
  - `401 Unauthorized`：`AUTH_SIGNATURE_INVALID` / `AUTH_TIMESTAMP_SKEW` / `AUTH_NONCE_REPLAYED`；
  - `403 Forbidden`：`CAPABILITY_DISABLED` / `ACCOUNT_NOT_FOUND` / `ACCOUNT_DISABLED` / `BUILTIN_ACCOUNT_FORBIDDEN` / `NO_AVAILABLE_DOMAIN` / `DOMAIN_NOT_AUTHORIZED`；
  - `404 Not Found`：`PLUGIN_NOT_FOUND`；
  - `409 Conflict`：`SYNC_ALREADY_RUNNING`；
  - `422 Unprocessable Entity`：`SOURCE_VALIDATION_FAILED`（外部数据源或快照校验失败，平台立即中止且本地零改动）；
  - `502 / 503 / 504`：`UPSTREAM_UNAVAILABLE` / `PLUGIN_MISCONFIGURED` / `INTERNAL_ERROR`。

---

## 四、四个契约接口详述

### 4.1 自述接口 `GET /v1/manifest`

```json
{
  "contractVersion": "v1",
  "pluginVersion": "1.0.0",
  "id": "campus-cas",
  "displayName": { "zh-CN": "校园统一认证", "en": "Campus CAS SSO" },
  "icon": { "type": "builtin", "name": "shield" },
  "capabilities": ["redirect", "directory"],
  "redirect": {
    "entryPath": "/login",
    "buttonLabel": { "zh-CN": "使用校园 CAS 登录", "en": "Sign in with Campus CAS" },
    "supportsRedirectParam": true
  },
  "directory": {
    "description": { "zh-CN": "组织与花名册同步", "en": "Organization and roster sync" }
  }
}
```

- `id` 必须与 `identity-plugins.yaml` 中登记的 `id` 完全一致；
- `icon` 仅允许 `type="builtin"`（白名单 `shield | key | building | globe | lock | users`）或 `type="dataUrl"`（仅 `data:image/(png|jpeg|webp);base64,` 且 ≤ 32 KB，禁止 SVG/HTML）；
- `redirect.entryPath` 必须以 `/` 开头、不含 `..`、`?`、`#`、`//`；
- `directory` 不声明 `supportsPreview`（预检是平台侧只读计划能力）。

### 4.2 账密验证 `POST /v1/auth/password`

- v1 最多允许启用 **1 个** `password` 能力插件（登记超过 1 个时启动快速失败）。
- 登录页表单不变：平台 Java 先验证本地密码；仅当本地验证未通过且账号既非 `superAdmin` 也非任何域内置管理员（`is_admin = 1`）时，才转发本接口。
- 请求：
  ```json
  {
    "contractVersion": "v1",
    "requestId": "req-...",
    "username": "zhangsan",
    "password": "user-password",
    "clientContext": { "ip": "10.0.0.12", "userAgent": "...", "locale": "zh-CN" }
  }
  ```
- 成功响应（`200 OK`）：
  ```json
  {
    "contractVersion": "v1",
    "authenticated": true,
    "identity": {
      "loginCode": "zhangsan",
      "userName": "张三",
      "email": "zhangsan@example.com",
      "mobileNumber": null,
      "imsAddress": null,
      "notes": null
    }
  }
  ```
- 凭据无效响应（`200 OK`）：
  ```json
  {
    "contractVersion": "v1",
    "authenticated": false,
    "errorCode": "INVALID_CREDENTIALS",
    "message": "Invalid username or password"
  }
  ```

### 4.3 跳转登录（`/v1/redirect/*` + `POST /internal/identity-plugins/{pluginId}/assertions`）

1. 浏览器访问 `${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}{entryPath}`（可选带 `?redirect=/#/workspace`），网关转发至插件 `/v1/redirect{entryPath}`，并透传 `X-Forwarded-Proto`、`X-Forwarded-Host`、`X-Forwarded-Prefix`。
2. 插件将浏览器 302 重定向到外部 IdP（CAS / OIDC / OAuth2 / SAML / 企业微信等），IdP 验证完毕回调至 `${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}/callback`。
3. 插件服务端向外部 IdP 验票得到可靠身份后，调用平台内网接口 `POST http://data-engine:18087/internal/identity-plugins/{pluginId}/assertions`（携带双向 HMAC 签名）：
   ```json
   {
     "contractVersion": "v1",
     "requestId": "req-...",
     "identity": { "loginCode": "20240001", "userName": "张三", "email": null, "mobileNumber": null, "imsAddress": null, "notes": null },
     "domainHint": null,
     "redirect": "/#/workspace"
   }
   ```
4. 平台校验通过后返回 `200 OK`：
   ```json
   {
     "contractVersion": "v1",
     "status": "ticket_issued",
     "ticket": "8f0e2c...",
     "callbackUrl": "/#/auth/callback?ticket=8f0e2c...&redirect=%2F%23%2Fworkspace",
     "expiresInSeconds": 300
   }
   ```
   无论单域或多域用户，插件均直接 `302 Found` 到 `callbackUrl`（业务拒绝时返 `403` 与 `errorCallbackUrl`，插件同样直接 302）。前端 `AuthCallbackPage` 统一完成换票、多域选域与清除 URL 票据。
5. **前端同源约束**：因 `/identity-plugins/{pluginId}/*` 与产品同源，插件在该路径上只应返回 `302` 重定向或极简静态过渡页。

### 4.4 目录快照 `POST /v1/directory/snapshot`

- 请求（**无 `mode` 参数**）：
  ```json
  {
    "contractVersion": "v1",
    "requestId": "run-...",
    "targetDomainIds": ["domain-a", "domain-b"]
  }
  ```
- 响应（`200 OK`，单次建议 ≤ 10,000 成员、响应体 ≤ 20 MB）：
  ```json
  {
    "contractVersion": "v1",
    "snapshotId": "snap-20261201T093000Z",
    "generatedAt": "2026-12-01T09:30:00Z",
    "domains": [
      {
        "domainId": "domain-a",
        "managedScope": {
          "rootOrgPaths": [["完整版"], ["学院版"]],
          "managedAttributeKeys": ["学院"],
          "absencePolicy": "revoke_domain"
        },
        "organizations": [
          { "path": ["完整版"] },
          { "path": ["学院版", "计算机学院"] }
        ],
        "members": [
          {
            "loginCode": "20240001",
            "profile": { "userName": "张三", "email": null, "mobileNumber": null, "imsAddress": null, "notes": null },
            "orgPaths": [["学院版", "计算机学院"]],
            "attributes": { "学院": ["计算机学院"] }
          }
        ],
        "skipped": [{ "who": "李四", "reason": "no unique loginCode" }]
      }
    ],
    "globalDepartures": [
      { "matchBy": "loginCode", "loginCode": "old_uid" },
      { "matchBy": "userName", "userName": "已离职员工" }
    ],
    "skipped": []
  }
  ```
- **统一对账与锁定规则**：
  - `managedScope.rootOrgPaths` 为必填非空数组：传 `[[]]` 表示受管整个域组织树；传 `[["完整版"], ["学院版"]]` 表示仅受管所列子树。所有 `organizations[].path` 与 `members[].orgPaths` 必须落在其覆盖范围内。
  - `members[]` 始终使用必填 `loginCode`；`orgPaths` 省略（`null`）时仅入域不改现有组织关系，传 `[]` 时清空受管范围内未锁定关系。
  - 锁定关系（`locked=1`）**永远保留**；受管范围内未锁定关系跟快照走；受管范围外的手工组织关系**一律不动**。
  - `absencePolicy="revoke_domain"` 仅在平台 `directoryPolicy.allowDomainMembershipRevoke=true` 时生效：若缺席成员在范围外仍有手工组织关系，只移除范围内未锁定关系并清空 `managedAttributeKeys`，**保留域资格与范围外组织**；若范围内存在锁定关系则同样保留域资格与锁定关系；仅当范围内无锁定且范围外无组织关系时才移出本域。
  - 平台**绝不自动创建缺失的域根组织**（缺根按域报错回滚），**绝不清本域直接角色**；对尚无直接或祖先 `subtree` 角色授权覆盖的目标组织，在同步报告 `orgsWithoutRoleGrants` 中给出非阻断提示。
  - `globalDepartures[]` 仅在平台 `directoryPolicy.allowGlobalAccountDelete=true` 时生效，是唯一允许 `matchBy: "userName"` 的位置（在目标域非内置账号中严格唯一命中 1 条才全局删号，多条记入 `skipped`）。

---

## 五、安全边界（攻破单个插件最坏能做到什么、做不到什么）

- **最坏能做到**：若某个具备 `redirect`/`password` 能力的插件被攻破或密钥泄露，攻击者可在内网以该插件身份伪造认证，换取该插件 `allowedDomains` 范围内**已在用普通账号**的一次性登录票据（若同时攻破跳转响应，可在 `/identity-plugins/{id}/*` 向访问者下发恶意页面）。
- **绝对做不到**：
  1. 绝无法接管 `superAdmin` 或任何域的内置管理员（`is_admin = 1`）：平台硬性只认本地密码且绝不向插件发送其口令；
  2. 绝无法从公网直接访问 `/internal/identity-plugins/*/assertions`（网关外网返 `404`、`data-engine` 无宿主端口）；
  3. 绝无法越权跨能力或冒充其他插件（每插件独立密钥；纯账密/纯目录插件调断言返 `403`）；
  4. 绝无法越出 `allowedDomains`、`targetDomainIds` 边界，绝无法复活停用/删除账号、覆写已有账号密码与资料、或直接授予/窃取角色；
  5. 绝无法借目录同步破坏人工锁定关系，或借外部数据源故障清空本地授权（上游失败/校验失败即中止且零改动；全局删号与缺席撤域默认关闭）；
  6. 绝无法借 Cookie 污染产品根路径或其他插件（网关 `proxy_cookie_path` 硬隔离）。

---

## 六、已知限制

1. **一次性登录票据未绑定发起浏览器上下文**：持有未消费回调链接（含 `ticket`）的人可在另一浏览器完成该票据对应的登录；此为既有票据机制边界，票据有效时间 300 秒且消费一次即销毁。
2. **目录快照 v1 整份返回不分页**：建议单次快照控制在 **≤ 10,000 成员、响应体 ≤ 20 MB**（可通过 `timeoutsMs.directory` 调整超时）。
