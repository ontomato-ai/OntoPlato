# Make and Submit Market Packages

This page is for developers and delivery engineers who want to share an application, component package, skill, identity plugin, data adapter, or execution engine adapter through the OntoPlato market: it explains how each kind of work becomes a market package, how to pack and validate it with `market-cli`, and how to submit it to a public or private source. To install, upgrade, or uninstall market packages, see [Apps and workbench](apps-and-workbench.md).

## Prerequisites

- **OntoPlato source at the target version**: `market-cli` ships in the product repository and checks platform compatibility ranges against the version in `<revision>` of the checked-out root `pom.xml`, so check out the release tag of the target instance. For a development build without a release tag, check out the `revision` of the `ontoplato` item in `build.sources` returned by that instance's `GET /api/health`.
- **Tools**: Node.js 24 or later and pnpm 9. Packing applications or component packages also requires building the apps SDK, because these two kinds are checked against the SDK's component references (commands in "Pack and validate with `market-cli`" below).
- **Permissions**: Exporting an application from Application gallery requires maintenance permission on that application. Test installations need the `market.change` management operation for domain-level work, and the domainless `superAdmin` for identity plugins, data adapters, execution engine adapters, and platform-shared component packages.
- **Applies to**: `market-cli` in this version checks six kinds of work: applications, component packages, skills, identity plugins, data adapters, and execution engine adapters.

## Kinds of work in the market

A market package is a ZIP that keeps the work's original format and adds a unified manifest, `ontoplato-market.json`, at its root (or inside its single top-level directory). Only skill, identity plugin, data adapter, and execution engine adapter packages may have a single top-level directory; application and component packages must keep the unified manifest and their content directly at the ZIP root, so do not wrap a component package payload in an extra directory. What authors hand to `market-cli` and what the platform additionally checks for each kind:

| Kind (`kind`) | Work | Installed in | Handed to `market-cli` as | Kind-specific checks |
| --- | --- | --- | --- | --- |
| `application` | Application | Domain: **Application gallery → Market** | Only the `package.zip` exported from Application gallery | Content is checked as an application package, and `provides` and `inputs` must match the application's actual members and references |
| `component-package` | Component package | Domain, or platform-shared (**Super Admin Console → Market**) | `market.json` plus `payload.zip` or `payload/` | `version` in the payload's `package.json` equals the manifest `version`; `provides` may list only component IDs declared in the package; no `inputs` |
| `skill` | Skill | Domain: **Application gallery → Market** | `market.json` plus `payload.zip` or `payload/` | `SKILL.md` sits at the payload root (or in its single subdirectory); `provides` may list only the skill's name (`name` in `SKILL.md`); no `inputs` |
| `identity-plugin` | Identity plugin | Deployment: **Super Admin Console → Market** | `market.json` plus `payload.zip` or `payload/` | The name segment of the package ID is the plugin ID; `provides` may list only `password`, `redirect`, `directory`, or the plugin ID; no `inputs`; the plugin JAR's API version manifest header matches the target version and its SPI declares exactly one implementation class |
| `data-adapter` | Data adapter plugin | Deployment: **Super Admin Console → Market** | `market.json` plus `payload.zip` or `payload/` | The name segment of the package ID is the plugin subdirectory name; `provides` lists at least one adapter type and must equal `OntoPlato-Adapter-Types` when the JAR declares it; no `inputs`; the API version manifest header matches the target version |
| `execution-engine-adapter` | Execution engine adapter | Deployment: **Super Admin Console → Market** | `market.json` plus `payload.zip` or `payload/` | `adapter.json` and the entry point `index.mjs` sit at the payload root and end up under `payload/` in the package; `adapter.json` is at most 1 MiB with only the defined fields, and its `apiVersion` equals the target version's execution engine plugin interface version; `provides` has exactly one item, equal to `engineId` in `adapter.json`; no `inputs`; no code in the package is executed |

A single market package ZIP may be at most 512 MiB, and its expanded content may be at most 768 MiB; file uploads in the domain Application gallery panel remain capped at 256 MiB total by the shared panel upload limit, and Java identity plugins and data adapters remain subject to `data-engine`'s 256 MiB multipart payload limit.

## Unified manifest fields

The unified manifest `ontoplato-market.json` describes the package's identity, compatibility range, and what it provides. The `market.json` an author writes is the unified manifest without `sourceLevel` and `checksum`; `market-cli stage` writes those two fields.

