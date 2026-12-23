# Identity plugin development and installation

Read this page to integrate OntoPlato with external username/password authentication (such as LDAP), redirect-based single sign-on (such as CAS, OIDC, OAuth2, or WeCom), or organization and roster directory synchronization, or to develop and package custom identity plugins.

## What an identity plugin is

OntoPlato ships with built-in local account sign-in. When you need to connect to an existing enterprise identity source or employee directory, an **identity plugin** can extend the platform with one or more of three capabilities—without modifying product source code or running a separate plugin container:

- **Password authentication (`password`)**: when a user submits credentials on the OntoPlato sign-in page, local verification fails, and the account is not a built-in administrator, the platform delegates password verification to the external identity source.
- **Redirect sign-in (`redirect`)**: a user clicks a sign-in button on the login page or arrives from an external portal, authenticates at the external identity provider, and returns to OntoPlato.
- **Directory synchronization (`directory`)**: reads an organization, member, and attribute snapshot from an external system on a schedule or on demand from the Super Admin Console, and hands it to the platform for preview and reconciliation.

Identity plugins are installed as **Java JARs** in the deployment directory and loaded by the data engine (`data-engine`) at startup via standard Java SPI, sharing the same directory scanning, API version verification, and isolated classloader mechanism as data adapter plugins.

Two official identity plugins—standard LDAP (`ontoplato:identity-plugin:standard-ldap`) and general WeCom self-built app (`ontoplato:identity-plugin:wecom`, supporting web login, WeCom in-app WebView seamless login, and full department/member synchronization)—each bundle an `identity-plugins.example.yaml` placeholder template and are formally published under official publisher `ontoplato` in the public plugin market; ordinary deployments obtain and install them directly from **Super Admin Console → Market** without compiling from source. The public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) remains the official plugin source repository and reference examples for developing custom identity plugins.

---

## Installation and runtime

> **Installing a JAR is equivalent to allowing it to run with the permissions of the data engine process.**
>
> Classloaders isolate plugin dependencies; deployers should install only artifacts from trusted sources.

### 1. Install and uninstall from the market

For running 5.0 instances, a domainless `superAdmin` should install identity plugins from **Super Admin Console → Market** by browsing the public market source (official publisher `ontoplato`, publishing `standard-ldap`, `wecom`, etc.) or site-configured private sources online—or by downloading an offline package / offline bundle ZIP for the target platform version first and uploading it on an offline site via **Install from file**, instead of placing the directory by hand; for making market packages, see [Make and submit market packages](../capabilities/market-packages.md). The market manages only the plugin directory: `identity-plugins.yaml` and `.env` are still maintained by hand as described in Step 3, and every step takes effect only after `data-engine` restarts, so installing and later uninstalling takes three restarts (or recreations) of `data-engine`: after registering, after disabling, and after uninstalling.

**Install**:

1. Installation writes the plugin files to `backend_data/identity-plugins/<plugin-id>/` together with `ontoplato-market.json`, the package's unified manifest. The market recognizes the directory as an installed market package by this file, so do not delete or edit it.
2. Adapt the registration example shown on the page (official packages bundle `identity-plugins.example.yaml`) to the site and add it to `backend_data/identity-plugins.yaml`. Set each `${UPPERCASE_NAME}` in it in the deployment directory's `.env`; do not write the values into `identity-plugins.yaml`. `data-engine` expands the whole registry file at startup and cannot start when any referenced variable is unset or empty; for a test installation without real credentials yet, give these variables placeholder values such as `change-me` in `.env`, and verify the actual effect, such as sign-in or sync, after switching to real credentials.
3. If `.env` changed, run `docker compose up -d --force-recreate data-engine`; if only the registry file changed, run `docker compose restart data-engine`. Then check the status on the Identity Plugins page.

**Uninstall**: Uninstall from **Super Admin Console → Market → Installed**. Before uninstalling, the platform checks both the running `data-engine` and the current `identity-plugins.yaml` on disk: it refuses, asking you to disable the plugin first, when the plugin is loaded and enabled in the running `data-engine` or its entry in the registry file is still enabled (an entry without `enabled` counts as enabled).

1. In `identity-plugins.yaml`, set the plugin's entry to `enabled: false` or remove the entry. Any `${VARIABLE}` referenced by an entry you keep still needs a value in `.env`.
2. Run `docker compose restart data-engine`; the Identity Plugins page shows the plugin as `DISABLED` (set to `enabled: false`) or `UNCONFIGURED` (entry removed).
3. Uninstall it in the market. Uninstalling deletes only `backend_data/identity-plugins/<plugin-id>/` and leaves `identity-plugins.yaml` and `.env` unchanged.
4. Run `docker compose restart data-engine` once more to unload the plugin. If you kept an `enabled: false` entry, the plugin shows as `MISSING` after the restart; when you no longer need it, remove that entry together with any `.env` variables used only by it.

### 2. Pre-startup offline and manual directory placement

On startup, the data engine (`data-engine`) scans `identity-plugins/` under its working directory (host path `backend_data/identity-plugins/`, mounted at `/deploy/identity-plugins/` inside the container).

**Each plugin owns its own subdirectory, and the subdirectory name is the plugin ID** (must match `[a-z0-9][a-z0-9-]{1,62}`: 2–63 lowercase letters, digits, or hyphens, starting with a letter or digit). Place the main plugin JAR together with any private third-party dependency JARs inside that subdirectory:

