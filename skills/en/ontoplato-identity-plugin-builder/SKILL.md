---
name: ontoplato-identity-plugin-builder
description: Develop, build, test, and install an OntoPlato identity plugin (Java SPI `IdentityPlugin`) for external password authentication, redirect single sign-on (such as CAS, OIDC, or OAuth2), or organization and roster directory sync when no ready-made plugin exists, producing a plugin directory for `backend_data/identity-plugins/` and verifying that it loads, and packing it as a market package for submission when needed. To connect LDAP or WeCom, install the official plugin from the public plugin repository and configure it per the documentation instead of developing one; use ontoplato-permission to configure members, roles, and permissions; use ontoplato-adapter-builder to add a new data source type.
compatibility: Requires Java 21+, Git, and the OntoPlato source at the target version (to install io.ontomato:data-engine-core and read the matching documentation); installing into a deployment directory and restarting for verification requires access to the deployment directory and docker compose.
---

# Identity Plugin Builder

Use this skill to connect a customer's existing identity source to OntoPlato: write an identity plugin, build the plugin directory `<plugin-id>/` (the plugin JAR plus its private dependency JARs), install it into the deployment directory, and confirm the platform loads it. External authentication only proves who the user is; which domains they enter and what they may do are still decided by the platform's provisioning policy, roles, and permission policies, never by the plugin.

Each fact has one owner. This skill covers only the development workflow, key decisions, common mistakes, and completion evidence:

- **Installation, registry file, callback URL, interface semantics, and build commands**: the documentation page *Identity plugin development and installation* in the OntoPlato source at the target version (`docs/en/identity-plugins/development-and-install.md`, "the documentation" below). Read the relevant sections as needed.
- **Packing, validating, and submitting to the market**: the documentation page *Make and submit market packages* ("the market documentation" below). When `ontoplato-product-guide` is installed alongside this skill (the in-platform App builder agent always carries it), read `<this-skill>/../ontoplato-product-guide/references/docs/capabilities/market-packages.md`; otherwise read `docs/en/capabilities/market-packages.md` in the OntoPlato source at the target version.
- **Interface signatures**: the source under `packages/data-engine-core/src/main/java/io/ontomato/dataengine/identity/spi/` at the same version. It currently has only three files, `IdentityPlugin`, `DirectorySnapshot`, and `IdentityPluginApi`; read them all before coding.
- **Real examples**: `identity/ldap` (password only, no runtime dependencies) and `identity/wecom` (redirect plus directory, with a Gson runtime dependency) in the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins), plus that repository's `scripts/build-plugin.sh`.

## Choose the requested scope

| User goal | Approach and completion evidence |
| --- | --- |
| Connect LDAP/LDAPS password sign-in or a WeCom self-built app | Write no code. Use `standard-ldap` or `wecom` from the public plugin repository and install and register it per that plugin's README and the documentation. Done when the Identity Plugins page in Super Admin Console shows it ready and sign-in works. |
| An official plugin almost fits (such as field mapping or login-name rules) | First check whether that plugin's `settings` can cover it. Contribute general improvements to the public plugin repository through a PR; keep customer-specific changes in the customer's own project under a different package name and plugin ID, never overwriting the official plugin directory. |
| New identity source: develop the plugin | Implement and test it with the workflow below. Deliver the plugin project and the built plugin directory, with unit test results and the JAR manifest header check. |
| Put the plugin in the market or install it through the market | After development, pack it as a market package, validate it, and submit it to the source the user chose, following step 7 below. Done when `market-cli stage` passes and the plugin shows Ready after Install from file on a test instance. |
| New identity source: install and verify on site | In addition to the row above, install it into the deployment directory per the documentation and restart. Done when the Identity Plugins page in Super Admin Console shows the status Ready with the expected effective capabilities, and one real sign-in or directory sync preview succeeds for each capability. Without access to the deployment directory or docker compose, deliver the plugin directory with the installation steps and state that it has not been loaded and verified on site. |

## Non-negotiable rules

