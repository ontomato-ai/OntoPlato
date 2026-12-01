# Ontomato 5.0 身份认证与花名册插件 FDE 开发与部署手册

本手册面向现场交付工程师（FDE）与客户集成团队：基于官方维护的唯一共享 Node.js/TypeScript 基础包 **`@ontomato/identity-plugin-sdk`**，只需编写 2–3 个业务处理函数与一份标准 `Dockerfile`，即可构建独立插件镜像并接入 Ontomato 5.0 企业版——**零产品代码改动、零定制产品镜像、零客户分支**。

---

## 一、核心交付原则

1. **只有一条交付路径**：在客户独立插件仓库中通过 `package.json` 引用 `@ontomato/identity-plugin-sdk`（**不拷贝平台一行源码**），安装业务所需外部驱动（如 `pg`、`mysql2`、客户 SDK），编写业务处理函数并构建完整容器镜像。
2. **版本号跟契约走**：契约 `v1` 对应 `@ontomato/identity-plugin-sdk` 的 `1.x` 版本，可发布至 npm 包仓库（例如 GitHub Packages）或直接打包离线 tarball（`pnpm --filter @ontomato/identity-plugin-sdk pack`）。契约外壳升级时，FDE 只需在 `package.json` 修改一个版本号重新构建镜像即可。
3. **标准能力复用**：
   - 标准 LDAP / LDAPS 账密登录可直接使用随 OntoPlato 发布的 `ontoplato-identity-plugin-ldap` 镜像（在 `deploy/docker-compose.yml` 通过 `COMPOSE_PROFILES=identity-plugin-ldap` 启用），无需另写代码；
   - 标准 CAS 2.0/3.0 跳转与受管子树同步可参考本仓 `examples/identity-plugin-cas/` 完整示例工程。

---

## 二、从包仓库安装 `@ontomato/identity-plugin-sdk`

### 2.1 本地开发配置（`.npmrc` 与令牌放置）

不要把个人或部署令牌写死进 Git 仓库的 `.npmrc`！在插件仓库根目录创建 `.npmrc`，仅引用环境变量：

```ini
@ontomato:registry=https://npm.pkg.github.com/
//npm.pkg.github.com/:_authToken=${NPM_REGISTRY_TOKEN}
```

- **本机开发**：在个人 shell 环境导出只读包读取令牌：
  ```bash
  export NPM_REGISTRY_TOKEN="<你的只读包仓库令牌>"
  npm install
  ```
- **CI 构建**：在 CI 平台中配置受保护的掩码变量 `NPM_REGISTRY_TOKEN`（或使用 CI 平台内置任务令牌）。
- **纯离线构建**：可从 OntoPlato 仓库打包或发版产物获取 `ontomato-identity-plugin-sdk-1.x.y.tgz`，在构建时通过 `SDK_TARBALL` 安装。

### 2.2 `package.json` 最小示例

```json
{
  "name": "ontomato-plugin-customer-sso",
  "version": "1.0.0",
  "private": true,
  "type": "module",
  "engines": { "node": ">=22.0.0" },
  "dependencies": {
    "@ontomato/identity-plugin-sdk": "^1.0.0"
  },
  "scripts": {
    "start": "node src/index.mjs",
    "check": "ontomato-identity-plugin check"
  }
}
```

---

## 三、编写业务处理函数（按需实现 1–3 个回调）

`@ontomato/identity-plugin-sdk`（零外部运行时依赖、自带完整 `.d.ts` 类型）自动封装 HTTP 服务、`/health`、`/v1/manifest`、HMAC-SHA256 双向签验与 300s Nonce 防重放、统一错误体与断言回传客户端。FDE 只需实现业务回调：

