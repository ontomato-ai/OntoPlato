# Application Gallery & Market Panel Recipes

This panel combines the workspace Application Gallery with the simplified Market experience in exactly two views — "gallery" and "market" — assembled strictly from official SDK components (rulings 1371 & 1372).

## Members

- `applications` (`ObjectList`, `platform:Application.available`): Preserved default gallery showing available applications and enabled agents with category filtering (`all`, `business`, `agents`, `build`, `admin`), search, favorites, and app-owned agents.
- `marketAccess` (`InfoBanner`, `platform:Market.access`, `hideWhenEmpty: true`): Reads `canRead`, `canChange`, `publicConfigured` and `privateConfigured` outputs without drawing a banner when empty; surfaces read failures in place. The private source filter only renders when `privateConfigured` is true.
- `marketCatalog` (`ObjectList`, `platform:Market.catalog`): The merged installable catalog of every configured source (read param `source` from `catalogSource` state: `all` / `public` / `private`, `search` from `catalogSearch`, `kind` from `catalogKind`). Per-source failures render as the list's built-in `panelRecordQuery` diagnostics line. Rows carry owner `valueLabels`/`tones` for `kind`, `source`, `compatible`, `status` and the `installedSummary` installation fact.
- `marketInventory` (`ObjectList`, `platform:Market.inventory`): Lists domain installations with `id`, `version`, `sourceLevel`, `acquisition`, `platformRange`, and `products`; owner `subtitle` distinguishes multiple instances of one package.
- `marketPackages` (`FileUploadControl`, stage-only `upload` anchored on `marketApply.apply` at `/packages`): Stages 1–16 ZIP archives (up to 256 MiB total, offline bundle archives accepted directly) and publishes opaque `receipts` output (`upload-receipts`). Placed inside the file install dialog.
- `installForm` (`ObjectForm`, `createForm` bound to `platform:Market.prepare`): Mounted only when `marketPackages.receipts` is non-empty, separated by `SectionGroup` inside the dialog. Accepts `packages` from `marketPackages.receipts` and optional `instanceId` from `activeInstanceId` (null for plain installs); re-reads automatically on `refreshOnChange` fields.
- `marketApply` (`OperationButton`, `market.apply`, `draft: "installForm"`): Submits the prepared form draft ("install and publish"); owner refusals render on `installForm`.