1. **Use only the public SPI and bundled dependencies.** The plugin classloader sees only the JDK and the `io.ontomato.dataengine.identity.spi` package. Spring, Jackson, fastjson2, `org.slf4j`, and everything else that arrives transitively through the `provided` `data-engine-core` dependency compiles but is invisible at runtime; referencing it throws `NoClassDefFoundError`. Declare every third-party library the plugin needs as a runtime dependency and ship it in the plugin directory.
2. **Separate rejection from failure.** Return `Optional.empty()` when the account does not exist, the password is wrong, the user denies authorization, or the authorization code is invalid. Throw when the external system is unreachable, times out, or returns a malformed response. Returning a failure as a rejection shows administrators only "wrong password" and hides the external outage.
3. **Keep secrets out of exception messages and logs.** The platform writes the exception type and message to the data engine log and to the failure reason in Super Admin Console. Passwords, tokens, `clientSecret`, and raw external response bodies must never appear in exception messages.
4. **Fix the `loginCode` rule once.** `loginCode` is the only key the platform uses to match an external identity to a local account. The same person must get the same `loginCode` through password, redirect, and directory paths; settle letter case, prefixes or suffixes, and which external field to use before the first go-live. Changing it later creates a second account for the same person.
5. **Fail directory sync rather than return a partial snapshot.** The platform reconciles against the snapshot: managed organizations missing from it are deleted, and with `REVOKE_DOMAIN` enabled, missing members are removed from the domain. Throw whenever any upstream page, department, or member could not be read completely; never return what has been read so far.

## Development workflow

### 1. Map capabilities to the external protocol

Confirm the following with the user, asking only for what is missing and looking up the rest yourself:

- **Target version**: the OntoPlato release tag on site. It determines which source to check out, which version of the documentation and SPI to read, and the API version in the manifest header. A development build (such as a development environment) has no release tag; use the `revision` commit of `ontoplato` in `build.sources` returned by the instance's `GET /api/health` as the target version, and check out and build that commit.
- **Which capabilities**: use `password` when the external source checks the account and password typed on the sign-in page; `redirect` for jumping to an external sign-in page or entering directly from an external portal; `directory` for synchronizing organizations and members. One plugin may provide several capabilities; the effective capabilities are the intersection of the handlers the plugin implements and `allowedCapabilities` in the registry file. A deployment can enable at most one password plugin; if a password plugin (such as `standard-ldap`) is already enabled on site, enabling another one stops the backend from starting.
- **External identity source interfaces and credentials**: protocol type (OIDC, OAuth2, CAS, a private HTTP API, LDAP, and so on), the test environment address, and who requests the application credentials. Credentials go only into the deployment directory's `.env` and are referenced from the registry file as `${ENV_VAR}`.
- **Which field becomes `loginCode`**: for example employee number, email local part, or external user ID, plus the letter-case rule (see rule 4).

Redirect sign-in and directory sync each involve protocol and snapshot decisions. Before developing either capability, read [Implementation decisions for redirect sign-in and directory sync](references/redirect-and-directory.md).

### 2. Create the project

- Use the customer's or vendor's own package name (such as `com.example.identity.<name>`), not an `io.ontomato` package.
- Write `pom.xml` per "Configure the plugin Maven project" in the documentation: `data-engine-core` as `provided`, the `OntoPlato-Identity-Api-Version` manifest header set to the target version's `IdentityPluginApi.VERSION`, runtime dependencies copied to `target/plugin-libs`, and a `finalName` carrying the API version. Declare `artifactId` and `version` explicitly at the project root (not inherited from a parent POM) and put the plugin ID in the `ontoplato.plugin.id` property so that `build-plugin.sh` can build it.
- The plugin ID is the subdirectory name in the deployment directory and part of the redirect callback path; it must match `[a-z0-9][a-z0-9-]{1,62}`. Changing the ID after the callback URL is registered in the external system breaks the callback.
- List exactly one implementation class in `META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin`; it needs a `public` no-argument constructor.

### 3. Implement

