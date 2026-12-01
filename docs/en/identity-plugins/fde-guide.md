# Ontomato 5.0 Identity Authentication and Roster Plugin FDE Development and Deployment Guide

This guide is for field delivery engineers (FDEs) and customer integration teams. With the single officially maintained Node.js/TypeScript base package **`@ontomato/identity-plugin-sdk`**, you write just 2–3 business handler functions plus one standard `Dockerfile` to build a standalone plugin image and integrate it with Ontomato 5.0 Enterprise — **zero product code changes, zero customized product images, zero customer branches**.

---

## 1. Core delivery principles

1. **There is only one delivery path**: in the customer's standalone plugin repository, reference `@ontomato/identity-plugin-sdk` through `package.json` (**without copying a single line of platform source code**), install the external drivers the business needs (such as `pg`, `mysql2`, a customer SDK), write the business handler functions and build a complete container image.
2. **Version numbers follow the contract**: contract `v1` corresponds to `@ontomato/identity-plugin-sdk` `1.x`, published to your npm package registry (for example GitHub Packages) or packaged directly as an offline tarball (`pnpm --filter @ontomato/identity-plugin-sdk pack`). When the contract shell is upgraded, an FDE only changes one version number in `package.json` and rebuilds the image.
3. **Standard capabilities are reused**:
   - Standard LDAP / LDAPS password login can use the `ontoplato-identity-plugin-ldap` image shipped with OntoPlato directly (enabled in `deploy/docker-compose.yml` via `COMPOSE_PROFILES=identity-plugin-ldap`), with no code to write;
   - The standard CAS 2.0/3.0 redirect and managed-subtree synchronization are demonstrated in the complete example project `examples/identity-plugin-cas/` in this repository.

---

## 2. Installing `@ontomato/identity-plugin-sdk` from a package registry

### 2.1 Local development configuration (`.npmrc` and token placement)

Never hard-code a personal or deployment token into a `.npmrc` committed to Git! Create `.npmrc` in the plugin repository root and reference environment variables only:

```ini
@ontomato:registry=https://npm.pkg.github.com/
//npm.pkg.github.com/:_authToken=${NPM_REGISTRY_TOKEN}
```

- **Local development**: export a read-only package registry token in your personal shell:
  ```bash
  export NPM_REGISTRY_TOKEN="<your read-only package registry token>"
  npm install
  ```