```text
backend_data/
├── identity-plugins/
│   └── <plugin-id>/
│       ├── ontoplato-market.json  # Unified market manifest (preserved when installed or staged from the market)
│       ├── <plugin>.jar           # Main plugin JAR (with SPI declaration and API version header)
│       └── <dependency>.jar       # Private runtime dependency JARs, if any
└── identity-plugins.yaml          # Site-wide identity plugin registry
```

- **Pre-startup offline directory placement (for fresh offline deployments or cross-major offline migrations before startup)**: when a plugin must be ready before `data-engine` starts for the first time, extract the corresponding original artifact ZIP downloaded from the market directly into `<deploy-dir>/backend_data/identity-plugins/<plugin-id>/`, **preserving `ontoplato-market.json` and all JAR files inside the package** (the bundled `identity-plugins.example.yaml` can be used directly as a registration reference), then configure `backend_data/identity-plugins.yaml` and `.env` per Step 3 before starting or recreating `data-engine`. On startup, the service loads it automatically, and **Super Admin Console → Market** automatically recognizes it from `ontoplato-market.json` on disk without any extra adoption step.
- When upgrading or replacing a custom plugin version not managed through the market, **replace the entire `<plugin-id>/` subdirectory**; manual directories without `ontoplato-market.json` continue running normally without being listed as market-managed packages.
- Loose JARs placed directly under `backend_data/identity-plugins/` are ignored with a warning log.
- Each plugin subdirectory may declare only one `IdentityPlugin` implementation class.

### 3. Configure the registry file and `.env`

1. Use the `identity-plugins.example.yaml` bundled in the plugin market package (also shown in the UI after market installation) or repository template `deploy/identity-plugins.example.yaml` to create or update `backend_data/identity-plugins.yaml` in your deployment directory, adjusting the plugin entries for your site.
2. Enable the registry path in `.env` and add any credential variables referenced via `${ENV_VAR}`:

```dotenv
ONTOMATO_IDENTITY_PLUGINS_CONFIG=/deploy/identity-plugins.yaml
LDAP_BIND_PASSWORD=change-me
```

- Store credentials in the deployment directory's `.env` file and reference them in the plugin registry as `${ENV_VAR}`. The backend container reads these variables through Compose's `env_file: .env`.
- After installing or replacing JARs or editing `backend_data/identity-plugins.yaml`, restart the data engine:

```bash
docker compose restart data-engine
```

- **After adding or changing environment variables in `.env` (including credentials), recreate the `data-engine` container** so the updated variables take effect (`docker compose restart` does not reload `.env`):

```bash
docker compose up -d --force-recreate data-engine
```

### 4. Verify load status

After startup, inspect the `data-engine` logs or sign in as `superAdmin` and open **Super Admin Console → Identity Plugins**. The page displays only load status, JAR filename, declared/expected API version, effective capabilities, platform policies, directory sync controls, and failure reasons. Site-specific `settings` and credentials stay in the deployment directory and are never echoed in the UI or error messages.

| Status | Meaning |
| --- | --- |
| `READY` | Manifest version matched, initialization succeeded, and effective capabilities are active |
| `DISABLED` | Valid plugin JAR found in the directory, but `enabled: false` in `identity-plugins.yaml` |
| `UNCONFIGURED` | Valid plugin JAR found in the directory, but no matching entry in `identity-plugins.yaml` (or `ONTOMATO_IDENTITY_PLUGINS_CONFIG` is unset) |
| `INCOMPATIBLE` | The plugin JAR's declared API version does not match the data engine's expected version; loading was skipped |
| `FAILED` | Corrupted JAR, missing manifest header or SPI entry, reference to an invisible internal class, or startup initialization timed out / threw an error |
| `MISSING` | The ID is registered in `identity-plugins.yaml`, but no plugin JAR was found under `backend_data/identity-plugins/<id>/` |

The plugin name on this page is the `displayName` returned by the plugin's `describe()` (the plugin ID when `describe()` has not been called); for a plugin installed from the market, the market shows the `title` from the market package manifest, and the two can differ.

---

## Registry file (`identity-plugins.yaml`)

Each deployment maintains one `backend_data/identity-plugins.yaml` listing its registered plugins under `plugins`. Example (keep only the entries you use):

```yaml
plugins:
  - id: standard-ldap
    enabled: true
    order: 10
    allowedCapabilities: [password]
    authPolicy:
      autoProvision: false
      provisionDomainIds: []
      provisionRoleNames: []
      allowedDomains: []
    timeoutsMs:
      create: 5000
      password: 5000
    settings:
      url: ldaps://directory.example.com
      searchBase: dc=example,dc=com
      bindDn: uid=reader,ou=service,dc=example,dc=com
      bindPassword: "${LDAP_BIND_PASSWORD}"

  - id: corp-sso
    enabled: true
    order: 20
    allowedCapabilities: [redirect]
    authPolicy:
      autoProvision: true
      provisionDomainIds: ["domain-a"]
      provisionRoleNames: ["member"]
      allowedDomains: ["domain-a", "domain-b"]
    timeoutsMs:
      create: 5000
      beginLogin: 5000
      completeLogin: 10000
    settings:
      issuerUrl: https://sso.example.com
      clientId: ontoplato-web
      clientSecret: "${SSO_CLIENT_SECRET}"

  - id: corp-directory
    enabled: true
    order: 30
    allowedCapabilities: [directory]
    directoryPolicy:
      cron: "0 0 2 * * *"
      targetDomainIds: ["domain-a"]
      allowDomainMembershipRevoke: false
      allowGlobalAccountDelete: false
    timeoutsMs:
      create: 5000
      directory: 60000
    settings:
      apiBaseUrl: https://hr.example.com/api
      apiToken: "${HR_API_TOKEN}"
```

