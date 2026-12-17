# Implementation decisions for redirect sign-in and directory sync

Read this page before developing the `redirect` or `directory` capability. Interface fields follow the SPI source; the platform flow and reconciliation rules follow the "Redirect flow" and "Directory handler" sections of the documentation page *Identity plugin development and installation*. This page covers only the decisions to make while implementing. The official `identity/wecom` plugin implements both capabilities and is worth reading alongside.

## Redirect sign-in (`RedirectHandler`)

### What the platform owns and what the plugin owns

- **The platform**: generates `flowId`, binds the callback to the browser and the login attempt through a cookie, checks that the callback's `flowParameter` parameter equals `flowId` exactly, keeps the attempt valid for a limited time and usable only once (see "Redirect flow" in the documentation), then issues the platform sign-in ticket and decides the domain through the provisioning policy.
- **The plugin**: the security of the external protocol itself, including nonce or PKCE checks, server-side verification of the authorization code or ticket, and replay protection. Never accept an identity from a user name in the callback parameters; return an identity only after verifying the authorization code, ticket, or token with the external system on the server side.

### Carrying `flowId` back through the callback

Choose by what the external system echoes back unchanged; the callback URL must also satisfy the external system's matching rules for registered addresses:

- **The external system echoes `state` (OAuth2, OIDC, WeCom)**: use `flowId` directly as the authorization request's `state`, set `flowParameter` to `"state"`, and use the platform's `callbackUri` as `redirect_uri` without extra parameters. `flowId` contains only lowercase letters and digits, which satisfies `state` restrictions that allow only letters and digits.
- **The external system does not echo `state` but keeps query parameters on the callback URL (such as the CAS `service`)**: append `flowId` to the callback URL, for example `callbackUri` plus `?flow=<flowId>`, and set `flowParameter` to `"flow"`. Put the complete URL in `protocolState` and use exactly that value when `completeLogin` validates the ticket with the external system. CAS and similar systems require the `service` at validation to match the one at login character for character, and the external system's service registration must allow query parameters on the callback URL.

### Begin and complete

- **`beginLogin`**: put the temporary values to check at callback time in `protocolState`, such as the OIDC `nonce` and PKCE `code_verifier`. They stay only in the data engine process memory and never pass through the browser. Return `Map.of()` when there are none; never return `null`. Use `locale` to choose the external sign-in page language, and `userAgent` to tell a client's built-in browser (such as WeCom) apart.
- **`completeLogin`**:
  - `parameters` holds every query parameter of the callback. Return `Optional.empty()` when the external system returns an error (such as OAuth2 `error=access_denied`), the authorization code is missing, or a parameter appears more than once.
  - Exchange and verify the authorization code or ticket on the server side. For OIDC, check the `id_token` signature, `iss`, `aud`, validity period, and `nonce`. When JWT signatures need checking, ship a mature library as a runtime dependency with the plugin; never hand-write signature verification.
  - Return `Optional.empty()` when the external account is disabled or outside the application's visible range.
  - `domainHint` may be empty. When given, the platform still decides the domain from the account's active domain memberships and `allowedDomains`.
- The platform accepts external callbacks only as GET. OIDC and similar protocols must use the default query response mode, not `form_post`.

### Testing

Simulate the external system's token and user endpoints with the JDK `HttpServer`, covering: the authorization URL carries `flowId` and the callback URL; a successful callback returns the correct `loginCode`; an external error, invalid authorization code, or mismatched nonce returns empty; an unreachable external system throws, and the exception message contains no `clientSecret`.

## Directory sync (`DirectoryHandler`)

### The snapshot is the desired state

The platform reconciles the snapshot as the complete desired state inside the managed scope: managed organizations missing from the snapshot are deleted in cascade, together with member assignments, positions, appointments, and organization grants. Therefore:

- **Throw if anything is incomplete**: an interrupted page, an unreadable department or member, or inconsistent upstream data must throw; never return partial data. The platform aborts the run when reading or validation fails and leaves local data unchanged.
- **Reconciliation uses name paths**: organizations are identified by their name paths. After an external department is renamed or moved, the platform deletes the old organization and creates a new one, and grants attached to the old organization are deleted with it; warn the user at delivery. Departments with the same name under one parent map to the same path; the plugin should fail instead of merging them.

### Define the managed scope

- `rootOrgPaths` decides which subtrees the plugin manages. `List.of(List.of())` manages the whole domain organization tree, and any manually created organization absent from the snapshot is deleted. When the customer keeps manual organizations, use a separate subtree as the root (such as `List.of(List.of("Corporate directory"))`) and, like the `wecom` plugin, list a non-empty root path itself in `organizations`.
- Return one `DomainDirectorySnapshot` for each domain in `targetDomainIds`, and none outside that set.
- `managedAttributeKeys` lists only the user attribute keys this plugin maintains. Every key in a member's `attributes` must be in it; these attributes drive row permissions based on user attributes.

### Members

- `loginCode` follows the same rule as the password and redirect capabilities and must be unique within a domain.
- `orgPaths` has three forms: `null` skips reconciling that member's organization assignments, an empty list clears their unlocked assignments inside the managed scope, and a list of paths states the desired assignments. Use `null`, not an empty list, when the upstream cannot provide a member's departments.
- Leave externally disabled members out of `members`. Absence is handled by `absencePolicy`; the default `IGNORE` keeps the local account. Use `REVOKE_DOMAIN` only when the user explicitly asks for it and the registry file enables `allowDomainMembershipRevoke`.
- Put into `globalDepartures` only a departure list the upstream states explicitly; never infer departures from "not read this time".
- Record people skipped on purpose (such as duplicate upstream accounts) in `skipped` with a reason instead of dropping them silently.

### Size and time limits

For the recommended snapshot size, see the "Directory handler" section of the documentation. Reading the snapshot is limited by `timeoutsMs.directory` in the registry file (for the default, see the "Default timeouts (`timeoutsMs`)" section of the documentation); sites with many members need a higher limit and efficient paged reads in the plugin.

### Testing and verification

Unit tests with a simulated upstream API cover: mapping the organization tree to paths, members in several departments, an error for duplicate department names, and an exception when a page or department read fails. After installing on site, first click **Preview Sync** on the Identity Plugins page in Super Admin Console, review the counts of organizations and members planned for creation or deletion with the user, and click **Sync Now** after confirming.