- **`describe()`**: take `pluginVersion` from the JAR manifest's `Implementation-Version` (`getClass().getPackage().getImplementationVersion()`). Provide `displayName`, `buttonLabel`, and similar text for the `zh-CN` and `en` language codes; redirect plugins provide the sign-in button text `buttonLabel`. Icons must use one of the built-in names listed in the documentation or a `dataUrl` within the documented limits; otherwise the plugin is marked failed.
- **`create(settings)`**: parse and validate `settings` once here. Throw `IllegalArgumentException` for a missing or invalid entry, naming the configuration key but never its value. `settings` holds the values as parsed from YAML, so numbers and booleans may arrive as `Integer` or `Boolean`, while values substituted from `${ENV_VAR}` are always strings; accept both forms. The platform substitutes only `${...}` with an upper-case variable name, so the plugin's own template placeholders (such as LDAP's `${username}`) arrive unchanged when they use lower-case names.
- **Network and threads**: the same instance is called from multiple threads concurrently, so build client objects in `create()` and keep them thread-safe. Keep the plugin's own connect and read timeouts shorter than the matching limit in `timeoutsMs` of the registry file; on timeout the platform interrupts the calling thread, so blocking calls must respond to interruption. The JDK's `java.net.http.HttpClient` and JNDI are available directly without extra dependencies.
- **`close()`**: release the clients, thread pools, and connections created in `create()`.

### 4. Test

The plugin project's unit tests cover at least the following, with test doubles for the external system (the JDK `com.sun.net.httpserver.HttpServer` for HTTP APIs, the UnboundID in-memory directory for LDAP, both as test dependencies):

- **Isolated loading**: following `worksInsideRestrictedPluginClassLoaderWithLdapsTrustAll` in the `identity/ldap` tests, build a parent classloader that only lets `io.ontomato.dataengine.identity.spi.` through, load the plugin classes with a `URLClassLoader` (adding runtime dependency JARs if any), find exactly one implementation through `ServiceLoader`, and run `describe()`, `create()`, and each handler. This catches the compile-but-missing-at-runtime problem from rule 1.
- **Positive and negative cases per capability**: password success, rejection, and external failure; redirect authorization URL, successful callback, rejected callback, and failed protocol checks; directory snapshot organization paths, member assignments, and an exception when the upstream cannot be read completely.
- **Configuration validation**: `create()` throws for missing or invalid entries, and the message contains no secret value.

### 5. Build the plugin directory

Both approaches produce the same `<plugin-id>/` directory:

- **Public plugin repository script**: with network access to GitHub and Maven Central, run `scripts/build-plugin.sh <plugin-project-dir> --product-ref <target tag or commit> --out <output-dir>` from the public plugin repository. The script installs `data-engine-core`, runs the unit tests, assembles the directory, and creates a `.tar.gz`. See that repository's README for usage.
- **Manual build per the documentation**: follow the three steps in "How to build an identity plugin". After installing `data-engine-core` in Step 1, you must run the documented command that replaces the version placeholder in the installed POMs; otherwise dependency resolution in the plugin project fails with `io.ontomato:ontomato:pom:${revision}`.

Check the build:

```bash
unzip -p <plugin-id>/<plugin-jar> META-INF/MANIFEST.MF | grep -E 'OntoPlato-Identity-Api-Version|Implementation-Version'
unzip -l <plugin-id>/<plugin-jar> | grep META-INF/services/io.ontomato.dataengine.identity.spi.IdentityPlugin
ls <plugin-id>/
```

The directory should contain only the plugin JAR and the plugin's runtime dependency JARs; transitive dependencies of those runtime dependencies are copied in as well, which is expected. A `data-engine-core`, Spring, or `slf4j` JAR means a dependency scope is wrong.

### 6. Install and verify

Follow "Installation and runtime" in the documentation to place the directory, register it in `identity-plugins.yaml`, put credentials in `.env`, and then restart `data-engine` or recreate the container as the documentation specifies. Then sign in as `superAdmin`, open **Super Admin Console → Identity Plugins**, and check:

- The status is Ready, the effective capabilities match expectations, and the version and JAR name are the ones just installed. For any other status, troubleshoot with the table in "Verify load status" of the documentation.
- Password: sign in once from the sign-in page with an external account, then confirm a wrong password is rejected.
- Redirect: first register the callback URL built as described in "How the callback URL is determined" of the documentation in the external system, then complete a full sign-in from the sign-in page button.
- Directory: click **Preview Sync** first to review the organizations and members planned for creation or deletion, then click **Sync Now** after confirming.

