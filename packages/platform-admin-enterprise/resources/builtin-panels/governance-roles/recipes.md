# Roles catalog recipes

## Browse and search roles

1. Open the Roles catalog entry.
2. Enter a keyword in the search field and press Enter or click Query to filter roles via `platform:Role.query`.
3. Click any role row to open its detail page (`<detailPath>?selected=<roleId>`, wired by the hosting application entry).

## Create a role

1. Click **Create role** in the page header.
2. Fill in the role name and optional description (`/roleName`, `/roleDesc`).
3. Click **Create** to save via `platform:Role.save`; the panel navigates directly to the new role's detail page to assign permission policies and members.

## Delete a role

1. Open the `···` overflow menu on the role's row and click **Delete**.
2. Reserved roles (built-in administrator and domain member) and roles still bound to users or organization grants are disabled with the owner-provided reason shown in the menu and tooltip.
