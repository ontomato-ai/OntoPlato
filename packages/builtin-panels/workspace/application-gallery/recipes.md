# Application Gallery & Market Panel Recipes

This panel combines the workspace Application Gallery with domain Market Management and Application Export & Maintenance, assembled strictly from official SDK components (rulings 1371 & 1372).

## Members

- `applications` (`ObjectList`, `platform:Application.available`): Preserved default gallery showing available applications and enabled agents with category filtering (`all`, `business`, `agents`, `build`, `admin`), search, favorites, and app-owned agents.
- `marketAccess` (`InfoBanner`, `platform:Market.access`, `hideWhenEmpty: true`): Reads `canRead` and `canChange` outputs without drawing a banner when empty; surfaces read failures in place.
- `marketInventory` (`ObjectList`, `platform:Market.inventory`): Lists domain installations with `id`, `version`, `sourceLevel`, `acquisition`, `platformRange`, and `products`. Row actions follow owner availability: `upgrade` (`marketApply.apply`), `localMaintenance` (`market.localMaintenance`), and `uninstall` (`marketUninstall.uninstall`). Readers with only `market.change` see the owner's standard forbidden refusal on inventory while still able to open file installation.
- `marketPackages` (`FileUploadControl`, stage-only `upload` anchored on `marketApply.apply` at `/packages`): Stages 1–16 ZIP archives (up to 256 MiB total) and publishes opaque `receipts` output (`upload-receipts`).
- `installForm` (`ObjectForm`, `createForm` bound to `platform:Market.prepare`): Mounted only when `marketPackages.receipts` is non-empty, separated by `SectionGroup`. Accepts `packages` from `marketPackages.receipts` and optional `instanceId` from `upgradeInstanceId`; re-reads automatically on `refreshOnChange` fields.
- `marketApply` (`OperationButton`, `market.apply`, `draft: "installForm"`): Submits the prepared form draft; owner refusals render on `installForm`.
- `uninstallPreflight` (`ObjectList`, `platform:Market.uninstallPreflight`) & `marketUninstall` (`OperationButton`, `market.uninstall`): Mounted when `uninstallInstanceId` is set, showing blocking references/impacts with `EntryLink` locations before confirming removal.
- `maintainableApps` (`ObjectList`, `platform:Application.query` with `scope="maintainable"`), `exportForm` (`ObjectForm`, `platform:Application.marketExport`), and `marketExport` (`OperationButton`, `market.exportApplication` via `readOperationInputs`): Lists maintainable applications distinguishing market-managed vs local maintenance, supports transferring managed apps to local maintenance, and exports publishable ZIP packages.