### 7. Put it in the market

Do this only when the user wants the plugin in a public or private market, or wants to install it through **Super Admin Console → Market**; for a single site, the manual installation in step 6 is enough. Follow the market documentation for packing, validation, and submission; this step covers only the decisions specific to identity plugins:

- **Choose the source**: a general plugin whose source can be public goes to the public source; a plugin serving one customer or carrying details of a customer's systems goes only to a private source. When unsure, ask the user instead of defaulting to public.
- **Package ID and version**: the name segment of the package ID must equal the plugin ID. Keep the market version equal to the plugin project's `version` (the JAR's `Implementation-Version`) so the runtime state matches after installation; raise both together after a change, and never overwrite a published version.
- **`provides`**: list only the capabilities the plugin actually implements. `market-cli` checks the syntax, not the implementation, and an extra capability misleads whoever installs it.
- **Payload**: the plugin directory built in step 5. Adding `identity-plugins.example.yaml` with the plugin's `identity-plugins.yaml` entry, using only `${ENV_VAR}` placeholders for credentials, is recommended; Super Admin Console shows it to administrators after installation. Place it at the level the market documentation specifies.
- **Completion evidence**: `market-cli stage` exits with 0 and lists the package; on a test instance, **Install from file** in **Super Admin Console → Market** with the generated package, then register it, set the `.env` variables, and restart as described in "Install and uninstall from the market" in the documentation, and the Identity Plugins page shows Ready. When the user asks to verify uninstallation, follow the same section to disable, restart, uninstall, and restart again, and report the status after each restart. When submitting to a source, deliver the pull request link and state that the market catalog will not show the package until it is merged and published.

## Common mistakes

| Symptom | Cause and fix |
| --- | --- |
| The plugin project reports `Could not collect dependencies` and `io.ontomato:ontomato:pom:${revision}` | The version placeholder in the installed POMs was not replaced after installing `data-engine-core`; do it per the documentation. Or `ontomato.core.version` differs from the installed `<revision>`. |
| Status Failed with `NoClassDefFoundError` in the reason | The plugin references a platform internal class or a third-party library not shipped with it (commonly `org.slf4j`). Use the JDK or put the dependency into the plugin directory, and add the isolated loading test. |
| Status Incompatible | The API version declared in the manifest header differs from what the data engine expects; rebuild against the target version's `IdentityPluginApi.VERSION`. |
| Status Unregistered or Missing | The registry file has no entry for the ID, `ONTOMATO_IDENTITY_PLUGINS_CONFIG` is not set, or the directory name differs from the registered `id`. |
| The sign-in completion page reports `INVALID_LOGIN_FLOW` | The callback did not carry `flowId` back unchanged: the parameter named by `flowParameter` differs from what the external system returns, or the external system rewrote the callback URL. See the return methods in the reference. |
| The external system reports a callback URL mismatch | The callback URL registered in the external system differs from the public origin, `PUBLIC_BASE_PATH`, or plugin ID the platform actually uses. |
| The backend fails to start, reporting multiple password plugins | The deployment already has an enabled password plugin; only one can be enabled per deployment. |

## Pre-delivery checklist

- [ ] The plugin ID, `loginCode` rule, and capability scope are confirmed with the user and written into the plugin README.
- [ ] Unit tests, including isolated loading, all pass, with Surefire counts attached.
- [ ] The plugin directory contains only the plugin JAR and runtime dependencies, the manifest header's API version matches the target version, and the SPI declaration lists exactly one implementation class.
- [ ] Code, tests, README, and examples use only placeholder addresses such as `*.example.com` or `192.0.2.x` and dummy credentials such as `change-me`, with no real addresses, customer names, or credentials.
- [ ] If installed on site, the Identity Plugins page in Super Admin Console shows Ready and each capability passed a real check; if not installed, state clearly that on-site verification was not done.
- [ ] If going to the market, the source is confirmed with the user, `market-cli stage` passes, and Install from file was verified on a test instance.