| Field | Required | Meaning |
| --- | --- | --- |
| `id` | Yes | Package ID in the form `publisher:kind:name`; each segment consists of lowercase letters and digits joined by single `-`, `_`, or `.`. It carries no source level, so the ID stays the same when a package moves from private to public. The publisher segment identifies the organization or person publishing the package: use your own identifier that stays the same across deployments (such as `acme`), not the name of a business domain or deployment. Source repositories review ownership per full package ID, and later versions must keep the same package ID; a different ID is a different package. |
| `kind` | Yes | Kind of work; must equal the kind segment of `id`. |
| `version` | Yes | Canonical SemVer version such as `1.0.0`. Each `id@version` can be published only once and is never overwritten. |
| `platformRange` | Yes | Compatible platform version range in SemVer range syntax, such as `~5.1.0`. Only the platform's major, minor, and patch numbers are compared, so `5.1.0-dev` and `5.1.0-rc.1` both count as `5.1.0`; this is a coarse filter, and whether a plugin loads is still decided by its API version. |
| `title` | Yes | Name shown in the market catalog; no leading or trailing whitespace. |
| `description` | Yes | Description shown in the market catalog; no leading or trailing whitespace. |
| `provides` | Yes | Members the package provides; see the table above for each kind. Generated on export for applications. |
| `inputs` | Yes | Dependency packages and site inputs to map at installation. Only application packages may be non-empty; export generates them from the application's actual references, and the author only confirms whether each is required or optional. An optional input must list in `disableWhenMissing` the use points disabled when it is missing. Other kinds write `[]`. |
| `maintainer` | Yes | Maintainer, `{ "name": "…", "contact": "…" }`; neither may be empty. `name` is the person or team responsible for the package, and `contact` is a channel installers can use to reach the maintainers, such as a project home page, an issue tracker, or a team mailbox. Source catalogs display it, and for the public source it is written into the public index, so use only a name and contact that may be public. Change it in the source repository without publishing a new version. |
| `sourceLevel` | Written by `market-cli` | Source level `public` or `private`, written from `stage --source`; any author value is overwritten. |
| `checksum` | Written by `market-cli` | Payload checksum `sha256:…`, computed over all payload files. |

## Get an application's market package

Application market packages are exported from Application gallery. The exported ZIP already carries the unified manifest, so no separate `market.json` is needed.