### Field reference

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `id` | string | Required | Plugin ID; must match the subdirectory name `backend_data/identity-plugins/<id>/`, match `[a-z0-9][a-z0-9-]{1,62}`, and be unique in the file |
| `enabled` | boolean | `true` | Whether the plugin is enabled; when `false`, `describe()`/`create()` are not called and the plugin is reported as `DISABLED` |
| `order` | integer | `0` | Display order for login buttons and the Super Admin list (ascending) |
| `allowedCapabilities` | list of strings | Required when enabled | Capabilities authorized by the deployment: `password`, `redirect`, `directory`. Effective capabilities are the intersection of handlers provided by the plugin instance and this list |
| `timeoutsMs` | object | See below | Per-call platform timeouts in positive milliseconds |
| `authPolicy` | object | All off / empty | Sign-in and first-time provisioning policy enforced solely by the platform (plugins do not decide domains or roles) |
| `directoryPolicy` | object | Manual / empty / off | Directory sync schedule, target domains, and destructive cleanup switches |
| `upstreamCredentialTargets` | list of objects | `[]` | `redirect` only: operator allowlist binding upstream data credentials returned by this plugin to allowed target names, data adapter types, and base URL prefixes |
| `settings` | map | `{}` | Site-specific parameters passed to `IdentityPlugin.create(settings)`; string values support `${ENV_VAR}` substitution |

Hard configuration validation rules:

