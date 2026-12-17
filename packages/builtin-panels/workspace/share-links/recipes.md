# Share links management

This built-in panel (`builtin-product-share-links`) serves `/home/share-links` under the personal workspace (`home`) and lets signed-in domain members view and revoke application share links.

- `mineLinks` (`ObjectList`, `platform:ApplicationShareLink.list` with `scope: "mine"`): Lists share links created by the signed-in member and offers inline `applicationShareLink.revoke` (`params.id = { row: "primaryKey" }`) on active links.
- `domainLinks` (`ObjectList`, `platform:ApplicationShareLink.list` with `scope: "domain"`): Lists all share links in the current domain with the creator column; visibility of the **My shares / All in domain** switcher is driven solely by the backend read admission (`ready` / `empty` vs `forbidden`).
