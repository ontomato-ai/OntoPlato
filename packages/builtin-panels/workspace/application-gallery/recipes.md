# Application Gallery & Market Panel Recipes

This panel combines the workspace Application Gallery with the simplified Market experience in exactly two views — "gallery" and "market" — assembled strictly from official SDK components (rulings 1371 & 1372).

## Gallery view members

- `applications` (`ObjectList`, `platform:Application.available`): Preserved default gallery showing available applications and enabled agents with category filtering (`all`, `business`, `agents`, `build`, `admin`), search, favorites, and app-owned agents. Rendered while the "maintained by me" switch is off.
- `maintainableApps` (`ObjectList`, `platform:Application.query` with `scope: "maintainable"` and the shared gallery `search` state): Rendered while the "maintained by me" switch is on; listing follows the maintenance permission, not runtime admission. Row actions: `export` (local, opens the export dialog, visible only for panel-managed rows with editable source via `when canEditEntries=true`) and `localMaintenance` (`market.localMaintenance` row operation, visible only for market-managed rows via `when managed=true`).
- `exportForm` (`ObjectForm`, `platform:Application.marketExport` on the `exportApp` target) and `marketExport` (`OperationButton`, `market.exportApplication`, `draft: "exportForm"`, `parameters.fields.appId` from `exportAppId` state): Mounted inside the export dialog; the successful download discards the draft and closes the dialog.

## Shared market members

- `marketAccess` (`InfoBanner`, `platform:Market.access`, `hideWhenEmpty: true`): Reads `canRead`, `canChange`, `publicConfigured` and `privateConfigured` outputs without drawing a banner when empty; surfaces read failures in place. The private source filter only renders when `privateConfigured` is true.
- `marketPackages` (`FileUploadControl`, stage-only `upload` anchored on `marketApply.apply` at `/packages`): Stages 1–16 ZIP archives (up to 256 MiB total, offline bundle archives accepted directly) and publishes opaque `receipts` output (`upload-receipts`). Placed inside the file install/upgrade dialog.
- `installForm` (`ObjectForm`, `createForm` bound to `platform:Market.prepare`): Mounted only when `marketPackages.receipts` is non-empty. Accepts `packages` from `marketPackages.receipts` and optional `instanceId` from `activeInstanceId` — null for a plain file install, set for a file upgrade; the same owner confirmation structure serves both.
- `marketApply` (`OperationButton`, `market.apply`, `draft: "installForm"`, "install and publish" label): Submits the prepared form draft for a plain file install.
- `marketUpgradeApply` (`OperationButton`, `market.apply`, `draft: "installForm"`, "confirm upgrade" label): Same submission path, rendered instead of `marketApply` when the file flow upgrades an instance.

## Market view — installable catalog

- `marketCatalog` (`ObjectList`, `platform:Market.catalog`): The merged installable catalog of every configured source (read param `source` from `catalogSource` state: `all` / `public` / `private`, `search` from `catalogSearch`, `kind` from `catalogKind`). Per-source failures render as the list's built-in `panelRecordQuery` diagnostics line. Rows carry owner `valueLabels`/`tones` for `kind`, `source`, `compatible`, `status` and the `installedSummary` installation fact. Row selection writes `selectedCatalogEntry` and opens the detail flow.
- `catalogHeader` (`ObjectHeader`, `platform:Market.catalogEntry` on the selected entry, `version` param from `selectedCatalogVersion`): Draws the release title, package id and status badge, and publishes the owner record outputs (`source`, `packageId`, `version`, `installSupported`, `canChange`, `hasOtherVersions`, …) consumed by the install form and the versions collapse.
- `catalogSummary` (`ObjectSummary`, same read, `layout: "article"`): Draws the release description as reading prose with provided-product tags plus the source, kind, version, platform range, compatibility, installation and maintainer fields.
- `catalogVersions` (`ObjectList`, `platform:Market.catalogVersions` on the selected entry, no params): Mounted lazily inside the collapsed "other versions" `<details>` area, only when the `catalogHeader.hasOtherVersions` output is true and the reader has opened the collapse once. Picking a row mirrors its version into the scalar `selectedCatalogVersion` state — the single version choice shared by the detail, the install form and the offline plan.
- `sourceInstallForm` (`ObjectForm`, `createForm` bound to `platform:Market.prepareSource`): Mounted only when the reader opens the install action. `source`/`packageId` come from `catalogHeader` outputs, `version` from `selectedCatalogVersion`.
- `sourceInstallBtn` (`OperationButton`, `market.applySource`, `draft: "sourceInstallForm"`, "install and publish" label): Submits the prepared catalog install draft.
- `offlinePlanForm` (`ObjectForm`, `platform:Market.catalogPlan` on the selected entry, `version` param from `selectedCatalogVersion`, `mode: "edit"`): Mounted only when the reader opens the download action; exposes the target platform version per the owner form.
- `downloadBundleBtn` (`OperationButton`, `market.downloadBundle`, `draft: "offlinePlanForm"`, empty `parameters.fields`): Downloads the outer ZIP of verified inner artifacts; the successful download discards the plan draft.

## Market view — installed inventory

- `marketInventory` (`ObjectList`, `platform:Market.inventory`): Lists installations with owner `subtitle` distinguishing multiple instances of one package. Row actions:
  - `upgrade` (local): Opens the upgrade dialog hosting `upgradeForm` and `upgradeApplyBtn`; availability follows `upgradeApplyBtn.applySource`.
  - `upgradeFile` (local): Opens the shared file dialog with `activeInstanceId` set; availability follows `marketUpgradeApply.apply`.
  - `localMaintenance` (`market.localMaintenance` row operation): Owner availability decides visibility per row (`canChange`, `appId`, `canMaintain` facts).
  - `uninstall` (local): Opens the uninstall confirmation dialog; availability follows `marketUninstall.uninstall`.
- `upgradeForm` (`ObjectForm`, `createForm` bound to `platform:Market.prepareUpgrade`, `instanceId` from `activeInstanceId`) and `upgradeApplyBtn` (`OperationButton`, `market.applySource`, `draft: "upgradeForm"`, "confirm upgrade" label): Direct instance upgrade across all configured sources, keeping valid inputs and grants.
- `uninstallPreflight` (`ObjectList`, `platform:Market.uninstallPreflight`, `instanceId` from `activeInstanceId`): One confirmation dialog listing what will be removed (products, grants), blocking references with `resolution` text and clickable `location` `EntryLink` columns, and non-blocking impacts; the read's own `diagnostics` line summarizes blockers or preserved shared products.
- `marketUninstall` (`OperationButton`, `market.uninstall`, `operationParams.instanceId` from `activeInstanceId`, danger): Confirms removal; the Java owner adjudicates live references.

## State

Public deep-link state: `category`, `search`, `view` (`gallery` / `market`), `marketTab` (`installable` / `installed`), `catalogSearch`, `catalogKind`, `catalogSource`, `selectedCatalogEntry`, `selectedCatalogVersion`. Session-only state: `maintained`, `activeInstanceId`, `exportApp`, `exportAppId`. Flow visibility (dialogs, the install/offline action sections, the versions collapse) is script-local and never deep-linked.