- **Single password plugin**: at most one enabled plugin across the entire deployment may allow `password`. Enabling two or more causes startup to fail and report the conflicting plugin IDs.
- **Enabled plugins must declare capabilities**: `enabled: true` with an empty `allowedCapabilities` fails startup.
- **Environment variable placeholders**: `${ENV_VAR}` names must match `[A-Z_][A-Z0-9_]*`. A missing or blank referenced variable fails startup. A `${...}` that does not match this pattern (such as the LDAP plugin's `${username}`) is not substituted and reaches the plugin unchanged.
- **Missing directory does not block startup**: if an `id` is listed in YAML without a matching JAR directory, it is recorded as `MISSING` with a warning log while the backend and other plugins continue starting.

### Default timeouts (`timeoutsMs`)

Every field must be a positive integer in milliseconds. The platform enforces the timer itself; when a call exceeds its limit, the platform stops waiting immediately and interrupts the plugin worker thread. Timeout responses differ by entry point as follows:

- **Directory management endpoints**: return HTTP `504` with string `code` `PLUGIN_TIMEOUT` in the response body.
- **Endpoints returned through the generic exception handler (such as password sign-in)**: return HTTP `504` with numeric error code `504`.
- **Browser redirect callback (`/callback`)**: plugin exceptions triggered during callback (including timeouts) are converted into a `302` redirect to the sign-in completion page with the corresponding `errorCode`.

| Field | Default (ms) | Scope |
| --- | --- | --- |
| `create` | `5000` | Shared across startup class initialization, SPI instantiation, `describe()`, and `create()`; also caps `close()` on shutdown |
| `password` | `5000` | Single `verifyPassword` call |
| `beginLogin` | `5000` | Single `beginLogin` call |
| `completeLogin` | `10000` | Single `completeLogin` call |
| `directory` | `60000` | Single `readDirectory` call |

### Sign-in and provisioning policy (`authPolicy`)

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `autoProvision` | boolean | `false` | Whether to create a passwordless local account on first successful external sign-in when `loginCode` does not yet exist locally |
| `provisionDomainIds` | list of strings | `[]` | Initial domain IDs assigned only on first-time auto-provisioning (never replayed on subsequent sign-ins) |
| `provisionRoleNames` | list of strings | `[]` | Initial role names granted in the initial domains only on first-time auto-provisioning (never replayed) |
| `allowedDomains` | list of strings | `[]` | Restricts which domains this plugin may sign into; when empty, all of the account's active domain memberships are eligible |

Platform invariants: `superAdmin` and built-in domain administrators always authenticate locally—their passwords are never sent to external plugins and external plugins cannot sign them in. Existing active accounts are reused without overwriting profile fields or roles. Disabled or deleted accounts are always rejected.

### Directory sync policy (`directoryPolicy`)

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `cron` | string | `"-"` | Spring Cron expression (for example `"0 0 2 * * *"`); `"-"` or blank disables scheduled runs (manual runs still work) |
| `targetDomainIds` | list of strings | `[]` | Target domain IDs this plugin is allowed to synchronize; sync is unavailable when empty |
| `allowDomainMembershipRevoke` | boolean | `false` | Allows `REVOKE_DOMAIN` in a snapshot to revoke domain membership for absent members |
| `allowGlobalAccountDelete` | boolean | `false` | Allows `globalDepartures` in a snapshot to delete global accounts |

### Trusted upstream credential targets (`upstreamCredentialTargets`)

When redirect SSO also obtains an upstream user credential for a trusted external data adapter (such as a partner ontology API token), the deployer must declare the trusted target binding in `identity-plugins.yaml`:

```yaml
  - id: partner-sso
    enabled: true
    order: 20
    allowedCapabilities: [redirect]
    upstreamCredentialTargets:
      - target: partner-ontology
        adapterTypes: ["partner-api"]
        allowedBaseUrls:
          - "https://ontology.partner.example/api/v1"
```

| Field | Type | Description |
| --- | --- | --- |
| `target` | string | Target identifier matching both the plugin's `UpstreamCredential.target()` and the data adapter's `UpstreamCredentialRequest.target()` (unique per plugin) |
| `adapterTypes` | list of strings | Data adapter types (`DataAdapterProvider.type()`) authorized to receive this credential |
| `allowedBaseUrls` | list of strings | Allowed upstream base URL prefixes (`http`/`https` only; no `userinfo`, query, fragment, or `..` segments), matched by exact scheme, host, port, and path-segment prefix so datasource editors cannot redirect a URL to steal login tokens |

Security and lifecycle guarantees:

- Only when `target`, the concrete leaf `adapterType`, and the leaf adapter's actual `destination` URI all match `upstreamCredentialTargets` does the platform pass **that single credential** to that leaf adapter; unrelated adapters after multi-source or Episteme routing receive none.
- Upstream credentials live strictly in `data-engine` JVM memory and are **never** written to `LoginTicketStore`, `SaSession`, PostgreSQL, or signed `QueryGrant` tokens. Pending credentials transfer atomically across multi-domain selection tickets (without extending upstream expiry) and are cleared on non-redemption, expiry, logout, or `data-engine` restart. After a restart, local login may remain active while reads requiring an external user credential fail explicitly and prompt SSO re-authentication—never clearing the local session or silently falling back to a service credential.

---

## Redirect sign-in paths and callback origin

Redirect authentication is served directly by the data engine through the gateway's standard `/api/data-query` forwarding—no plugin-specific Nginx routing is needed. Let `P` be the site's `PUBLIC_BASE_PATH` (empty if unset):

| Endpoint | Method and path | Purpose |
| --- | --- | --- |
| Initiate sign-in | `GET P/api/data-query/sso/identity-plugins/<id>/login` | Used by both the login page button and external portals. Optional `?redirect=<site-relative path>` (for example `/#/workspace`; must start with `/`, not `//`, contain no `\` or control characters, and be ≤ 2048 characters) |
| External callback | `GET P/api/data-query/sso/identity-plugins/<id>/callback` | Fixed callback path registered with the external IdP (GET callbacks only in the current release) |
| Public provider list | `GET P/api/data-query/sso/providers` | Returns display names, button labels, icons, and fixed `/login` URLs of ready redirect plugins for the login page |

### How the callback URL is determined

Redirect authentication uses the site's public origin, with `PUBLIC_BASE_PATH` appended before `/api/data-query/sso/identity-plugins/<id>/callback`:

1. **`ONTOMATO_PUBLIC_ORIGIN` takes precedence**: when `.env` sets `ONTOMATO_PUBLIC_ORIGIN` (scheme, host, and optional port only—no path, query, or fragment, e.g. `https://platform.example.com` or `https://platform.example.com:8443`), the platform uses it directly and appends `PUBLIC_BASE_PATH` separately.
2. **Otherwise trust only the trusted gateway**: when `ONTOMATO_PUBLIC_ORIGIN` is unset, the data engine accepts `X-Forwarded-Proto` and `X-Forwarded-Host` only from the directly connected trusted gateway peer. Default Docker Compose resolves this peer via `ONTOMATO_TRUSTED_GATEWAY` (default `gateway`). In custom topologies without `ONTOMATO_PUBLIC_ORIGIN`, set `ONTOMATO_TRUSTED_GATEWAY` to the actual trusted gateway hostname or address.
3. **Reject untrusted origins**: if neither `ONTOMATO_PUBLIC_ORIGIN` is configured nor the request arrives from the trusted gateway with valid forwarding headers, the platform rejects login initiation with HTTP `400`.

### Redirect flow

1. The browser visits `/login`. The platform validates the optional `redirect` path, generates a browser-bound token and a public `flowId`, and calls `beginLogin`.
2. The platform stores the in-memory initiation context (plugin ID, browser token, `flowId`, `flowParameter`, return path, and the plugin's `protocolState`; valid for 10 minutes, single-use, cleared on restart), sets cookie `ontomato_identity_flow` (`Path` scoped strictly to that plugin's full `/callback` path, `HttpOnly`, `SameSite=Lax`, plus `Secure` over HTTPS), and redirects (`302`) to `authorizationUri`.
3. After authenticating the user, the external IdP redirects back to `/callback`. The platform checks the cookie, the plugin ID in the path, and the `flowId` query parameter; any mismatch, expiration, or replay immediately returns a `302` redirect to the sign-in completion page (`P/#/auth/callback?errorCode=INVALID_LOGIN_FLOW`) without invoking the plugin.
4. Once matched, the platform atomically consumes the flow context and passes the callback query parameters and `protocolState` to `completeLogin`.
5. When the plugin verifies the protocol response and returns an identity, the platform intersects the account's active domain memberships with `allowedDomains`, issues a one-time login or domain-selection ticket (300-second lifetime, single-use, cleared on restart), clears the flow cookie, and returns a `302` redirect to `P/#/auth/callback` to finish sign-in; if authentication is rejected or the plugin throws `IdentityPluginException` (including timeout), the platform likewise returns a `302` redirect with `errorCode` to display the error on the completion page.

### Domain verification files (`WW_verify_*.txt`)

Providers such as WeCom require hosting a plain-text ownership verification file at the site root (`https://<host>/WW_verify_<token>.txt`).

- **When OntoPlato's `gateway` serves the site directly**: mount the directory containing `WW_verify_*.txt` read-only at `/etc/nginx/site-verify` (for example via a `docker-compose.override.yml` volume `- ./gateway_verify:/etc/nginx/site-verify:ro`) and recreate `gateway`. The gateway serves only `^/WW_verify_[A-Za-z0-9_-]+\.txt$` at the site root as `text/plain` (`X-Content-Type-Options: nosniff`) regardless of `PUBLIC_BASE_PATH`, and returns `404` when absent.
- **When an outer reverse proxy / Ingress terminates HTTPS**: serve `WW_verify_*.txt` directly at the outer proxy root, or forward `GET /WW_verify_*.txt` to OntoPlato's `gateway`.

---

## Plugin development guide (Java SPI)

When an Agent develops, builds, and installs an identity plugin, read the `ontoplato-identity-plugin-builder` skill: `skills/en/ontoplato-identity-plugin-builder/SKILL.md` in the OntoPlato source repository, or `ontoplato-identity-plugin-builder/SKILL.md` at the root of a downloaded external Agent skill bundle.

### 1. Manifest header, API version, and SPI declaration

Identity plugins match the data engine by **identity plugin API version** (`io.ontomato.dataengine.identity.spi.IdentityPluginApi.VERSION`, currently **`1`**) rather than individual product patch releases:

1. **JAR manifest header**: `META-INF/MANIFEST.MF` in the main plugin JAR must declare:

   ```text
   OntoPlato-Identity-Api-Version: 1
   ```

2. **Java SPI file**: include this service file in the main plugin JAR:

   ```text
   META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin
   ```

   List the fully qualified implementation class name (exactly **one** provider per plugin subdirectory; the class must have a `public` no-argument constructor).

3. **Pre-load version check**: the data engine reads the manifest **before loading any plugin bytecode**. Missing headers, mismatched versions, unreadable archives, or missing SPI declarations cause the subdirectory to be skipped with the directory name, JAR name, declared version, expected version, and reason reported in logs and the Super Admin Console—without blocking backend startup.

Verify compatibility between a plugin JAR and a data engine image:

```bash
# Check the API version declared by the plugin JAR
unzip -p <plugin>.jar META-INF/MANIFEST.MF | grep -E 'OntoPlato-Identity-Api-Version|Implementation-Version'

# Check the API version expected by the data engine image
docker inspect --format '{{ index .Config.Labels "io.ontomato.identity-api-version" }}' <data-engine-image>
```

### 2. Classloader isolation boundary

For each plugin subdirectory that passes the API version check, the data engine creates an isolated classloader that **exposes only the JDK standard library and the `io.ontomato.dataengine.identity.spi` package**. Data engine internal services, DAOs, Spring beans, and the third-party libraries the engine bundles (including `org.slf4j`) are all invisible. These classes reach the plugin project transitively through the `provided` `data-engine-core` dependency, so compilation succeeds, but executing a reference throws `NoClassDefFoundError`: during class initialization, `describe()`, or `create()` the plugin is marked `FAILED`; during a handler call that call fails. Place all of the plugin's own third-party dependencies (such as LDAP clients, HTTP clients, JSON libraries, or logging libraries) as regular JARs inside the same plugin subdirectory. The platform runs plugin calls on threads whose context classloader is the plugin classloader.

### 3. Public SPI and the three handlers

The entire public SPI lives in `io.ontomato.dataengine.identity.spi` inside `packages/data-engine-core` and depends only on JDK 21 (compile against `io.ontomato:data-engine-core` with `<scope>provided</scope>`).

#### Entry point and lifecycle: `IdentityPlugin` and `IdentityPlugin.Instance`

```java
package io.ontomato.dataengine.identity.spi;

public interface IdentityPlugin {
    Description describe();
    Instance create(Map<String, Object> settings) throws Exception;

    interface Instance extends AutoCloseable {
        default Optional<PasswordHandler> password() { return Optional.empty(); }
        default Optional<RedirectHandler> redirect() { return Optional.empty(); }
        default Optional<DirectoryHandler> directory() { return Optional.empty(); }

        @Override
        void close() throws Exception;
    }
}
```

- **`describe()`**: called once at startup for an enabled plugin. Returns `Description(pluginVersion, displayName, icon, buttonLabel, directoryDescription)`.
  - `displayName`, `buttonLabel`, and `directoryDescription` are locale-keyed maps (for example `Map.of("zh-CN", "企业 LDAP", "en", "Corporate LDAP")`).
  - `icon` may be `null`; when non-null, `Icon(type, name, dataUrl)` must use either:
    - `type = "builtin"` with `name` in `shield`, `key`, `building`, `globe`, `lock`, `users`; or
    - `type = "dataUrl"` matching `^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$` with length ≤ `45000`.
- **`create(Map<String, Object> settings)`**: called once at startup for an enabled plugin with the resolved `settings` from `identity-plugins.yaml` (all `${ENV_VAR}` placeholders already expanded). Returns an `Instance` overriding whichever of `password()`, `redirect()`, and `directory()` the plugin supports.

#### Password handler: `PasswordHandler`

```java
@FunctionalInterface
interface PasswordHandler {
    Optional<VerifiedExternalIdentity> verifyPassword(String loginCode, String password) throws Exception;
}
```

- Input: decrypted `loginCode` and plaintext `password`.
- Return value:
  - Authenticated: `Optional.of(new VerifiedExternalIdentity(loginCode, userName, email, mobileNumber, imsAddress, notes))`. `loginCode` is required and identifies the same person across the deployment; the remaining profile fields are used only for first-time auto-provisioning and may be `null`.
  - Invalid credentials or unknown user: `Optional.empty()`.
  - Upstream unreachable, timeout, or protocol error: throw an exception (surfaced as a call error; **never include passwords or configured secrets in exception messages or logs**).

#### Redirect handler: `RedirectHandler`

```java
interface RedirectHandler {
    BeginResult beginLogin(BeginRequest request) throws Exception;
    Optional<RedirectIdentity> completeLogin(CompleteRequest request) throws Exception;
}
```

- **`beginLogin(BeginRequest(callbackUri, flowId, locale, userAgent))`**:
  - Input: the fixed absolute `callbackUri` built by the platform, the initiation `flowId` (32 lowercase hex characters, alphanumeric for OAuth2 `state` compatibility), the browser `locale` tag, and the browser `userAgent` header (empty string if absent, enabling plugins such as WeCom to branch between in-app WebView OAuth2 and system browser login).
  - Return: `BeginResult(authorizationUri, flowParameter, protocolState)`.
    - `authorizationUri`: external IdP URL; must be a valid `http` or `https` URI without `userinfo`.
    - `flowParameter`: required non-blank GET query parameter name that will echo `flowId` on the callback URI (may be carried as a callback query parameter or protocol field).
    - `protocolState`: protocol-specific temporary values stored by the platform until callback (such as protocol `state`, nonce, or PKCE verifier). **Must be non-null with non-null keys and values**—return `Map.of()` when empty.
- **`completeLogin(CompleteRequest(callbackUri, parameters, protocolState))`**:
  - Input: the same `callbackUri`, all GET query parameters from the callback (`Map<String, List<String>>`), and the saved `protocolState`.
  - Return: `Optional.of(new RedirectIdentity(identity, domainHint))` on success, or `Optional.of(new RedirectIdentity(identity, domainHint, List.of(new UpstreamCredential(target, token, expiresAt))))` when the plugin also obtained an upstream API credential for a data adapter (`domainHint` and `expiresAt` may be `null`; the platform still enforces active domain membership and `allowedDomains`, and retains only targets declared in `upstreamCredentialTargets`); return `Optional.empty()` on authentication rejection, or throw on external errors.
  - **Do not repurpose unrelated login tokens**: plugins must obtain the exact API credential accepted by the upstream data service and must not pass OIDC ID tokens, UserInfo `access_token`s, refresh tokens, or CAS service tickets as data API credentials by default.
  - **Minimum host version**: `UpstreamCredential` and the 3-argument `RedirectIdentity` constructor are backwards-compatible additions within `OntoPlato-Identity-Api-Version: 1` (the 2-argument constructor remains valid). Plugins using these additions must declare their required minimum OntoPlato host version rather than relying on `api1` alone.
- **Protocol state and replay protection belong to the plugin**: the platform's flow binding verifies only that the callback belongs to this browser and plugin initiation. **Generating and verifying protocol `state`, nonce, or PKCE verifiers, validating external tickets or authorization codes, and enforcing protocol replay protection are the plugin's responsibility inside `beginLogin` and `completeLogin`.**

#### Directory handler: `DirectoryHandler` and `DirectorySnapshot`

```java
@FunctionalInterface
interface DirectoryHandler {
    DirectorySnapshot readDirectory(Set<String> targetDomainIds) throws Exception;
}
```

- `readDirectory` is **always read-only**. Both preview (`preview`) and execution (`sync`) call the same method; the platform's `DirectorySyncEngine` validates and applies the snapshot. Keep a single snapshot within 10,000 members / 20 MB.
- Returns `DirectorySnapshot(snapshotId, generatedAt, domains, globalDepartures, skipped)`:
  - `domains` (`List<DomainDirectorySnapshot>`): each entry contains `domainId`, `managedScope`, `organizations`, `members`, and `skipped`.
    - `domainId` must belong to `targetDomainIds` and must not repeat.
    - `managedScope` (`ManagedScope(rootOrgPaths, managedAttributeKeys, absencePolicy)`):
      - `rootOrgPaths` is required and non-empty: `List.of(List.of())` manages the entire domain organization tree; concrete paths such as `List.of(List.of("Engineering"), List.of("Product"))` manage only those subtrees.
      - `managedAttributeKeys` declares the row-permission attribute keys owned by this source.
      - `absencePolicy` is `AbsencePolicy.IGNORE` (default) or `AbsencePolicy.REVOKE_DOMAIN` (effective only when `allowDomainMembershipRevoke: true` is also enabled on the platform, and skips locally disabled accounts).
    - `organizations` (`List<SnapshotOrganization(path)>`): organization paths (empty organizations supported); every path must fall under `rootOrgPaths` with no blank segments.
    - `members` (`List<SnapshotMember(loginCode, profile, orgPaths, attributes)>`):
      - `loginCode` is required and unique within the domain;
      - `orgPaths == null` skips membership reconciliation for that member (existing memberships in surviving organizations stay untouched); `orgPaths == List.of()` clears unlocked memberships within managed scope; concrete paths must fall under `rootOrgPaths` (an empty path `List.of()` is allowed only when `rootOrgPaths` includes `List.of()` and assigns the member directly to the domain root organization);
      - every key in `attributes` must be listed in `managedAttributeKeys`.
  - `globalDepartures` (`List<GlobalDeparture(matchBy, loginCode, userName)>`): explicit departures with `DepartureMatchBy.LOGIN_CODE` (default) or `USER_NAME` (effective only when `allowGlobalAccountDelete: true` is enabled; `USER_NAME` deletes only when it uniquely matches one non-built-in account in the target domains and records ambiguous names in `skipped`).
  - `skipped` (`List<PluginSkipped(who, reason)>`): plugin-side skipped records and reasons (such as non-unique identifiers).
- **Platform reconciliation invariants**: directory sync never re-enables locally disabled accounts and never replays initial grants; manually locked memberships (`locked=1`) are preserved while their organization exists; manual memberships and organizations outside `managedScope.rootOrgPaths` are untouched; existing scope anchors (including the domain root) are preserved, while managed organizations below them that disappear from the snapshot are cascade-deleted bottom-up together with their memberships (including locked ones), positions and assignments, organization grants, and external shared-scope references (reported in `organizationsDeleted`); domains missing a root organization (including after a manual deletion of the domain root, which cascades the entire organization tree) fail and roll back per domain until the domain root is recreated; for surviving domain members, direct domain roles are neither granted nor cleared (revoking a member's domain membership under `REVOKE_DOMAIN` removes all domain-scoped relations including direct domain roles); any upstream read or validation failure aborts the run with zero local writes.

### 4. Concurrency, timeouts, and `close()`

- **Thread safety**: handlers on a single `Instance` may be called concurrently by multiple threads; implementations must be thread-safe.
- **Bounded concurrency and isolation**: each plugin runs on its own bounded executor capped at **32 concurrent calls with zero queueing**. Calls beyond the cap fail immediately (`503 PLUGIN_BUSY`) so an external outage cannot exhaust backend threads or block local sign-in.
- **Timeouts and interruption**: every call is bounded by `timeoutsMs`. When a call times out, the platform stops waiting immediately and interrupts the worker thread; plugins should respect `InterruptedException` and thread interruption to cancel underlying I/O promptly.
- **Startup and shutdown**:
  - At startup, class initialization, SPI instantiation, `describe()`, and `create()` share the `timeoutsMs.create` budget. Timing out or throwing marks only that plugin as `FAILED` while the backend continues starting.
  - At shutdown, the platform stops accepting new plugin calls, interrupts in-flight calls, runs `instance.close()` on a dedicated shutdown thread within `timeoutsMs.create`, and closes the plugin classloader. Release all pools, threads, and handles in `close()`.

---

## How to build an identity plugin

Ordinary installations do not need to compile official identity plugins from source (install them directly from **Super Admin Console → Market**). To develop a custom identity plugin or build from source, refer to the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins) (which hosts the source for official standard LDAP `standard-ldap` and WeCom self-built app `wecom`) and follow the same build approach as external data adapters: compile and install the public SPI from a target OntoPlato tag or commit, then build the Java 21 plugin into a self-contained subdirectory.

That repository's `scripts/build-plugin.sh <plugin-project-dir> --product-ref <OntoPlato tag>` also builds a custom plugin project outside the repository, completing the three steps below in one run and producing an offline `.tar.gz` (see that repository's README for usage). When building with it, the plugin `pom.xml` must declare `<artifactId>` and `<version>` explicitly at the project root and set `<finalName>` as in Step 2; the plugin ID comes from the `ontoplato.plugin.id` property and defaults to the project directory name.

### 1. Build and install the public SPI from the target tag

Prerequisites: Java 21+, Git, and OntoPlato's bundled `./mvnw` (no pre-installed global Maven required).

Check out OntoPlato at the target release tag (for example `v5.0.0`) and install `io.ontomato:data-engine-core` into your local Maven repository (to build against a specific commit instead, clone the repository normally and run `git checkout <commit>`):

```bash
git clone --depth 1 --branch v5.0.0 https://github.com/ontomato-ai/OntoPlato.git
cd OntoPlato
./mvnw -B -ntp -pl packages/data-engine-core -am -DskipTests install
```

Note the actual `<revision>` version in that tag's root `pom.xml` (for example `5.0.0` for `v5.0.0`, or `5.1.0-dev` on `develop`) for the next step's plugin `pom.xml`.

The POMs Maven installs into the local repository keep the `${revision}` placeholder, so resolving the plugin project's dependencies fails with `Could not collect dependencies` and `io.ontomato:ontomato:pom:${revision}`. After installing, replace the placeholder in both POMs with the actual version (set `REVISION` to the value noted above; change `M2` if you use a custom local repository):

```bash
REVISION=5.0.0
M2="$HOME/.m2/repository"
for pom in "$M2/io/ontomato/ontomato/$REVISION/ontomato-$REVISION.pom" \
           "$M2/io/ontomato/data-engine-core/$REVISION/data-engine-core-$REVISION.pom"; do
  sed -i.bak "s/\${revision}/$REVISION/g" "$pom" && rm "$pom.bak"
done
```

### 2. Configure the plugin Maven project

In your plugin's `pom.xml`:

- Depend on `io.ontomato:data-engine-core` with `<scope>provided</scope>` (`<ontomato.core.version>` **must match the exact OntoPlato `<revision>` installed to your local Maven repository in Step 1**, or compilation will fail to resolve the dependency).
- Write `OntoPlato-Identity-Api-Version: 1` in `maven-jar-plugin`.
- Use `<finalName>` to name the plugin JAR `<artifactId>-<version>-api<API version>.jar`, matching the official plugins so the API version is visible from the file name.
- Copy `runtime`-scoped third-party dependencies with `maven-dependency-plugin` (`provided` `data-engine-core` is excluded automatically).

Example snippet (filled for `v5.0.0`; if Step 1 installed another tag or branch, change `<ontomato.core.version>` to the matching `<revision>`):

```xml
<properties>
  <maven.compiler.release>21</maven.compiler.release>
  <ontomato.core.version>5.0.0</ontomato.core.version>
  <identity.api.version>1</identity.api.version>
</properties>

<dependencies>
  <dependency>
    <groupId>io.ontomato</groupId>
    <artifactId>data-engine-core</artifactId>
    <version>${ontomato.core.version}</version>
    <scope>provided</scope>
  </dependency>
  <!-- Add the plugin's own runtime dependencies here (e.g. LDAP client, OIDC library) -->
</dependencies>

<build>
  <finalName>${project.artifactId}-${project.version}-api${identity.api.version}</finalName>
  <plugins>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-jar-plugin</artifactId>
      <version>3.4.2</version>
      <configuration>
        <archive>
          <manifestEntries>
            <OntoPlato-Identity-Api-Version>${identity.api.version}</OntoPlato-Identity-Api-Version>
            <Implementation-Version>${project.version}</Implementation-Version>
          </manifestEntries>
        </archive>
      </configuration>
    </plugin>
    <plugin>
      <groupId>org.apache.maven.plugins</groupId>
      <artifactId>maven-dependency-plugin</artifactId>
      <version>3.8.1</version>
      <executions>
        <execution>
          <id>copy-runtime-deps</id>
          <phase>package</phase>
          <goals>
            <goal>copy-dependencies</goal>
          </goals>
          <configuration>
            <includeScope>runtime</includeScope>
            <outputDirectory>${project.build.directory}/plugin-libs</outputDirectory>
          </configuration>
        </execution>
      </executions>
    </plugin>
  </plugins>
</build>
```

Declare your implementation class in `src/main/resources/META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin`:

```text
com.example.ontoplato.ldap.StandardLdapIdentityPlugin
```

### 3. Test, assemble the directory, and verify

1. Run unit tests and package the JAR: if the plugin repository ships its own Maven Wrapper, run inside the plugin directory:

   ```bash
   ./mvnw -B -ntp clean test package
   ```

   If your custom plugin project does not include a Wrapper, invoke the `mvnw` from the OntoPlato checkout in Step 1 directly (the product Wrapper reads its configuration from its own directory, for example when both repositories sit side by side):

   ```bash
   ../OntoPlato/mvnw -B -ntp clean test package
   ```

2. Assemble the main plugin JAR (and `target/plugin-libs/*.jar` when present) into one subdirectory named `<plugin-id>/` (for example `standard-ldap/`). Pure Java bytecode is architecture-independent (`amd64` and `arm64`). When creating a `.tar.gz` archive on macOS, pass `COPYFILE_DISABLE=1` so `._*.jar` AppleDouble metadata files are not included:

   ```bash
   mkdir -p dist/standard-ldap
   cp target/<plugin>.jar dist/standard-ldap/
   if [ -d target/plugin-libs ]; then
     find target/plugin-libs -maxdepth 1 -name '*.jar' -exec cp {} dist/standard-ldap/ \;
   fi
   COPYFILE_DISABLE=1 tar -czf dist/standard-ldap.tar.gz -C dist standard-ldap
   ```

3. Copy `standard-ldap/` into `backend_data/identity-plugins/` in your deployment directory, configure `backend_data/identity-plugins.yaml` and `.env`, run `docker compose up -d --force-recreate data-engine`, verify `READY` status in the startup logs and **Super Admin Console → Identity Plugins**, then verify the actual behavior for each capability: for password and redirect plugins, sign in once from the login page; for directory plugins, click **Preview Sync** on the Identity Plugins page to review the organizations and members planned for creation or deletion, then click **Sync Now** after confirming.

---

## Boundaries and limitations

- **In-process trust boundary**: identity plugins run inside the data engine process; install only trusted JARs.
- **Built-in administrator protection**: `superAdmin` and built-in domain administrators always authenticate locally and cannot be taken over by external plugins.
- **Redirect callback scope**: the current release supports **GET** callbacks to `/callback` only. Flow initiation contexts last 10 minutes, are single-use, and clear on restart; one-time platform login tickets last 300 seconds, are single-use, and clear on restart.
- **No hot reload of deployment configuration**: installing or replacing JARs or editing `identity-plugins.yaml` requires restarting `data-engine`; editing `.env` requires recreating the `data-engine` container. Reading external business-rule files dynamically during `readDirectory` is up to the plugin itself.
