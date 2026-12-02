# Ontomato 5.0 Identity Authentication and Roster Synchronization Plugin Contract (v1)

This document defines the single stable contract (`contractVersion: "v1"`) between Ontomato 5.0 Enterprise and out-of-process HTTP identity plugins. Any standalone container that follows this contract — in any language; the officially maintained Node.js/TypeScript shared package is `@ontomato/identity-plugin-sdk` — can integrate with the platform and provide **password authentication (`password`)**, **external single sign-on redirect login (`redirect`)** and **organization/roster directory synchronization (`directory`)**, without modifying product source code or packaging a customized product image.

---

## 1. Runtime model and interface reachability

A plugin is just another ordinary container in the deployment orchestration. It sits on the internal `ontoplato-network` alongside OntoPlato product services (`data-engine`, `gateway`, and so on) and **opens no new host port** to the outside. In `./backend_data/identity-plugins.yaml` (container path `/deploy/identity-plugins.yaml`), the deployer registers each plugin's ID, internal address, per-plugin secret and authorization policy.

| Interface | Call direction | Reachability | Authentication and protection |
| --- | --- | --- | --- |
| `GET /v1/manifest` | Platform Java → plugin | Internal `ontoplato-network` only | Platform HMAC-SHA256 signature; the plugin verifies the signature, plus a 300s time window and nonce replay protection |
| `POST /v1/auth/password` | Platform Java → plugin | Internal `ontoplato-network` only | Platform HMAC-SHA256 signature; the password is forwarded only when the local credential check fails and the account is not a built-in administrator, and neither side may log it |
| `POST /v1/directory/snapshot` | Platform Java → plugin | Internal `ontoplato-network` only | Platform HMAC-SHA256 signature; **must always be read-only** and never receives a `mode` parameter |
| `POST /internal/identity-plugins/{pluginId}/assertions` | Plugin → platform Java | Internal `ontoplato-network` only (the gateway returns `404` for `/internal/*` from the public network) | Per-plugin secret HMAC-SHA256 signature + 300s time window + per-plugin bucketed nonce replay protection; built-in accounts hard-blocked; validates that `redirect` is an in-site relative path only |
| `GET/POST ${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}/*` | Browser → gateway Nginx → plugin `/v1/redirect/*` | Publicly reachable through the product's existing external entry point, with no extra port | The gateway's `auth_request` calls Java `/internal/identity-plugins/route` to arbitrate (returns only `204`/`403`); the path is hard-locked to `/v1/redirect/*`; strips `X-Ontomato-*` / `tk` / `x-api-key`; `proxy_cookie_path` confines plugin cookies to `${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}/` |
| `GET /sso/providers` | Browser → platform Java | Public (no authentication, `Cache-Control: no-store`) | Returns only `hasPasswordPlugin` and the display metadata of ready redirect plugins; never contains secrets or internal addresses |
| `GET/POST /platform/identity-plugins/**` | Super administrator console → platform Java | Reachable through the management interface | Domain-free `superAdmin` only; no secrets echoed; directory syncs are mutually exclusive per plugin within the process to prevent re-entry |

---

## 2. Bidirectional HMAC-SHA256 signature specification

Platform → Plugin and Plugin → Platform use exactly the same request headers and signature algorithm:

- **Required headers**:
  - `X-Ontomato-Contract-Version: v1`
  - `X-Ontomato-Plugin-Id: <pluginId>` (regex `^[a-z0-9][a-z0-9-]{0,31}$`)
  - `X-Ontomato-Timestamp: <unix_epoch_seconds>` (skew from the server clock ≤ 300 seconds)
  - `X-Ontomato-Nonce: <8–128 character random value>` (prevents replay within a 300-second window)
  - `X-Ontomato-Signature: v1=<lowercase_hex(HMAC-SHA256(sharedSecret, canonical))>`
- **Secret requirements**: configure an independent `sharedSecret` for each enabled plugin, at least **32 bytes** long in UTF-8.
- **Canonical signature string (`canonical`)**:
  ```text
  {HTTP_METHOD}\n{PATH_AND_QUERY}\n{PLUGIN_ID}\n{TIMESTAMP}\n{NONCE}\n{LOWERCASE_HEX_SHA256(RAW_BODY_BYTES)}
  ```
  - The digest of an empty request body (such as `GET /v1/manifest`) is always `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`.
  - Signature comparison must use a constant-time comparison.

---

## 3. Versioning, error body and status codes

