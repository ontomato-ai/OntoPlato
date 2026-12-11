import { computed, createApp, h, nextTick, ref } from "vue";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ObjectPermissionChangeInput, ObjectPermissionDetail } from "@ontomato/contracts/object-policy-access";
import { panelContextKey, projectionKey } from "@ontomato/panel-runtime/core/context";
import { panelMemberKey } from "@ontomato/panel-runtime/core/member";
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

  it("treats built-in objects uniformly with domain-wide and policy controls limited to Use only", () => {
    const detail: ObjectPermissionDetail = {
      kind: "PANEL",
      kindLabel: "Panel",
      id: "builtin-panel",
      name: "System Panel",
      canManage: true,
      fixedDistribution: false,
      kindDescriptor: {
        kind: "PANEL",
        label: "Panel",
        action: false,
        supportsDomainWide: true,
        creatable: false,
        levels: [{ id: "USE", label: "Use" }],
      },
      scopes: [],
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
      authorRow: null,
      platformBuiltinRow: null,
      policies: [
        {
          policyId: "pol-users",
          policyName: "Standard Users",
          level: "USE",
          levelLabel: "Use",
          execute: false,
          edit: false,
          scope: null,
          roles: [{ id: "r-user", name: "User" }],
          affectedUserCount: 10,
          entries: [{ id: "home/welcome", label: "Welcome" }],
        },
      ],
      candidatePolicies: [
        { id: "pol-ops", name: "Ops Policy", roles: [{ id: "r-ops", name: "Ops" }], affectedUserCount: 3 },
      ],
      actionTarget: null,
    };

    const { container } = mountStandalone(detail);
    expect(container.textContent).toContain("Everyone in domain");
    expect(container.textContent).not.toContain("Platform built-in");
    expect(container.textContent).not.toContain("Always available");
    // Domain-wide row exposes Not open / Use; policy row stays single-level Use tag; Add-to-policy button is shown.
    expect(container.querySelector(".sdk-obj-perm-footer")).not.toBeNull();
    const policyRow = [...container.querySelectorAll("tbody tr")].at(-1)!;
    expect(policyRow.querySelector(".sdk-obj-perm-seg")).toBeNull();
    expect(policyRow.textContent).toContain("Use");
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
      platformBuiltinRow: null,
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
    expect(container.textContent).not.toContain("Platform built-in");
    expect(container.querySelector(".sdk-obj-perm-seg")).toBeNull();
    expect(container.querySelector(".sdk-obj-perm-footer")).toBeNull();
  });

  it("refreshes the entire permissions table from the owner after toggling domain-wide or updating a policy row", async () => {
    const initialDetail: ObjectPermissionDetail = {
      kind: "PANEL",
      kindLabel: "Panel",
      id: "panel-sales",
      name: "Sales Panel",
      canManage: true,
      fixedDistribution: false,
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
          level: "USE",
          levelLabel: "Use",
          execute: false,
          edit: false,
          scope: null,
          roles: [{ id: "r-1", name: "Sales Rep" }],
          affectedUserCount: 6,
          entries: [],
        },
      ],
      candidatePolicies: [],
      actionTarget: null,
    };

    const detailState = ref({ status: "ready" as const, value: initialDetail });
    let ownerSnapshot: ObjectPermissionDetail = initialDetail;
    const refreshCalls: Array<string | undefined> = [];
    const dispatchCalls: unknown[] = [];

    const memberContext = {
      key: "permissions",
      projection: {
        id: "proj-permissions",
        componentId: "@ontomato/sdk:ObjectPermissions",
        data: { detail: { source: { object: { input: "selected" } }, read: "objectPermissions" } },
        operations: { change: { operation: { kind: "PlatformOperation", id: "permissionPolicies.changeObjectPermission" } } },
        config: {},
      },
      inputs: computed(() => ({})),
      data: {
        use: () => detailState,
        refresh: vi.fn((name?: string) => {
          refreshCalls.push(name);
          detailState.value = { status: "ready", value: ownerSnapshot };
        }),
      },
      operations: computed(() => ({
        status: "ready",
        value: {
          change: {
            kind: "action",
            handlerRef: "permissionPolicies.changeObjectPermission",
            label: "Change object permission",
            effect: "write",
            target: { source: "none" },
            inputSchema: {
              type: "object",
              properties: {
                kind: { type: "string" },
                id: { type: "string" },
                action: { type: "string" },
                enabled: { type: "boolean" },
                policyId: { type: "string" },
                level: { type: "string" },
              },
            },
            resultSchema: {},
            batch: false,
          },
        },
      })),
    };

    const panelContext = {
      manifest: { state: {}, members: { permissions: { target: { projectionId: "proj-permissions" } } } },
      notify: vi.fn(),
      navigate: vi.fn(),
      instance: {
        instanceId: "inst-1",
        isDisposed: () => false,
        state: { values: computed(() => ({})) },
        operationIdOf: (slot: string, name: string) => `${slot}.${name}`,
        memberPathOf: (slot: string) => [{ member: slot }],
        setMemberOutput: vi.fn(),
        refreshObjects: vi.fn(),
        writeOperation: vi.fn(async (_operationId: string, request: { call: { input: Record<string, unknown> } }) => {
          const input = request.call.input;
          dispatchCalls.push(input);
          if (input.action === "setDomainWide") {
            ownerSnapshot = {
              ...ownerSnapshot,
              domainWide: {
                ...ownerSnapshot.domainWide,
                enabled: true,
                level: "USE",
                levelLabel: "Use",
                affectedUserCount: 12,
              },
            };
          } else if (input.action === "setPolicyGrant") {
            ownerSnapshot = {
              ...ownerSnapshot,
              policies: ownerSnapshot.policies.map((row) =>
                row.policyId === input.policyId
                  ? { ...row, level: "EDIT", levelLabel: "Edit", affectedUserCount: 9 }
                  : row,
              ),
            };
          }
          return {
            decision: "confirm",
            named: {},
            response: {
              kind: "dispatched",
              outcome: { kind: "success", data: { changed: true } },
            },
          };
        }),
      },
    };

    const container = document.createElement("div");
    document.body.appendChild(container);
    const i18n = createI18n({ legacy: false, locale: "en", messages: { en: {} } });
    const app = createApp({
      setup() {
        return () => h(ObjectPermissions);
      },
    });
    app.provide(panelContextKey, panelContext as never);
    app.provide(projectionKey, { slot: "permissions", projection: memberContext.projection } as never);
    app.provide(panelMemberKey, () => memberContext as never);
    app.use(i18n).use(ElementPlus).mount(container);
    cleanup = () => {
      app.unmount();
      container.remove();
    };

    // Initial state: domain-wide is not open and shows "—".
    const domainRow = () => container.querySelector<HTMLTableRowElement>("tbody tr.sdk-obj-perm-fixed-row")!;
    expect(domainRow().querySelector(".sdk-obj-perm-impact")!.textContent?.trim()).toBe("—");

    // 1. Toggle domain-wide to Use -> refreshes from owner and updates active state + impact column.
    const useBtn = [...domainRow().querySelectorAll<HTMLButtonElement>(".sdk-obj-perm-seg-btn")]
      .find((btn) => btn.textContent?.trim() === "Use")!;
    useBtn.click();
    await vi.waitFor(() => {
      expect(refreshCalls).toEqual(["detail"]);
    });
    await nextTick();

    expect(domainRow().querySelector(".sdk-obj-perm-impact")!.textContent?.trim()).toBe("All 12 people");
    expect(useBtn.classList.contains("is-active")).toBe(true);

    // 2. Change policy row tier to Edit -> refreshes from owner and updates active tier + impact column.
    const policyRow = () => [...container.querySelectorAll<HTMLTableRowElement>("tbody tr")].at(-1)!;
    const editBtn = [...policyRow().querySelectorAll<HTMLButtonElement>(".sdk-obj-perm-seg-btn")]
      .find((btn) => btn.textContent?.trim() === "Edit")!;
    editBtn.click();
    await vi.waitFor(() => {
      expect(refreshCalls).toEqual(["detail", "detail"]);
    });
    await nextTick();

    expect(editBtn.classList.contains("is-active")).toBe(true);
    expect(policyRow().querySelector(".sdk-obj-perm-impact")!.textContent).toContain("9 people");
    expect(dispatchCalls).toHaveLength(2);
  });
});