1. **Open the export form**: With an account that maintains the application, open **Application gallery → Gallery**, turn on the **Maintained by me** switch, and click **Export** on the row of an application with editable App Builder source in the table that appears (applications without editable source do not show this action).
2. **Confirm the manifest content**: The form proposes the package ID `<publisher>:application:<name>` (the publisher segment comes from the current business domain's name), version `1.0.0`, and platform range `~<current platform version>`; the maintainer defaults to the operator, and the maintainer contact has no default and is required. Before submitting to a source, rewrite the publisher segment and maintainer as described in the `id` and `maintainer` rows of "Unified manifest fields" above. Then confirm for each external input the application references whether it is required or optional, and for optional inputs state what is disabled when they are missing. The source level defaults to private; when the package is submitted to the public source, `market-cli` rewrites it to public, so there is no need to change it here.
3. **Export**: Click **Export package**. The resulting ZIP is the `package.zip` to submit.

## Get market packages for component packages, skills, identity plugins, data adapters, and execution engine adapters

The original formats of these five kinds carry no unified manifest. Authors prepare one package directory per version containing only `market.json` and the payload, and `market-cli stage` produces the market package with the unified manifest.

1. **Create the package directory**: Use one directory per version, preferably organized as `<kind>/<publisher>/<name>/<version>/`. The directory may contain only `market.json` and one of `payload.zip` or `payload/`; the payload must not carry its own `ontoplato-market.json`.
2. **Add the payload**:
   - **Component package**: All files of the component package root (`package.json`, the component declaration file, and entry files). Before adding them, check the package with the `--component-package` or `--domain-component-package` option of the panel check command, as described in [Apps and workbench](apps-and-workbench.md).
   - **Skill**: The skill directory, with `SKILL.md` at the payload root or in its single subdirectory.
   - **Identity plugin**: The files of the built plugin directory `<plugin-id>/` (the plugin JAR and runtime dependency JARs); see [Identity plugin development and installation](../identity-plugins/development-and-install.md) for building it. You may also add `identity-plugins.example.yaml`; after installation, Super Admin Console shows it as the registration example and lists each `${UPPERCASE_NAME}` in it as an environment variable to set. To test-install an example that uses variables, see "Install and uninstall from the market" in that page.
   - **Data adapter**: The files of the built plugin subdirectory (the plugin JAR and unrepackaged driver JARs); see [Data adapter plugins](data-adapter-plugins.md).
   - **Execution engine adapter**: The adapter's payload directory, with `adapter.json` and `index.mjs` at the payload root and the other modules, engine programs, and licenses alongside them, without symbolic links; see [Execution engine adapter development and installation](execution-engine-adapters.md). When packing, `market-cli` puts the payload into the `payload/` directory of the market package and keeps the files' executable bits.
   - Identity plugin and data adapter JARs go at the payload root, or all inside a single top-level directory (such as `standard-ldap/`). With a top-level directory, every payload file must be inside it, and `identity-plugins.example.yaml` goes there too, next to the JARs: the platform reads the example only from the root left after removing that level, so an example at any other level is not shown. The market package `market-cli` produces keeps that level, writes the unified manifest inside it (`<directory>/ontoplato-market.json`), and computes the checksum over paths relative to it; the platform removes that level when it reads and installs the package.
3. **Write `market.json`**: Fill it in as described in "Unified manifest fields" above, without `sourceLevel` and `checksum`. Identity plugin example:

   ```json
   {
     "id": "example:identity-plugin:standard-ldap",
     "kind": "identity-plugin",
     "version": "1.0.0",
     "platformRange": "~5.1.0",
     "title": "Standard LDAP",
     "description": "Password sign-in against an LDAP or LDAPS directory.",
     "provides": ["password"],
     "inputs": [],
     "maintainer": { "name": "Example Maintainer", "contact": "https://example.com/contact" }
   }
   ```

Application packages are also submitted as package directories: the directory contains only the exported `package.zip`, without `market.json`.

## Pack and validate with `market-cli`

`market-cli stage` packs and validates in one pass: it scans the package directories, skips versions already in the previous index, stamps the source level and checksum on each new version and packs it into a deterministic ZIP with sorted entries and a fixed timestamp (so identical inputs produce identical bytes and `sha256` across runs and time zones), has that kind's owner check the original format, merges the next source index, and plans dependencies against the platform version of the checked-out source. Run the commands from the root of the target version's source.

1. **Prepare the tools**:

   ```bash
   pnpm install --frozen-lockfile
   # Required when packing applications or component packages
   APPS_SDK_BUILD='{"product":"ontoplato","release":false}' pnpm --filter @ontomato/workbench build:sdk
   ```

2. **Prepare the previous index**: For a local check, an empty index `{"source":"public","entries":[]}` works (write `"private"` for a private source). When a package declares dependencies on other market packages, use that source's current official index instead so the dependencies resolve; the public source's official index is at `https://raw.githubusercontent.com/ontomato-ai/ontoplato-plugins/market-index/index.json`. Required dependency packages must already be in the index or be submitted in the same batch; packages in the public source can depend only on public packages, while packages in a private source can also depend on public packages.
3. **Pack and validate**: Point `--packages` at the root containing the package directories and `--out-dir` at the output directory:

   ```bash
   node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs \
     packages/workbench-server/src/services/market/market-cli.ts stage \
     --source public \
     --packages /path/to/market/packages \
     --previous /path/to/previous-index.json \
     --out-dir /path/to/staged
   ```

   For a private source, use `--source private` and also pass `--public-index <public index>`: the same full package ID cannot have unarchived versions in both sources, and `id@version` cannot collide with the public source. Source repositories also pass `--changes <changes.json>` to apply maintainer changes and version archival.
4. **Read the result**: With exit code `0`, standard output lists each package produced in this run (`id`, `version`, artifact `path`, and `sha256`), and the output directory contains the new `index.json`, `artifacts/<artifact path>` (that is, `market-<key>/package.zip`, or `market-<key>/1.0.0/package.zip` for a private source), and `artifacts.tsv` listing package ID, version, and artifact path per line.

When you pack only for **Install from file** and submit to no source, use `--source private` and pass the public source's official index as `--public-index`; offline you can pass an empty public index `{"source":"public","entries":[]}`, but then collisions with the public source are not checked. The source level is written into the package manifest and is not checked when installing from a file; after installation it affects only two things: the **Source** column of the **Installed** list shows Public or Private, and when platform upgrade preflight looks for a compatible newer version, a public-level package is looked up only in the public source while a private-level package is looked up in both the private and public sources. A package packed with `--source public` shows as Public after installation from a file, which misstates where it came from.

To check whether a market package installs on another platform version, run `plan` against the output index:

```bash
node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs \
  packages/workbench-server/src/services/market/market-cli.ts plan \
  --source public --index /path/to/staged/index.json \
  --id example:identity-plugin:standard-ldap --version 1.0.0 \
  --platform 5.1.0 --scope deployment
```

Set `--platform` to the target instance's platform version: the `build.version` returned by its `GET /api/health`, or `<revision>` in the root `pom.xml` of the target version's source. It must be a SemVer version, and only major, minor, and patch are compared, so `5.1.0-dev`, `5.1.0-rc.1`, and `5.1.0` give the same result. Set `--scope` to `deployment` (identity plugins, data adapters, execution engine adapters, platform-shared component packages) or `domain` (applications, skills, domain component packages); passing a `--scope` unsupported by the root package kind fails with the allowed scopes listed. When a private-source package depends on public-source packages, run it with `--source private` and also pass `--public-index <public index>`. The output lists the dependency packages to install together and the site inputs; it fails when the platform version is outside the compatible range. `market-cli verify-download` is for publishing pipelines to check that an artifact downloaded after upload matches the index.

## Submit to the public source

The public source is the public plugin repository [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins), and customer deployments connect only to it by default. To submit, add a package directory under `market/packages/` in that repository (only `package.zip` for applications, `market.json` plus payload for other kinds) and open a pull request; after review and merge, the repository's publishing pipeline runs `market-cli stage`, publishes the artifacts, and updates the index.

- Directory conventions, review requirements, the publishing pipeline, maintainer changes, version archival, and the private-to-public transfer steps follow the "Public Market" section of that repository's README.
- That repository runs `market-cli` from the product version pinned in `market/product-ref`: the package's `platformRange` must cover that version, and kinds that version cannot check yet are rejected. Before submitting, run `stage` locally with the same product version.

## Submit to a private source

A private source distributes packages only within your own organization. It consists of a review-protected source repository and a read-only artifact store, and the platform reads only the index and artifacts at fixed addresses.

1. **Prepare the artifact store**: The store must serve `index.json` at a fixed address, serve each `package.zip` at `<artifact base URL>/<artifact path>` (the artifact path is `artifact.path` in the index, such as `market-<key>/1.0.0/package.zip`), and accept a read-only token in the `DEPLOY-TOKEN` request header. The index address and the artifact base URL must share an origin; the platform does not send the token when following a redirect to another origin. GitLab's Generic Package Registry fits directly: package name `market-<key>`, version `1.0.0`, file name `package.zip`. Published versions are never overwritten, so configure the store to reject duplicate uploads.
2. **Submit packages in the source repository**: The source repository uses the same `market/packages/` package directories and `market/changes.json` format as the public plugin repository, and every change is merged after review.
3. **Publish**: After a merge, the source repository's pipeline runs these steps in order: fetch the current private and public indexes and run `market-cli stage --source private --public-index <public index> --changes market/changes.json --out-dir <output directory>`; upload each artifact listed in `artifacts.tsv` to its artifact path; download it again and check it with `market-cli verify-download --source private`; replace the index with the new `index.json` only after every check passes.
4. **Let a deployment read the private source**: Set the following environment variables on the `workbench` service, and mount the token only as a read-only file in the `workbench` container, never in `.env`, logs, or images:

   | Environment variable | Meaning |
   | --- | --- |
   | `ONTOPLATO_MARKET_PRIVATE_INDEX_URL` | Address of the private index `index.json` |
   | `ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL` | Artifact base URL, same origin as the index address |
   | `ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE` | Path of the read-only token file inside the container |

   Configure all three together: if any is missing or the addresses differ in origin, the market catalog marks the private source as misconfigured, without affecting the public source or installed packages. For example, create a Compose override file used only by `workbench` in the deployment directory and add it to `COMPOSE_FILE` in `.env`:

   ```yaml
   services:
     workbench:
       environment:
         ONTOPLATO_MARKET_PRIVATE_INDEX_URL: https://git.example.com/api/v4/projects/1/packages/generic/market-index/1.0.0/index.json
         ONTOPLATO_MARKET_PRIVATE_ARTIFACT_BASE_URL: https://git.example.com/api/v4/projects/1/packages/generic/
         ONTOPLATO_MARKET_PRIVATE_TOKEN_FILE: /run/secrets/market-private-token
       volumes:
         - ./secrets/market-private-token:/run/secrets/market-private-token:ro
   ```

   Then run `docker compose up -d --wait workbench` to recreate the `workbench` container.

## Verify

1. `market-cli stage` exits with `0`, and `artifacts` in standard output lists every `id` and `version` to publish.
2. Test-install the generated `artifacts/<artifact path>` on a test instance: for domain-level work, click **Install from file** in the **Application gallery** header; for identity plugins, data adapters, execution engine adapters, and platform-shared component packages, click **Install from file** in **Super Admin Console → Market**. For identity plugins, register, restart, and check the status as described in "Install and uninstall from the market" in [Identity plugin development and installation](../identity-plugins/development-and-install.md), and follow the same section to test uninstallation; data adapters need the `data-engine` restart the page prompts for; execution engine adapters need an `agent-runtime` restart, after which you check the runtime state and select the engine in an agent as described in [Execution engine adapter development and installation](execution-engine-adapters.md). The runtime state showing the newly installed version is the evidence.
3. After the source publishes, open **Application gallery → Market → Installable** or **Super Admin Console → Market** on an instance connected to that source and confirm that the package ID and new version are found.

## Withdrawal and troubleshooting

- **Withdrawal**: Published versions cannot be deleted or overwritten. When a version is faulty, add it to `archive` in the source repository's `market/changes.json`, then publish a fix under a new version number; archived versions remain downloadable for deployments that already installed them but are no longer selected by default.
- **Troubleshooting**:
  - **`The package does not support this platform version`**: `platformRange` does not include the version of the source running `market-cli`. Check that the target version is checked out, or adjust the compatible range.
  - **`Original format check for <kind> is not registered`**: The product version running `market-cli` cannot check this kind yet, usually because the checked-out source or the product version pinned by the source repository is older.
  - **`Market version is already published: <id>@<version>`**: That version is already published in this source or the public source; use a new version number.
  - **`Market package <id> has unarchived versions in both market sources`**: The same full package ID has unarchived versions in both sources. Archive all versions in the original source before switching sources; see the public plugin repository README for the steps.
  - **`Package kind application in <directory> must be submitted as package.zip without market.json`** or **`Package kind <kind> in <directory> must use market.json with payload.zip or payload/`**: The submission shape does not match the kind; applications contain only `package.zip`, other kinds contain `market.json` plus payload.
  - **`Package directory <directory> must contain only market.json and either payload.zip or payload/`**: The package directory contains extra files, or contains both `payload.zip` and `payload/`.
  - **`Private market staging requires the public index`**: Packing for a private source is missing `--public-index`.
  - **API version or SPI errors for identity plugins or data adapters**: The plugin JAR's manifest header or SPI file does not match the target version; rebuild it following [Identity plugin development and installation](../identity-plugins/development-and-install.md) or [Data adapter plugins](data-adapter-plugins.md).
  - **Execution engine adapters reporting `Incompatible execution engine API version`, `Missing required payload/adapter.json`, `Missing required payload/index.mjs`, or `Manifest provides [...] must strictly equal [...]`**: `adapter.json` declares an API version other than the target version's, the declaration or entry point is missing from the payload root, or `provides` differs from `engineId`; fix it following [Execution engine adapter development and installation](execution-engine-adapters.md).

## Related documentation

- [Apps and workbench](apps-and-workbench.md) — Installing, upgrading, and uninstalling market packages from catalogs or files, and how market sources are read.
- [Identity plugin development and installation](../identity-plugins/development-and-install.md) — Developing, building, and registering identity plugins.
- [Data adapter plugins](data-adapter-plugins.md) — Directory layout and API versions for data adapter plugins.
- [Execution engine adapter development and installation](execution-engine-adapters.md) — Interface, testing, installation, and selection of execution engine adapters.