- **CI build**: configure a protected, masked `NPM_REGISTRY_TOKEN` secret in your CI variables (or use your platform's built-in job token).
- **Fully offline build**: pack `ontomato-identity-plugin-sdk-1.x.y.tgz` from the OntoPlato repository or release artifacts and install it at build time through `SDK_TARBALL`.

### 2.2 Minimal `package.json`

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

## 3. Writing the business handler functions (implement 1–3 callbacks as needed)

`@ontomato/identity-plugin-sdk` (zero external runtime dependencies, with complete bundled `.d.ts` types) wraps the HTTP server, `/health`, `/v1/manifest`, bidirectional HMAC-SHA256 signing and verification with 300s nonce replay protection, the unified error body and the assertion reporting client. An FDE implements only the business callbacks:

```js
// src/index.mjs
import { defineIdentityPlugin, startIdentityPluginServer, PluginContractError } from "@ontomato/identity-plugin-sdk";

const plugin = defineIdentityPlugin({
  id: process.env.PLUGIN_ID || "customer-sso",
  pluginVersion: "1.0.0",
  displayName: { "zh-CN": "客户统一认证", en: "Customer SSO" },
  icon: { type: "builtin", name: "shield" },

  // 1. Optional: password verification capability (the v1 platform enables at most one)
  async authenticatePassword({ username, password }) {
    const ok = await verifyAgainstCustomerSystem(username, password);
    if (!ok) {
      // A wrong password returns authenticated: false (the SDK answers with HTTP 200 automatically, never 401)
      return { authenticated: false, errorCode: "INVALID_CREDENTIALS" };
    }
    return {
      authenticated: true,
      identity: { loginCode: username, userName: ok.displayName, email: ok.email },
    };
  },

  // 2. Optional: redirect login capability (must be declared together with redirect metadata)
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

      // Report the verified identity to the platform's internal endpoint and exchange it for a one-time ticket
      const assertion = await ctx.assertIdentity({
        identity: { loginCode: user.loginCode, userName: user.name },
        redirect: returnTo,
      });
      return ctx.redirect(assertion.ok ? assertion.callbackUrl : (assertion.errorCallbackUrl || "/#/auth/callback?errorCode=UPSTREAM_UNAVAILABLE"));
    }
  },

  // 3. Optional: directory snapshot capability (always read-only; upstream errors throw 502/422 to abort the sync)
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
          rootOrgPaths: [[]], // [[]] manages the entire domain organization tree; [["managed root 1"], ["managed root 2"]] manages subtrees only
          managedAttributeKeys: [],
          absencePolicy: "ignore", // or "revoke_domain"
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

### Red-line checklist

- **Never** log users' plaintext passwords, `PLUGIN_SHARED_SECRET` or external system credentials;
- **Never** return complex business pages or embedded third-party scripts under `/v1/redirect/*` (return only `302` redirects or a minimal error transition page);
- **Never** return an empty `members: []` when the external data source fails, times out or returns an incomplete response (throw `PluginContractError(502/422, ...)` instead, so absence-based domain revocation is not triggered by mistake);
- **Never** try to grant or infer role permissions inside the plugin — a plugin outputs only organization paths, members and managed permission attributes; role grants are configured by domain administrators in Ontomato organization grants.

---

## 4. Local contract self-test (required before going live)

`@ontomato/identity-plugin-sdk` ships the `ontomato-identity-plugin check` self-test CLI, which automatically verifies the health check, unsigned `401`, tampered `401`, expired `401`, replayed `401`, the manifest schema, password success/failure (confirming a wrong password returns `200`) and directory snapshot scope validation:

```bash
# Terminal 1: start the plugin
PLUGIN_ID=customer-sso PLUGIN_SHARED_SECRET="0123456789abcdef0123456789abcdef" npm start

# Terminal 2: run the contract self-test
npx ontomato-identity-plugin check \
  --url http://127.0.0.1:8090 \
  --plugin-id customer-sso \
  --secret "0123456789abcdef0123456789abcdef" \
  --username testuser \
  --password correct-pass \
  --bad-password wrong-pass \
  --domain-ids domain-1
```

Build the image only after every item prints `[PASS]` and the exit code is `0`.

---

## 5. Standard `Dockerfile` example

Inject `NPM_REGISTRY_TOKEN` with a Docker BuildKit secret so the token never remains in an image layer:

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

Build and push example (GHCR shown):

```bash
docker build \
  --secret id=npm_registry_token,env=NPM_REGISTRY_TOKEN \
  -t ghcr.io/your-org/ontomato-plugin-customer-sso:1.0.0 .
docker push ghcr.io/your-org/ontomato-plugin-customer-sso:1.0.0
```

> To run `.ts` source directly on Node 24, use `CMD ["node", "src/index.ts"]` (with erasable TypeScript syntax), or compile to `dist/` with `tsc` as usual.

---

## 6. Deployment integration and go-live acceptance

1. **Add the orchestration fragment `docker-compose.plugins.yml`** (see `deploy/docker-compose.plugins.example.yml` in the repository):
   - attach the plugin containers to `data-agent-network` and **do not configure `ports:`** (expose no host port);
   - append `:docker-compose.plugins.yml` to `COMPOSE_FILE` in the deployment directory's `.env`, for example:
     `COMPOSE_FILE=docker-compose.yml:docker-compose.plugins.yml`
   - write secrets centrally into `.env` (such as `CAS_PLUGIN_SHARED_SECRET`), and have both the orchestration and `identity-plugins.yaml` reference them as `${...}`.
2. **Register `./backend_data/identity-plugins.yaml`** (see `deploy/identity-plugins.example.yaml` in the repository):
   - configure `id`, `enabled: true`, `baseUrl` (such as `http://identity-plugin-cas:8091`), `sharedSecret: "${...}"`, `allowedCapabilities`, `authPolicy` and `directoryPolicy`.
   - before directory sync takes effect, **first confirm that every target domain has a domain root organization** (domains newly created in 5.0 have no root organization by default).
3. **Start and verify**:
   ```bash
   docker compose up -d
   ```
   - sign in to the super administrator console with a domain-free `superAdmin` → the **Identity Plugins** group on the left, and check that the plugin status is `READY`;
   - for a directory plugin, first click **Preview Sync** or **Sync Now** (the dialog first shows the preview plan; confirm the per-domain counts, the `orgsWithoutRoleGrants` role grant notice and the skipped items before confirming execution);
   - verify that ordinary employees can sign in normally, and that the built-in `superAdmin` and domain built-in administrators still use local passwords only.