- **Versioning**: the path prefix `/v1/...`, the request header `X-Ontomato-Contract-Version: v1` and the JSON top-level `"contractVersion": "v1"` agree in all three places. The major version of `@ontomato/identity-plugin-sdk` follows the contract (contract `v1` corresponds to package `1.x`). Within `v1`, both sides ignore unknown optional fields; an incompatible plugin is marked `INCOMPATIBLE` automatically and disabled in a degraded state, without affecting local login.
- **Unified non-2xx error body**:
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
- **Status code semantics**:
  - `200 OK`: the protocol exchange and business execution completed (**a wrong user password must return `200 OK` with `"authenticated": false`**, never `401`);
  - `400 Bad Request`: `INVALID_REQUEST` (such as invalid JSON, or a `redirect` that is not an in-site relative path);
  - `401 Unauthorized`: `AUTH_SIGNATURE_INVALID` / `AUTH_TIMESTAMP_SKEW` / `AUTH_NONCE_REPLAYED`;
  - `403 Forbidden`: `CAPABILITY_DISABLED` / `ACCOUNT_NOT_FOUND` / `ACCOUNT_DISABLED` / `BUILTIN_ACCOUNT_FORBIDDEN` / `NO_AVAILABLE_DOMAIN` / `DOMAIN_NOT_AUTHORIZED`;
  - `404 Not Found`: `PLUGIN_NOT_FOUND`;
  - `409 Conflict`: `SYNC_ALREADY_RUNNING`;
  - `422 Unprocessable Entity`: `SOURCE_VALIDATION_FAILED` (the external data source or the snapshot failed validation; the platform aborts immediately with zero local changes);
  - `502 / 503 / 504`: `UPSTREAM_UNAVAILABLE` / `PLUGIN_MISCONFIGURED` / `INTERNAL_ERROR`.

---

## 4. The four contract endpoints

### 4.1 Self-description endpoint `GET /v1/manifest`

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

- `id` must match the `id` registered in `identity-plugins.yaml` exactly;
- `icon` allows only `type="builtin"` (whitelist `shield | key | building | globe | lock | users`) or `type="dataUrl"` (only `data:image/(png|jpeg|webp);base64,` and ≤ 32 KB; SVG/HTML are forbidden);
- `redirect.entryPath` must start with `/` and contain no `..`, `?`, `#` or `//`;
- `directory` does not declare `supportsPreview` (preview is a read-only planning capability on the platform side).

### 4.2 Password verification `POST /v1/auth/password`

- v1 allows at most **one** plugin with the `password` capability to be enabled (registering more than one fails fast at startup).
- The login page form is unchanged: platform Java verifies the local password first; this endpoint is forwarded only when local verification fails and the account is neither `superAdmin` nor a built-in administrator of any domain (`is_admin = 1`).
- Request:
  ```json
  {
    "contractVersion": "v1",
    "requestId": "req-...",
    "username": "zhangsan",
    "password": "user-password",
    "clientContext": { "ip": "10.0.0.12", "userAgent": "...", "locale": "zh-CN" }
  }
  ```
- Success response (`200 OK`):
  ```json
  {
    "contractVersion": "v1",
    "authenticated": true,
    "identity": {
      "loginCode": "zhangsan",
      "userName": "Zhang San",
      "email": "zhangsan@example.com",
      "mobileNumber": null,
      "imsAddress": null,
      "notes": null
    }
  }
  ```
- Invalid credential response (`200 OK`):
  ```json
  {
    "contractVersion": "v1",
    "authenticated": false,
    "errorCode": "INVALID_CREDENTIALS",
    "message": "Invalid username or password"
  }
  ```

### 4.3 Redirect login (`/v1/redirect/*` + `POST /internal/identity-plugins/{pluginId}/assertions`)

1. The browser visits `${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}{entryPath}` (optionally with `?redirect=/#/workspace`); the gateway forwards the request to the plugin's `/v1/redirect{entryPath}` and passes through `X-Forwarded-Proto`, `X-Forwarded-Host` and `X-Forwarded-Prefix`.
2. The plugin redirects the browser (302) to the external IdP (CAS / OIDC / OAuth2 / SAML / WeCom, etc.), and the IdP calls back to `${PUBLIC_BASE_PATH}/identity-plugins/{pluginId}/callback` once verification is complete.
3. After the plugin's server has validated the ticket with the external IdP and obtained a trusted identity, it calls the platform's internal endpoint `POST http://data-engine:18087/internal/identity-plugins/{pluginId}/assertions` (carrying the bidirectional HMAC signature):
   ```json
   {
     "contractVersion": "v1",
     "requestId": "req-...",
     "identity": { "loginCode": "20240001", "userName": "Zhang San", "email": null, "mobileNumber": null, "imsAddress": null, "notes": null },
     "domainHint": null,
     "redirect": "/#/workspace"
   }
   ```
4. After validation succeeds, the platform returns `200 OK`:
   ```json
   {
     "contractVersion": "v1",
     "status": "ticket_issued",
     "ticket": "8f0e2c...",
     "callbackUrl": "/#/auth/callback?ticket=8f0e2c...&redirect=%2F%23%2Fworkspace",
     "expiresInSeconds": 300
   }
   ```
   For both single-domain and multi-domain users, the plugin redirects (`302 Found`) straight to `callbackUrl` (on business rejection the platform returns `403` with `errorCallbackUrl`, and the plugin likewise issues a direct 302). The frontend `AuthCallbackPage` uniformly completes the ticket exchange, multi-domain selection and removal of the ticket from the URL.
5. **Frontend same-origin constraint**: because `/identity-plugins/{pluginId}/*` is same-origin with the product, the plugin should return only `302` redirects or a minimal static transition page on that path.

### 4.4 Directory snapshot `POST /v1/directory/snapshot`

