import { createApp, h } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import { afterEach, describe, expect, it } from "vitest";
import type { ObjectPermissionChangeInput, ObjectPermissionDetail } from "@ontomato/contracts/object-policy-access";
import ObjectPermissions from "../../../../../packages/apps-sdk/src/base/ObjectPermissions.vue";

const BASE_LABELS: Record<string, string> = {
  intro: "Unified permissions",
  readOnlyNotice: "Read-only view",
  colAudience: "Audience",
  colPermission: "Permission",
  colImpact: "Impact",
  colActions: "Actions",
  domainWide: "Everyone in domain",
  notOpen: "Not open",
  editOnlyDomainHint: "Edit-only objects cannot be opened to everyone in domain",
  author: "Author",
  authorAutomatic: "Automatic",
  policy: "Policy",
  addToPolicy: "Add to policy",
  addToPolicyTitle: "Add {name} to policy",
  selectPolicy: "Policy",
  selectPermission: "Permission",
  actionExecuteLabel: "Execute",
  actionEditLabel: "Edit",
  scopeClassPlaceholder: "Class",
  scopeFieldPlaceholder: "Field",
  remove: "Remove",
  cancel: "Cancel",
  confirm: "Confirm",
  noRoles: "No roles",
  peopleCount: "{count} people",
  allPeopleCount: "All {count} people",
  usedByEntries: "Used by {entries}",
  allPoliciesGranted: "All policies already include this object.",
};

let cleanup: (() => void) | null = null;

afterEach(() => {
  cleanup?.();
  cleanup = null;
  document.body.innerHTML = "";
});

function mountStandalone(detail: ObjectPermissionDetail) {
  const changes: ObjectPermissionChangeInput[] = [];
  const openedPolicies: string[] = [];
  const container = document.createElement("div");
  document.body.appendChild(container);
  const i18n = createI18n({ legacy: false, locale: "en", messages: { en: {} } });
  const app = createApp({
    render: () =>
      h(ObjectPermissions, {
        detail,
        onChange: (payload: ObjectPermissionChangeInput) => changes.push(payload),
        onOpenPolicy: (policyId: string) => openedPolicies.push(policyId),
      }),
  });
  app.use(i18n).use(ElementPlus).mount(container);
  cleanup = () => {
    app.unmount();
    container.remove();
  };
  return { container, changes, openedPolicies };
}