```js
// src/index.mjs
import { defineIdentityPlugin, startIdentityPluginServer, PluginContractError } from "@ontomato/identity-plugin-sdk";

const plugin = defineIdentityPlugin({
  id: process.env.PLUGIN_ID || "customer-sso",
  pluginVersion: "1.0.0",
  displayName: { "zh-CN": "客户统一认证", en: "Customer SSO" },
  icon: { type: "builtin", name: "shield" },

  // 1. 可选：账密验证能力（v1 平台最多启用 1 个）
  async authenticatePassword({ username, password }) {
    const ok = await verifyAgainstCustomerSystem(username, password);
    if (!ok) {
      // 密码错误返回 authenticated: false（SDK 自动以 HTTP 200 应答，绝不返回 401）
      return { authenticated: false, errorCode: "INVALID_CREDENTIALS" };
    }
    return {
      authenticated: true,
      identity: { loginCode: username, userName: ok.displayName, email: ok.email },
    };
  },

  // 2. 可选：跳转登录能力（须配套声明 redirect 元数据）
  redirect: {
    entryPath: "/login",
    buttonLabel: { "zh-CN": "使用客户统一认证登录", en: "Sign in with Customer SSO" },
    supportsRedirectParam: true,
  },
  async handleRedirect(ctx) {
    if (ctx.path === "/login") {
      const returnTo = ctx.safeRedirectParam("redirect");
      if (returnTo) ctx.setCookie("sso_return", returnTo, { maxAgeSeconds: 300 });
      const callbackUrl = ctx.publicUrl("/callback");
      return ctx.redirect(`${process.env.IDP_LOGIN_URL}?redirect_uri=${encodeURIComponent(callbackUrl)}`);
    }
    if (ctx.path === "/callback") {
      const code = ctx.query.get("code");
      const returnTo = ctx.cookies.sso_return || null;
      ctx.clearCookie("sso_return");
      const user = await exchangeCodeWithIdp(code, ctx.publicUrl("/callback"));
      if (!user) return ctx.redirect("/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE");

      // 向平台内网申报已验证身份并换一次性票据
      const assertion = await ctx.assertIdentity({
        identity: { loginCode: user.loginCode, userName: user.name },
        redirect: returnTo,
      });
      return ctx.redirect(assertion.ok ? assertion.callbackUrl : (assertion.errorCallbackUrl || "/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE"));
    }
  },

  // 3. 可选：目录快照能力（必须始终只读，上游异常抛出 502/422 中止同步）
  directory: {
    description: { "zh-CN": "客户花名册同步", en: "Customer directory sync" },
  },
  async fetchDirectorySnapshot({ targetDomainIds }) {
    const rows = await queryCustomerRoster().catch((err) => {
      throw new PluginContractError(502, "UPSTREAM_UNAVAILABLE", `Upstream failed: ${err.message}`, true);
    });
    return {
      snapshotId: `snap-${Date.now()}`,
      domains: targetDomainIds.map((domainId) => ({
        domainId,
        managedScope: {
          rootOrgPaths: [[]], // [[]] 管整棵域组织树；也可写 [["受管根1"], ["受管根2"]] 只管子树
          managedAttributeKeys: [],
          absencePolicy: "ignore", // 或 "revoke_domain"
        },
        organizations: rows.orgs,
        members: rows.members,
        skipped: rows.skipped,
      })),
      globalDepartures: rows.departures,
    };
  },
});

await startIdentityPluginServer(plugin);
```

### 编写红线检查清单
- **禁止**在日志中输出用户明文密码、`PLUGIN_SHARED_SECRET` 或外部系统凭据；
- **禁止**在 `/v1/redirect/*` 返回复杂业务页面或内嵌第三方脚本（仅返回 `302` 重定向或极简错误过渡页）；
- **禁止**在外部数据源失败、超时或响应残缺时返回空 `members: []`（必须抛 `PluginContractError(502/422, ...)`，防止误触发缺席撤域）；
- **禁止**在插件中尝试授予或推测角色权限——插件只输出组织路径、成员与受管权限属性，角色授权由域管理员在 Ontomato 组织授权中配置。

---

## 四、本机契约自测（上线前必跑）