- Request (**no `mode` parameter**):
  ```json
  {
    "contractVersion": "v1",
    "requestId": "run-...",
    "targetDomainIds": ["domain-a", "domain-b"]
  }
  ```
- Response (`200 OK`; a single run should stay within ≤ 10,000 members and a response body ≤ 20 MB):
  ```json
  {
    "contractVersion": "v1",
    "snapshotId": "snap-20261201T093000Z",
    "generatedAt": "2026-12-01T09:30:00Z",
    "domains": [
      {
        "domainId": "domain-a",
        "managedScope": {
          "rootOrgPaths": [["Full Edition"], ["College Edition"]],
          "managedAttributeKeys": ["college"],
          "absencePolicy": "revoke_domain"
        },
        "organizations": [
          { "path": ["Full Edition"] },
          { "path": ["College Edition", "School of Computer Science"] }
        ],
        "members": [
          {
            "loginCode": "20240001",
            "profile": { "userName": "Zhang San", "email": null, "mobileNumber": null, "imsAddress": null, "notes": null },
            "orgPaths": [["College Edition", "School of Computer Science"]],
            "attributes": { "college": ["School of Computer Science"] }
          }
        ],
        "skipped": [{ "who": "Li Si", "reason": "no unique loginCode" }]
      }
    ],
    "globalDepartures": [
      { "matchBy": "loginCode", "loginCode": "old_uid" },
      { "matchBy": "userName", "userName": "Departed Employee" }
    ],
    "skipped": []
  }
  ```
- **Unified reconciliation and locking rules**:
  - `managedScope.rootOrgPaths` is a required non-empty array: `[[]]` means the entire domain organization tree is managed; `[["Full Edition"], ["College Edition"]]` means only the listed subtrees are managed. Every `organizations[].path` and `members[].orgPaths` must fall inside the covered range.
  - `members[]` always uses the required `loginCode`; when `orgPaths` is omitted (`null`) the member only joins the domain without changing existing organization relationships, and passing `[]` clears unlocked relationships within the managed range.
  - Locked relationships (`locked=1`) are **always retained**; unlocked relationships inside the managed range follow the snapshot; manual organization relationships outside the managed range are **never touched**.
  - `absencePolicy="revoke_domain"` takes effect only when the platform's `directoryPolicy.allowDomainMembershipRevoke=true`: if an absent member still has manual organization relationships outside the range, only the unlocked relationships inside the range are removed and `managedAttributeKeys` is cleared, **keeping the domain membership and the out-of-range organizations**; if a locked relationship exists inside the range, the domain membership and the locked relationship are likewise retained; the member leaves the domain only when there is no lock inside the range and no organization relationship outside it.
  - The platform **never creates a missing domain root organization automatically** (a missing root makes that domain fail and roll back) and **never clears direct roles of the domain**; for a target organization not yet covered by a direct or ancestor `subtree` role grant, it reports a non-blocking notice in `orgsWithoutRoleGrants` in the sync report.
  - `globalDepartures[]` takes effect only when the platform's `directoryPolicy.allowGlobalAccountDelete=true`, and is the only place where `matchBy: "userName"` is allowed (a global account is deleted only on exactly one strict match among non-built-in accounts in the target domain; multiple matches are recorded in `skipped`).

---

## 5. Security boundary (the worst a single compromised plugin can and cannot do)

- **Worst case**: if a plugin with the `redirect`/`password` capability is compromised or its secret leaks, the attacker can, from the internal network, forge authentication as that plugin and exchange it for a one-time login ticket for **an ordinary account already in use** within that plugin's `allowedDomains` (if the attacker also controls the redirect response, they can serve malicious pages to visitors at `/identity-plugins/{id}/*`).
- **Absolutely cannot**:
  1. Take over `superAdmin` or any domain's built-in administrator (`is_admin = 1`): the platform accepts local passwords only and never sends their credentials to a plugin;
  2. Reach `/internal/identity-plugins/*/assertions` directly from the public network (the gateway returns `404` externally and `data-engine` has no host port);
  3. Exceed their capability or impersonate another plugin (each plugin has its own secret; a password-only or directory-only plugin gets `403` from the assertion endpoint);
  4. Step outside `allowedDomains` or `targetDomainIds`, resurrect a disabled or deleted account, overwrite an existing account's password or profile, or grant or steal roles directly;
  5. Use directory sync to break manually locked relationships, or a failure of the external data source to wipe local grants (an upstream or validation failure aborts with zero changes; global account deletion and absence-based domain revocation are off by default);
  6. Pollute the product root path or other plugins through cookies (the gateway's `proxy_cookie_path` isolates them).

---

## 6. Known limitations

1. **A one-time login ticket is not bound to the browser context that initiated it**: anyone holding an unconsumed callback link (including the `ticket`) can complete the login for that ticket in another browser; this is a boundary of the existing ticket mechanism, where a ticket is valid for 300 seconds and destroyed after a single use.
2. **Directory snapshot v1 returns the whole snapshot without pagination**: keep a single snapshot within **≤ 10,000 members and a response body ≤ 20 MB** (timeouts can be adjusted via `timeoutsMs.directory`).