describe("ObjectPermissions shared component", () => {
  it("renders action two-dimensional execute+scope+edit controls and emits structured changes", async () => {
    const detail: ObjectPermissionDetail = {
      kind: "ACTION",
      kindLabel: "Action",
      id: "act-close-order",
      name: "Close Order",
      canManage: true,
      fixedDistribution: false,
      kindDescriptor: {
        kind: "ACTION",
        label: "Action",
        action: true,
        supportsDomainWide: true,
        creatable: true,
        levels: [{ id: "EDIT", label: "Edit" }],
      },
      scopes: [
        { id: "all", label: "All records" },
        { id: "initiated_by_self", label: "Initiated by self" },
      ],
      labels: BASE_LABELS,
      domainWide: {
        supported: true,
        enabled: false,
        level: null,
        levelLabel: "Not open",
        scope: null,
        affectedUserCount: 0,
        hint: null,
      },
      authorRow: {
        authors: [{ id: "u-1", name: "Alice" }],
        levelLabel: "Edit",
        userCount: 1,
      },
      platformBuiltinRow: null,
      policies: [
        {
          policyId: "pol-sales",
          policyName: "Sales Policy",
          level: null,
          levelLabel: "Execute (All records)",
          execute: true,
          scope: { kind: "all" },
          scopeLabel: "All records",
          edit: false,
          roles: [{ id: "r-1", name: "Sales Rep" }],
          affectedUserCount: 6,
          entries: [{ id: "sales/orders", label: "Orders" }],
        },
      ],
      candidatePolicies: [
        { id: "pol-ops", name: "Ops Policy", roles: [{ id: "r-2", name: "Ops" }], affectedUserCount: 3 },
      ],
      actionTarget: { className: "SalesOrder", keyField: "ownerId" },
    };

    const { container, changes, openedPolicies } = mountStandalone(detail);
    expect(container.textContent).toContain("Everyone in domain");
    expect(container.textContent).toContain("Author");
    expect(container.textContent).toContain("Alice");
    expect(container.textContent).toContain("Sales Policy");
    expect(container.textContent).toContain("Used by Orders");

    // Clicking policy name emits openPolicy.
    container.querySelector<HTMLButtonElement>(".sdk-obj-perm-policy-link")!.click();
    expect(openedPolicies).toEqual(["pol-sales"]);

    // Enable domain-wide execution on the action -> emits setDomainWide with explicit scopes.
    const executeBtn = [...container.querySelectorAll<HTMLButtonElement>(".sdk-obj-perm-fixed-row .sdk-obj-perm-seg-btn")]
      .find((btn) => btn.textContent?.trim() === "Execute")!;
    executeBtn.click();
    expect(changes).toContainEqual({
      kind: "ACTION",
      id: "act-close-order",
      action: "setDomainWide",
      enabled: true,
      scopes: [{ kind: "all" }],
    });

    // Toggling Edit on an existing action policy sends ONLY `edit` without touching execute/scopes.
    const editCheckbox = [...container.querySelectorAll<HTMLInputElement>("tbody tr input[type='checkbox']")].at(-1)!;
    editCheckbox.click();
    expect(changes).toContainEqual({
      kind: "ACTION",
      id: "act-close-order",
      action: "setPolicyGrant",
      policyId: "pol-sales",
      edit: true,
    });

    // Open Add-to-policy dialog and confirm default Execute+all scope on Ops Policy.
    const addBtn = [...container.querySelectorAll<HTMLButtonElement>(".sdk-obj-perm-footer button")][0]!;
    addBtn.click();
    await Promise.resolve();
    const confirmBtn = [...document.body.querySelectorAll<HTMLButtonElement>(".el-dialog__footer button")]
      .find((btn) => btn.textContent?.trim() === "Confirm")!;
    confirmBtn.click();
    expect(changes).toContainEqual({
      kind: "ACTION",
      id: "act-close-order",
      action: "setPolicyGrant",
      policyId: "pol-ops",
      execute: true,
      scopes: [{ kind: "all" }],
    });
  });

  it("renders fixedDistribution objects as platform built-in without domain-wide row or add button", () => {
    const detail: ObjectPermissionDetail = {
      kind: "PANEL",
      kindLabel: "Panel",
      id: "builtin-panel",
      name: "System Panel",
      canManage: true,
      fixedDistribution: true,
      kindDescriptor: {
        kind: "PANEL",
        label: "Panel",
        action: false,
        supportsDomainWide: true,
        creatable: true,
        levels: [{ id: "USE", label: "Use" }, { id: "EDIT", label: "Edit" }],
      },
      scopes: [],
      labels: BASE_LABELS,
      domainWide: {
        supported: false,
        enabled: false,
        level: null,
        levelLabel: "Not open",
        scope: null,
        affectedUserCount: 0,
        hint: null,
      },
      authorRow: null,
      platformBuiltinRow: { label: "Platform built-in", levelLabel: "Always available" },
      policies: [],
      candidatePolicies: [],
      actionTarget: null,
    };

    const { container } = mountStandalone(detail);
    expect(container.textContent).not.toContain("Everyone in domain");
    expect(container.textContent).toContain("Platform built-in");
    expect(container.textContent).toContain("Always available");
    expect(container.querySelector(".sdk-obj-perm-footer")).toBeNull();
  });

  it("renders edit-only objects with domain-wide hint and single-level tag, and hides controls in read-only mode", () => {
    const detail: ObjectPermissionDetail = {
      kind: "APPLICATION",
      kindLabel: "Application",
      id: "app-sales",
      name: "Sales App",
      canManage: false,
      fixedDistribution: false,
      kindDescriptor: {
        kind: "APPLICATION",
        label: "Application",
        action: false,
        supportsDomainWide: false,
        creatable: true,
        levels: [{ id: "EDIT", label: "Edit" }],
      },
      scopes: [],
      labels: BASE_LABELS,
      domainWide: {
        supported: false,
        enabled: false,
        level: null,
        levelLabel: "Not open",
        scope: null,
        affectedUserCount: 0,
        hint: "Edit-only objects cannot be opened to everyone in domain",
      },
      authorRow: null,
      platformBuiltinRow: { label: "Platform built-in", levelLabel: "Edit" },
      policies: [
        {
          policyId: "pol-admin",
          policyName: "Admins",
          level: "EDIT",
          levelLabel: "Edit",
          execute: false,
          edit: false,
          scope: null,
          roles: [{ id: "r-admin", name: "Admin" }],
          affectedUserCount: 2,
          entries: [],
        },
      ],
      candidatePolicies: [],
      actionTarget: null,
    };

    const { container } = mountStandalone(detail);
    expect(container.textContent).toContain("Read-only view");
    expect(container.textContent).toContain("Edit-only objects cannot be opened to everyone in domain");
    expect(container.textContent).toContain("Platform built-in");
    expect(container.querySelector(".sdk-obj-perm-seg")).toBeNull();
    expect(container.querySelector(".sdk-obj-perm-footer")).toBeNull();
  });
});