`@ontomato/identity-plugin-sdk` 内置 `ontomato-identity-plugin check` 自测 CLI，自动验证健康检查、无签 `401`、篡改 `401`、过期 `401`、重放 `401`、自述 Schema、账密成功/失败（确认错密返 `200`）与目录快照范围校验：

```bash
# 终端 1：启动插件
PLUGIN_ID=customer-sso PLUGIN_SHARED_SECRET="0123456789abcdef0123456789abcdef" npm start

# 终端 2：运行契约自测
npx ontomato-identity-plugin check \
  --url http://127.0.0.1:8090 \
  --plugin-id customer-sso \
  --secret "0123456789abcdef0123456789abcdef" \
  --username testuser \
  --password correct-pass \
  --bad-password wrong-pass \
  --domain-ids domain-1
```

全部项输出 `[PASS]` 且退出码为 `0` 后再构建镜像。

---

## 五、标准 `Dockerfile` 示例

使用 Docker BuildKit secret 注入 `NPM_REGISTRY_TOKEN`，确保令牌绝不残留进镜像层：

```dockerfile
# syntax=docker/dockerfile:1.7
ARG NODE_RUNTIME_IMAGE=node:24-bookworm-slim
FROM ${NODE_RUNTIME_IMAGE}

ENV NODE_ENV=production PLUGIN_HOST=0.0.0.0 PLUGIN_PORT=8090
WORKDIR /app

COPY package.json package-lock.json .npmrc ./
RUN --mount=type=secret,id=npm_registry_token \
    NPM_REGISTRY_TOKEN="$(cat /run/secrets/npm_registry_token)" npm ci --omit=dev

COPY src/ ./src/

USER node
EXPOSE 8090
CMD ["node", "src/index.mjs"]
```

构建与推送示例（以 GHCR 为例）：

```bash
docker build \
  --secret id=npm_registry_token,env=NPM_REGISTRY_TOKEN \
  -t ghcr.io/your-org/ontomato-plugin-customer-sso:1.0.0 .
docker push ghcr.io/your-org/ontomato-plugin-customer-sso:1.0.0
```

> 如需在 Node 24 中直接运行 `.ts` 源码，只需 `CMD ["node", "src/index.ts"]`（使用可擦除 TypeScript 语法）或按常规 `tsc` 编译到 `dist/`。

---

## 六、部署接入与上线验收

1. **添加编排片段 `docker-compose.plugins.yml`**（参考仓库 `deploy/docker-compose.plugins.example.yml`）：
   - 将插件容器挂入 `data-agent-network`，**不配置 `ports:`**（不对外开宿主端口）；
   - 在部署目录 `.env` 的 `COMPOSE_FILE` 中追加 `:docker-compose.plugins.yml`，例如：
     `COMPOSE_FILE=docker-compose.yml:docker-compose.plugins.yml`
   - 密钥统一写入 `.env`（如 `CAS_PLUGIN_SHARED_SECRET`），由编排与 `identity-plugins.yaml` 共同引用 `${...}`。
2. **登记 `./backend_data/identity-plugins.yaml`**（参考仓库 `deploy/identity-plugins.example.yaml`）：
   - 配置 `id`、`enabled: true`、`baseUrl`（如 `http://identity-plugin-cas:8091`）、`sharedSecret: "${...}"`、`allowedCapabilities`、`authPolicy` 与 `directoryPolicy`。
   - 目录同步生效前，**先确认每个目标域已存在域根组织**（5.0 新建域默认不带根组织）。
3. **启动与验证**：
   ```bash
   docker compose up -d
   ```
   - 用无域 `superAdmin` 登录超管控制台 → 左侧 **「身份插件」** 分组，核对插件状态为 `READY`；
   - 对目录插件先点 **「预览同步」** 或 **「立即同步」**（弹窗先展示预检计划，确认按域计数、无角色授权提示 `orgsWithoutRoleGrants` 与跳过项后再确认执行）；
   - 核验普通员工登录正常，且内置 `superAdmin` 与域内置管理员仍仅走本地口令。
