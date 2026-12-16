# Application gallery & market

Use this panel to browse applications and agents available to the current user, pin or unpin shortcuts in the personal workspace, and—when authorized—manage market installations, install or upgrade packages from ZIP files, uninstall unused instances, export maintainable applications, or transfer managed applications to local maintenance.

## Common tasks

1. **Switch views**:
   - Set public state `view` to `gallery` (applications and agents), `market` (domain installations and package lifecycle, visible with `market.read` or `market.change`), or `maintain` (maintainable applications for export and local-maintenance transfer).
2. **Filter gallery by category or keyword**:
   - Set public state `category` to one of `all`, `business`, `agents`, `build`, or `admin`.
   - Set public state `search` to filter applications and agents by localized name or description.
3. **Pin or unpin an application or agent**:
   - Locate the target `platform:Application` or `platform:AgentDefinition` row in `applications`.
   - Call `applications.favorite` with `rowKey` (`<className>:<primaryKey>`) to pin it to the user's personal workspace, or `applications.unfavorite` to remove it.
4. **Install, upgrade, uninstall, export, or transfer**:
   - File selection for installing or upgrading packages (`market.inspectPackages`, `market.preflight`, `market.apply`) is human-operated on the page.
   - Confirm destructive or state-changing operations (`market.apply`, `market.uninstall`, `market.localMaintenance`) with the user before executing.
