# User attributes recipes

User attributes derived from an ontology class: when permissions are checked, a member's value is looked up in the source class by the member's account. Row rules and metric or function parameters reference one as `{{principal.<attribute name>}}`. Account fields are chosen directly in rules, and attributes stored on members are filled in on the member page; neither is defined here.

## Browse user attributes

1. Open the User attributes entry of permission management.
2. Enter a keyword and press Enter or click Query to filter by attribute name (`platform:PermissionAttribute.query`).

## Create a user attribute

1. Click **Create user attribute** in the page header.
2. Fill in the attribute name and choose the source class; the match and value field choices follow the class and only list its text fields. Choose the account field (login name or user ID) and whether matching ignores case.
3. Click **Create** to save via `platform:PermissionAttribute.save`. A refusal is shown under the field it is about, such as a reserved or duplicate name, members still storing values under the name, or a field that is not text.

## Edit a user attribute

1. Click the attribute's row to open its form.
2. Change the source class, fields, account field or matching, then click **Save**. The attribute name cannot change; to rename, delete the attribute and create a new one.

## Delete a user attribute

1. Open the `···` overflow menu on the attribute's row and click **Delete** (`permissionAttributes.delete`).
2. The confirmation states what happens to the rules that reference it: a condition using it gets no value and can only let fewer rows through, and metrics or functions bound to it refuse to run.

## Who can change user attributes

Only domain administrators or members with full data access, who also hold the management operation `members.permission-attributes.define`, can create, edit or delete. Anyone else who can open the page sees Create, Save and Delete disabled with the owner's reason, and the form read-only.
