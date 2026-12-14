import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type PanelRecord } from "@ontomato/contracts/panel-projection";
import {
  FILL_POLICY_ENTRY_GAPS,
  GRANT_MEMBER_ACCESS,
  INSPECT_MEMBER_ACCESS,
  INSPECT_POLICY_ACCESS,
  PERMISSION_POLICY,
  READ_MEMBER_ACCESS_CONTEXT,
  USER,
} from "@ontomato/contracts/platform-object-types";
import { resetBuiltinProductsRegistry, setBuiltinProductsRegistry } from "../../../infrastructure/builtin-product-registry";
import { backendPost } from "../../../utils/backend-client";
import { registeredPanelOperation, type PanelOperationHost } from "../../product-panels/server-operations";
import { assistantStore, type AgentRow } from "../../assistant/store";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { presentPolicyForm } from "../panel-reads";
import {
  computePolicyEntryCompanionChanges,
  fillPolicyEntryGaps,
  inspectPolicyAccess,
  policyFormEntryFacts,
  readPolicyListEntryGaps,
} from "../policy-access";

vi.mock("../../../utils/backend-client", async original => ({
  ...(await original<typeof import("../../../utils/backend-client")>()),
  backendPost: vi.fn(),
}));
const registeredDependencies = vi.hoisted(() => vi.fn());
vi.mock("../../product-panels/entry-dependencies", () => ({
  readRegisteredEntryDependencies: registeredDependencies,
}));
vi.mock("../../product-panels/component-catalogue", () => ({
  readReleasedAuthorComponents: async () => new Map([["@ontomato/sdk:ObjectList", { label: "Object list component" }]]),
}));
const listStoredProductsMock = vi.hoisted(() => vi.fn());
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...(await original<typeof import("../../../infrastructure/product-storage-client")>()),
  listStoredProducts: listStoredProductsMock,
}));
vi.mock("../../assistant/skills", () => ({}));
vi.mock("../../assistant/store", async original => {
  const store = await original<typeof import("../../assistant/store")>();
  return { ...store, assistantStore: { ...store.assistantStore, channelAgents: vi.fn() } };
});

const viewer = { token: "viewer-token", apiKey: "viewer-key", locale: "en", headers: { "X-Domain-Id": "domain-1" } };
const domainId = "domain-1";
const policyId = "policy-1";
const entryId = "Shop:orders";
const detailId = "object-detail:Order";
const scope = { kind: "self_organization", className: "Order", field: "organization" };
const entries = [
  { entryId, appId: "Shop", appLabel: "Shop", useId: "orders", label: "Orders", panelIds: ["orders-panel"], agentIds: ["preset-agent", "custom-agent"], entryEntitlement: true },
];
const rootFacts = {
  policyId,
  canManage: true,
  manageRefusal: null,
  entries,
  targetPolicyRoleIds: ["role-1", "role-2"],
  grantRestrictions: {},
  existingGrants: [
    { policyId, kind: "ENTRY", id: entryId, verb: "ENTER", scope: null },
    { policyId, kind: "PANEL", id: "orders-panel", verb: "USE", scope: null },
    { policyId, kind: "ACTION", id: "standalone", verb: "EXECUTE", scope },
    { policyId, kind: "ACTION", id: "step-only", verb: "EXECUTE", scope },
  ],
  grantsByPolicy: {
    [policyId]: [
      { policyId, kind: "ENTRY", id: entryId, verb: "ENTER", scope: null },
      { policyId, kind: "PANEL", id: "orders-panel", verb: "USE", scope: null },
      { policyId, kind: "ACTION", id: "standalone", verb: "EXECUTE", scope },
      { policyId, kind: "ACTION", id: "step-only", verb: "EXECUTE", scope },
    ],
  },
  restrictionsByPolicy: { [policyId]: {} },
  publishedActions: [
    { id: "standalone", name: "Submit order", targetClass: "Order", targetKeyField: "orderId" },
    { id: "step-only", name: "Approve order" },
  ],
  workflowStepActions: [
    { actionId: "step-only", workflowId: "approval", workflowName: "Approval", version: 2, stepNo: 1 },
    { actionId: "standalone", workflowId: "approval", workflowName: "Approval", version: 2, stepNo: 2 },
    { actionId: "unrelated", workflowId: "other", workflowName: "Other", version: 1, stepNo: 1 },
  ],
  objectNames: {
    METRIC: { "metric-orders": "Order total" },
    READ_FUNCTION: { "fn-order-stats": "Order stats" },
  },
  scopes: [
    { id: "all", label: "All data" },
    { id: "initiated_by_self", label: "Initiated by self" },
    { id: "assigned_to_self", label: "Assigned to self" },
    { id: "self_organization", label: "Own organization" },
    { id: "self_subtree", label: "Own organization and sub-organizations" },
    { id: "self_descendants", label: "Sub-organizations only" },
  ],
};

const post = vi.mocked(backendPost);
const json = (data: unknown) => ({
  text: JSON.stringify(data), status: 200, statusText: "OK", headers: new Headers(),
});
function structuredField(record: PanelRecord, field: string) {
  expect(record.fields[field]).toMatchObject({ kind: "json" });
  return (record.fields[field] as { value: unknown }).value;
}

beforeEach(() => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "service-token");
  setBuiltinProductsRegistry(
    new Map([["builtin-product-orders", {
      name: "Builtin orders", description: "", visibility: "platform",
      manifest: { state: {}, members: {} }, content: { html: "<div />" },
    }]]),
    new Map(),
  );
  const nowIso = new Date(0).toISOString();
  listStoredProductsMock.mockReset().mockImplementation(async ({ kind }: { kind: string }) => {
    if (kind === "OBJECT_DETAIL") {
      return {
        items: [{
          domainId, kind: "OBJECT_DETAIL", id: "Order", ownerId: "panel-owner", name: "Order", status: "ACTIVE",
          revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso, definition: { panelId: "order-detail" },
        }],
        total: 1, nextCursor: null,
      };
    }
    if (kind === "PANEL") {
      return {
        items: [{
          domainId, kind: "PANEL", id: "orders-panel", ownerId: "panel-owner", name: "Orders panel", status: "ACTIVE",
          revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso, definition: { name: "Orders panel" },
        }],
        total: 1, nextCursor: null,
      };
    }
    if (kind === "PROJECTION") {
      return {
        items: [{
          domainId, kind: "PROJECTION", id: "order-list", ownerId: "projection-owner", name: "Order list", status: "ACTIVE",
          revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso, definition: { name: "Order list" },
        }],
        total: 1, nextCursor: null,
      };
    }
    if (kind === "COMPONENT") {
      return {
        items: [{
          domainId, kind: "COMPONENT", id: "domain-component:domain-1:order-card", ownerId: "component-owner", name: "Order card", status: "ACTIVE",
          revision: 1, storageVersion: "1", createdAt: nowIso, updatedAt: nowIso, definition: { name: "Order card" },
        }],
        total: 1, nextCursor: null,
      };
    }
    return { items: [], total: 0, nextCursor: null };
  });
  vi.mocked(assistantStore.channelAgents).mockResolvedValue([
    { id: "preset-agent", kind: "regular", name: "Assistant", owner_id: null },
    { id: "custom-agent", kind: "custom", name: "Order helper", owner_id: "agent-owner" },
    { id: "viewed-agent", kind: "custom", name: "Reviewed helper", owner_id: "agent-owner" },
  ] as AgentRow[]);
  registeredDependencies.mockReset().mockImplementation(async (_domain: string, keys: string[]) => [
    { entryKey: entryId, dependencies: [
      { objectType: "PANEL", objectKey: "orders-panel", verb: "USE" },
      { objectType: "PANEL", objectKey: "builtin-product-orders", verb: "USE" },
      { objectType: "PROJECTION", objectKey: "order-list", verb: "USE" },
      { objectType: "METRIC", objectKey: "metric-orders", verb: "USE" },
      { objectType: "COMPONENT", objectKey: "@ontomato/sdk:ObjectList", verb: "USE" },
      { objectType: "AGENT", objectKey: "preset-agent", verb: "USE" },
      { objectType: "AGENT", objectKey: "custom-agent", verb: "USE" },
      { objectType: "ACTION", objectKey: "standalone", verb: "EXECUTE" },
    ] },
    { entryKey: detailId, dependencies: [
      { objectType: "PANEL", objectKey: "order-detail", verb: "USE" },
      { objectType: "PROJECTION", objectKey: "order-list", verb: "USE" },
      { objectType: "COMPONENT", objectKey: "domain-component:domain-1:order-card", verb: "USE" },
    ] },
  ].filter(entry => !keys.length || keys.includes(entry.entryKey)));
  post.mockReset().mockImplementation(async (_name, url, body) => {
    if (url.endsWith("/entry-roots")) {
      const { entryIds } = body as { entryIds?: string[] };
      return json({
        ...rootFacts,
        entries: rootFacts.entries.filter(entry => !entryIds?.length || entryIds.includes(entry.entryId)),
      });
    }
    throw new Error("Unexpected policy request: " + url);
  });
});

afterEach(() => {
  vi.unstubAllEnvs();
  resetBuiltinProductsRegistry();
});

describe("policy access", () => {
  it("keeps an unavailable projection as a non-grantable gap even with a stored grant", async () => {
    const id = "builtin-product-retired-form";
    registeredDependencies.mockResolvedValue([{
      entryKey: entryId,
      dependencies: [
        { objectType: "PANEL", objectKey: "orders-panel", verb: "USE" },
        { objectType: "PROJECTION", objectKey: id, verb: "USE", missingTarget: true },
      ],
    }]);
    const entryRoots = { ...rootFacts, existingGrants: [
      ...rootFacts.existingGrants,
      { policyId, kind: "PROJECTION", id, verb: "USE", scope: null },
    ] };
    const form = await presentPolicyForm({
      form: {
        submitOn: "manual",
        fields: [],
        values: {
          objectCatalog: [{
            layer: "PRODUCT", kind: "PANEL", kindLabel: "Panel", id: "orders-panel",
            label: "Orders panel", builtin: false, field: "/panelGrants", levels: [],
          }],
          projectionGrants: { [id]: "use" },
        },
        errors: [],
        save: { method: "POST", path: "/panel/governance/policies/save", bodySchema: {} },
      },
      entryRoots,
    }, domainId, "en");
    expect(() => panelFormDescriptionSchema.parse(form)).not.toThrow();
    expect(form.values).toMatchObject({ entryTree: { applications: [{ entries: [{
      id: entryId,
      objects: [
        { id: "orders-panel", gap: false, grantable: true },
        {
          layer: "PRODUCT", kind: "PROJECTION", id, gap: true, grantedTier: null, grantable: false,
          field: "", restriction: "Object not found or unavailable",
        },
      ],
    }] }] } });

    post.mockResolvedValueOnce(json(entryRoots));
    await expect(fillPolicyEntryGaps(viewer, domainId, policyId, {
      entryId, objects: [{ kind: "PROJECTION", id, verb: "USE" }],
    })).rejects.toMatchObject({ code: "ENTRY_GAP_OBJECT_INVALID" });
    expect(post).toHaveBeenCalledTimes(1);
  });

  it("computes live entry usage and shows missing grants on built-in and domain objects", async () => {
    const reason = "The default domain policy cannot grant EDIT.";
    const { entryUsage, entryAccess } = await policyFormEntryFacts(
      domainId,
      { ...rootFacts, grantRestrictions: { EDIT: reason } },
      "en",
    );

    expect(entryAccess.policyId).toBe(policyId);
    expect(entryAccess.canManage).toBe(true);
    const ordersEntry = entryAccess.entries.find(item => item.entryId === entryId);
    expect(ordersEntry).toBeDefined();
    expect(ordersEntry?.granted).toBe(true);
    expect(ordersEntry?.objects).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: "order-list", verb: "USE", grantable: true, missing: true, label: "Order list" }),
      expect.objectContaining({ id: "metric-orders", verb: "USE", grantable: true, missing: true, label: "Order total" }),
      expect.objectContaining({ id: "custom-agent", verb: "USE", grantable: true, missing: true, label: "Order helper" }),
      expect.objectContaining({ id: "orders-panel", alreadyGranted: true, missing: false }),
      expect.objectContaining({ id: "standalone", alreadyGranted: true, missing: false, existingScopes: [scope] }),
      expect.objectContaining({ id: "builtin-product-orders", label: "Builtin orders", grantable: true, missing: true }),
    ]));
    expect(ordersEntry?.objects.some(c => [
      "viewed-agent", "approval", "m-def-only", "fn-def-only", "unrelated",
    ].includes(c.id))).toBe(false);
    expect(ordersEntry?.usedCount).toBe(8);
    expect(ordersEntry?.missingCount).toBe(6);
    expect(ordersEntry?.missingObjects.map(o => o.id).sort()).toEqual(["@ontomato/sdk:ObjectList", "builtin-product-orders", "custom-agent", "metric-orders", "order-list", "preset-agent"]);
    expect(ordersEntry?.missingObjects.map(o => o.label).sort()).toContain("Builtin orders");
    expect(registeredDependencies).toHaveBeenCalledWith(domainId, []);

    expect(entryUsage).toEqual(expect.arrayContaining([
      { kind: "PANEL", id: "orders-panel", entries: [{ id: entryId, label: "Orders" }] },
      { kind: "ACTION", id: "standalone", entries: [{ id: entryId, label: "Orders" }] },
      { kind: "ACTION", id: "step-only", entries: [] },
    ]));
  });

  it("computes batch policy list entry gaps for granted entries including built-ins with owner labels", async () => {
    const gaps = await readPolicyListEntryGaps(viewer, domainId, [policyId]);
    expect(gaps.get(policyId)).toEqual([
      expect.objectContaining({
        entryId,
        entryLabel: "Orders",
        usedCount: 8,
        missingCount: 6,
        missingLabels: expect.arrayContaining(["Order list", "Order helper", "Order total"]),
      }),
    ]);
    expect(gaps.get(policyId)?.[0]?.missingLabels.some(l => l.startsWith("builtin-product-"))).toBe(false);
  });

  it("uses compiled boundPanelRoot dependencies instead of unbound panel defaults", async () => {
    const boundEntryId = "Shop/bound";
    const boundRoot = {
      ...rootFacts,
      entries: [
        {
          entryId: boundEntryId,
          appId: "Shop", appLabel: "Shop",
          useId: "bound",
          label: "Bound orders",
          panelIds: ["orders-panel"],
          agentIds: [],
          entryEntitlement: true,
          boundPanelRoot: { panelId: "orders-panel", inputs: { target: { literal: "B" } }, alsoUnbound: false },
        },
      ],
      existingGrants: [{ policyId, kind: "ENTRY", id: boundEntryId, verb: "ENTER", scope: null }],
      publishedActions: [
        { id: "action-a", name: "Action A" },
        { id: "action-b", name: "Action B" },
      ],
      workflowStepActions: [],
    };
    registeredDependencies.mockResolvedValueOnce([{
      entryKey: boundEntryId,
      dependencies: [{ objectType: "ACTION", objectKey: "action-b", verb: "EXECUTE" }],
    }]);
    const { entryAccess } = await policyFormEntryFacts(domainId, boundRoot, "en");
    const entry = entryAccess.entries.find(item => item.entryId === boundEntryId);
    expect(entry?.objects.map(o => o.id)).toContain("action-b");
    expect(entry?.objects.map(o => o.id)).not.toContain("action-a");
  });

  it("enforces fillPolicyEntryGaps boundaries: canManage, granted entry, empty list no-op, and rejects out-of-gap objects", async () => {
    // 1. Non-manager is rejected with 403.
    post.mockImplementationOnce(async () => json({ ...rootFacts, canManage: false, manageRefusal: "No manage permission" }));
    await expect(fillPolicyEntryGaps(viewer, domainId, policyId, { entryId }))
      .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

    // 2. Entry not granted on this policy is rejected with 400.
    post.mockImplementationOnce(async () => json({ ...rootFacts, existingGrants: [] }));
    await expect(fillPolicyEntryGaps(viewer, domainId, policyId, { entryId }))
      .rejects.toMatchObject({ status: 400, code: "ENTRY_NOT_GRANTED" });

    // 3. Explicit empty objects list fills nothing and never calls entries:grant.
    post.mockClear();
    const emptyResult = await fillPolicyEntryGaps(viewer, domainId, policyId, { entryId, objects: [] });
    expect(emptyResult).toEqual({ policyId, entryId, grantedObjectCount: 0 });
    expect(post.mock.calls.some(([, url]) => url.endsWith("/entries:grant"))).toBe(false);

    // 4. Requesting an object outside current missing gaps is rejected instead of silently skipped.
    await expect(fillPolicyEntryGaps(viewer, domainId, policyId, {
      entryId,
      objects: [{ kind: "PANEL", id: "unrelated-panel", verb: "USE" }],
    })).rejects.toMatchObject({ status: 400, code: "ENTRY_GAP_OBJECT_INVALID" });
    await expect(fillPolicyEntryGaps(viewer, domainId, policyId, {
      entryId,
      objects: [{ kind: "PANEL", id: "orders-panel", verb: "USE" }],
    })).rejects.toMatchObject({ status: 400, code: "ENTRY_GAP_OBJECT_INVALID" });
  });

  it("computes authoritative companion adds and exclusive revocations on server", async () => {
    const secondEntryId = "Shop/customers";
    const multiRoots = {
      ...rootFacts,
      entries: [
        ...rootFacts.entries,
        { entryId: secondEntryId, appId: "Shop", appLabel: "Shop", useId: "customers", label: "Customers", panelIds: ["customer-panel"], agentIds: [], entryEntitlement: true },
      ],
      existingGrants: [
        { policyId, kind: "ENTRY", id: entryId, verb: "ENTER", scope: null },
        { policyId, kind: "PANEL", id: "orders-panel", verb: "USE", scope: null },
        { policyId, kind: "PROJECTION", id: "order-list", verb: "USE", scope: null },
        { policyId, kind: "ACTION", id: "standalone", verb: "EXECUTE", scope },
      ],
      workflowStepActions: [],
    };
    registeredDependencies.mockResolvedValueOnce([
      { entryKey: entryId, dependencies: [
        { objectType: "PANEL", objectKey: "orders-panel", verb: "USE" },
        { objectType: "PROJECTION", objectKey: "order-list", verb: "USE" },
        { objectType: "ACTION", objectKey: "standalone", verb: "EXECUTE" },
      ] },
      { entryKey: secondEntryId, dependencies: [
        { objectType: "PANEL", objectKey: "customer-panel", verb: "USE" },
        { objectType: "PROJECTION", objectKey: "order-list", verb: "USE" },
        { objectType: "PROJECTION", objectKey: "customer-list", verb: "USE" },
      ] },
    ]);
    post.mockImplementation(async (_name, url) => {
      if (url.endsWith("/entry-roots")) return json(multiRoots);
      throw new Error("Unexpected call: " + url);
    });

    // Replace orders with customers:
    // - customer-panel & customer-list are newly added (unless excluded)
    // - order-list is shared by customers -> NOT revoked and NOT re-added
    // - orders-panel & standalone (with its exact scope) are exclusively used by removed orders -> revoked
    const changes = await computePolicyEntryCompanionChanges(
      viewer, domainId, policyId, [secondEntryId],
      { excluded: [{ kind: "PROJECTION", id: "customer-list", verb: "USE" }] },
    );
    expect(changes.add).toEqual([{ kind: "PANEL", id: "customer-panel", verb: "USE" }]);
    expect(changes.remove).toEqual(expect.arrayContaining([
      { kind: "PANEL", id: "orders-panel", verb: "USE", scope: null },
      { kind: "ACTION", id: "standalone", verb: "EXECUTE", scope },
    ]));
    expect(changes.remove.some(item => item.id === "order-list")).toBe(false);
  });

  it("fills missing runtime objects on an entry and includes built-ins and skips already-granted items", async () => {
    const grantResult = { policyId, grantedEntryCount: 1, grantedObjectCount: 3 };
    post.mockImplementation(async (_name, url, body) => {
      if (url.endsWith("/entry-roots")) {
        const { entryIds } = body as { entryIds?: string[] };
        return json({ ...rootFacts, entries: rootFacts.entries.filter(entry => !entryIds?.length || entryIds.includes(entry.entryId)) });
      }
      if (url.endsWith("/entries:grant")) return json(grantResult);
      throw new Error("Unexpected policy request: " + url);
    });
    const filled = await fillPolicyEntryGaps(viewer, domainId, policyId, { entryId });
    expect(filled).toEqual({ policyId, entryId, grantedObjectCount: 3 });
    const grantCall = post.mock.calls.find(([, url]) => url.endsWith("/entries:grant"));
    expect(grantCall?.[2]).toMatchObject({
      policyId,
      entryIds: [],
      requireGrantedEntryId: entryId,
      acceptedObjects: expect.arrayContaining([
        { kind: "PROJECTION", id: "order-list", verb: "USE" },
        { kind: "METRIC", id: "metric-orders", verb: "USE" },
        { kind: "AGENT", id: "custom-agent", verb: "USE" },
      ]),
    });
    const acceptedIds = (grantCall?.[2] as { acceptedObjects: Array<{ id: string }> }).acceptedObjects.map(o => o.id);
    expect(acceptedIds).not.toContain("orders-panel");
    expect(acceptedIds).toContain("builtin-product-orders");
    expect(acceptedIds).not.toContain("step-only");
  });

  it("uses the batch decision to list currently missing grants", async () => {
    const actionTargets = [{ actionId: "standalone", className: "Order", objectId: "order-2", fields: { organization: "other" } }];
    const standalone = {
      kind: "ACTION", id: "standalone", verb: "EXECUTE", allowed: true,
      sources: [{ type: "policy", policyId, scope, roleIds: ["role-1"] }],
      effectiveScopes: [scope],
      targetDecisions: [{ className: "Order", objectId: "order-2", allowed: false, reason: "Outside scope" }],
    };
    post.mockResolvedValueOnce(json({ ...rootFacts, entries: [entries[0]] })).mockResolvedValueOnce(json({
      subjectId: "subject", entryId, targetPolicyId: policyId,
      targetPolicyRoleIds: ["role-1", "role-2"], subjectRoleIds: ["role-1"],
      entry: { kind: "ENTRY", id: entryId, verb: "ENTER", allowed: false, sources: [] },
      items: [
        { kind: "PROJECTION", id: "order-list", verb: "USE", allowed: false, sources: [] },
        { kind: "AGENT", id: "preset-agent", verb: "USE", allowed: false, sources: [] },
        { kind: "ACTION", id: "step-only", verb: "EXECUTE", allowed: false, sources: [{ type: "workflow_step", workflowId: "approval", version: 2, stepNo: 1 }] },
        standalone,
      ],
    }));
    const record = await inspectPolicyAccess(viewer, domainId, policyId, { subjectId: "subject", entryId, actionTargets });
    expect(post).toHaveBeenCalledWith(expect.any(String), expect.stringMatching(/\/access:inspect$/), {
      subjectId: "subject", entryId, targetPolicyId: policyId, optionalActionTargets: actionTargets,
      items: expect.arrayContaining([
        { kind: "AGENT", id: "custom-agent", verb: "USE", ownerFacts: { ownerId: "agent-owner", state: "PUBLISHED" } },
        { kind: "PANEL", id: "orders-panel", verb: "USE", ownerFacts: { ownerId: "panel-owner", state: "PUBLISHED" } },
        { kind: "PANEL", id: "builtin-product-orders", verb: "USE" },
      ]),
    }, expect.anything());
    const inspectBody = post.mock.calls.find(([, url]) => url.endsWith("/access:inspect"))?.[2] as { items: Array<{ kind: string; id: string }> };
    expect(inspectBody.items.some(item => item.kind === "COMPONENT" && item.id === "@ontomato/sdk:ObjectList")).toBe(true);
    expect(inspectBody.items.some(item => ["approval", "m-def-only", "fn-def-only"].includes(item.id))).toBe(false);
    expect(structuredField(record, "entry")).toMatchObject({ id: entryId, label: "Orders", allowed: false });
    expect(structuredField(record, "items")).toEqual(expect.arrayContaining([{ ...standalone, label: "Submit order" }]));
    expect(structuredField(record, "missingGrantableItems")).toEqual(expect.arrayContaining([{ kind: "PROJECTION", id: "order-list", verb: "USE", label: "Order list" }]));
  });

  it("dispatches registered inspectAccess and fillEntryGaps operations for the selected policy", async () => {
    const target = { kind: "object", objectType: PERMISSION_POLICY, primaryKey: policyId } as const;
    const actor = { credentials: viewer, owner: { domainId, userId: "viewer" } };
    const host: PanelOperationHost = {
      initiator: actor,
      executor: actor,
      request: vi.fn(),
      requestWorkbench: vi.fn(),
    };

    const inspectHandler = registeredPanelOperation(INSPECT_POLICY_ACCESS)?.handler;
    if (!inspectHandler || inspectHandler.effect !== "read") throw new Error("Missing inspectAccess read op");
    post.mockResolvedValueOnce(json(rootFacts));
    post.mockResolvedValueOnce(json({
      subjectId: "subject", entryId, targetPolicyId: policyId,
      targetPolicyRoleIds: ["r-sales"], subjectRoleIds: ["r-sales"],
      entry: { kind: "ENTRY", id: entryId, verb: "ENTER", allowed: true, sources: [] },
      items: [],
    }));
    expect(await inspectHandler.execute(host, { target, input: { subjectId: "subject", entryId } })).toMatchObject({
      kind: "json",
      value: { subjectId: "subject", entryId, targetPolicyId: policyId },
    });

    const fillHandler = registeredPanelOperation(FILL_POLICY_ENTRY_GAPS)?.handler;
    if (!fillHandler || fillHandler.effect !== "write" || fillHandler.kind !== "action" || fillHandler.batch || !fillHandler.targetInput)
      throw new Error("Missing fillEntryGaps write op");
    post.mockImplementation(async (_name, url) => {
      if (url.endsWith("/entry-roots")) return json({ ...rootFacts, entries: [entries[0]] });
      if (url.endsWith("/entries:grant")) return json({ policyId, grantedEntryCount: 1, grantedObjectCount: 2 });
      throw new Error("Unexpected policy request: " + url);
    });
    expect(await fillHandler.execute(host, target, { entryId }, "intent")).toMatchObject({
      kind: "success",
      data: { policyId, entryId, grantedObjectCount: 2 },
      affected: { objects: [{ objectType: PERMISSION_POLICY, primaryKey: policyId }], objectTypes: expect.arrayContaining([PERMISSION_POLICY]) },
    });
  });
});

describe("member access inspection", () => {
  const subjectId = "member-1";
  const ownPolicyId = "policy-own";
  const apiPolicyId = "policy-api";
  const foreignPolicyId = "policy-foreign";
  const businessDataPolicyId = "policy-business-data";
  const actor = { credentials: viewer, owner: { domainId, userId: "viewer" } };
  const host: PanelOperationHost = { initiator: actor, executor: actor, request: vi.fn(), requestWorkbench: vi.fn() };
  const memberTarget = { kind: "object", objectType: USER, primaryKey: subjectId } as const;

  function mockOwnerReads({ canManage }: { canManage: boolean }) {
    post.mockImplementation(async (_name, url, body) => {
      if (url.endsWith("/entry-roots")) {
        const { entryIds } = body as { entryIds: string[] };
        return json({
          ...rootFacts,
          canManage,
          entries: rootFacts.entries.filter(entry => !entryIds.length || entryIds.includes(entry.entryId)),
        });
      }
      if (url.endsWith("/workflow/subjects")) {
        return json([
          { id: subjectId, loginCode: "ada", displayName: "Ada", roleIds: ["role-1"] },
          { id: "member-2", loginCode: "bo", displayName: "Bo", roleIds: ["role-1", "role-2"] },
          { id: "member-3", loginCode: "cy", displayName: "Cy", roleIds: ["role-3"] },
        ]);
      }
      if (url.endsWith("/platform/governance/role-policies")) {
        return json({ rolePolicies: [
          { roleId: "role-1", policyId: ownPolicyId },
          { roleId: "role-2", policyId: ownPolicyId },
          { roleId: "role-2", policyId: apiPolicyId },
          { roleId: "role-2", policyId: businessDataPolicyId },
          { roleId: "role-3", policyId: foreignPolicyId },
        ] });
      }
      if (url.endsWith("/platform/governance/policies")) {
        return json({ policies: [
          { id: ownPolicyId, name: "Sales data", type: 3 },
          { id: apiPolicyId, name: "Sales console", type: 1 },
          { id: foreignPolicyId, name: "Finance data", type: 3 },
          { id: businessDataPolicyId, name: "Sales rows", type: 2 },
        ] });
      }
      if (url.endsWith("/workflow/platform-access")) {
        return json([
          { roleId: "role-1", roleCode: "Sales rep", apiPermissions: [], managementRole: false },
          { roleId: "role-2", roleCode: "Sales lead", apiPermissions: [], managementRole: false },
          { roleId: "role-3", roleCode: "Finance", apiPermissions: [], managementRole: false },
          { roleId: "role-domain-member", roleCode: "domain_member", apiPermissions: [], managementRole: false },
        ]);
      }
      if (url.endsWith("/panel/governance/roles/options")) {
        return json({ success: true, data: { options: [
          { primaryKey: "role-1", value: "role-1", label: "Sales rep" },
          { primaryKey: "role-2", value: "role-2", label: "Sales lead" },
          { primaryKey: "role-3", value: "role-3", label: "Finance" },
        ] } });
      }
      throw new Error("Unexpected policy request: " + url);
    });
  }

  it("offers only the entry-and-object policies this member's own roles carry, with the reach of each", async () => {
    mockOwnerReads({ canManage: true });
    const handler = registeredPanelOperation(READ_MEMBER_ACCESS_CONTEXT)?.handler;
    if (!handler || handler.effect !== "read") throw new Error("Missing accessContext read op");
    const result = await handler.execute(host, { target: memberTarget, input: { inspectingPolicyId: ownPolicyId } });
    const value = (result as { value: Record<string, unknown> }).value;

    expect(value.entries).toEqual([
      { entryId, appId: "Shop", label: "Orders", entryEntitlement: true },
    ]);
    expect(value.scopes).toEqual(rootFacts.scopes);
    expect(value.fillPolicies).toEqual([{
      policyId: ownPolicyId,
      label: "Sales data",
      roleIds: ["role-1", "role-2"],
      roleNames: ["Sales rep", "Sales lead"],
      memberIds: [subjectId, "member-2"],
      memberNames: ["Ada", "Bo"],
    }]);
    expect(value.canManage).toBe(true);
    expect(value.preselectedPolicyId).toBe(ownPolicyId);
    expect(value.roleLabels).toEqual({
      "role-1": "Sales rep", "role-2": "Sales lead", "role-3": "Finance", "role-domain-member": "domain_member",
    });
    expect(value.policyLabels).toEqual({
      [ownPolicyId]: "Sales data",
      [apiPolicyId]: "Sales console",
      [foreignPolicyId]: "Finance data",
      [businessDataPolicyId]: "Sales rows",
    });
  });

  it("keeps a policy the member does not carry out of the candidates and out of the preselection", async () => {
    mockOwnerReads({ canManage: false });
    const handler = registeredPanelOperation(READ_MEMBER_ACCESS_CONTEXT)?.handler;
    if (!handler || handler.effect !== "read") throw new Error("Missing accessContext read op");
    const result = await handler.execute(host, { target: memberTarget, input: { inspectingPolicyId: foreignPolicyId } });
    const value = (result as { value: Record<string, unknown> }).value;

    expect(value.fillPolicies).toEqual([expect.objectContaining({ policyId: ownPolicyId })]);
    expect(value.preselectedPolicyId).toBeNull();
    expect(value.canManage).toBe(false);
  });

  it("inspects one entry for the member without a target policy and writes the shortfall into the chosen policy", async () => {
    const inspectHandler = registeredPanelOperation(INSPECT_MEMBER_ACCESS)?.handler;
    if (!inspectHandler || inspectHandler.effect !== "read") throw new Error("Missing inspectAccess read op");
    post.mockReset().mockImplementation(async (_name, url) => {
      if (url.endsWith("/entry-roots")) return json({ ...rootFacts, entries: [entries[0]] });
      if (url.endsWith("/access:inspect")) {
        return json({
          subjectId, entryId, targetPolicyId: null, targetPolicyRoleIds: [], subjectRoleIds: ["role-1"],
          entry: { kind: "ENTRY", id: entryId, verb: "ENTER", allowed: false, sources: [] },
          items: [{ kind: "PROJECTION", id: "order-list", verb: "USE", allowed: false, sources: [] }],
        });
      }
      throw new Error("Unexpected policy request: " + url);
    });
    const inspected = await inspectHandler.execute(host, { target: memberTarget, input: { entryId } });
    const value = (inspected as { value: Record<string, unknown> }).value;
    expect(post).toHaveBeenCalledWith(expect.any(String), expect.stringMatching(/\/access:inspect$/), {
      subjectId, entryId, targetPolicyId: null, optionalActionTargets: undefined, items: expect.any(Array),
    }, expect.anything());
    expect(value).toMatchObject({ subjectId, entryId, targetPolicyId: null });
    expect(value.missingGrantableItems).toEqual([{ kind: "PROJECTION", id: "order-list", verb: "USE", label: "Order list" }]);

    const grantHandler = registeredPanelOperation(GRANT_MEMBER_ACCESS)?.handler;
    if (!grantHandler || grantHandler.effect !== "write" || grantHandler.kind !== "action" || grantHandler.batch
      || grantHandler.targetInput !== undefined)
      throw new Error("Missing grantAccess write op");
    const grantResult = { policyId: ownPolicyId, grantedEntryCount: 1, grantedObjectCount: 1 };
    post.mockReset().mockResolvedValue(json(grantResult));
    const acceptedObjects = [{ kind: "PROJECTION", id: "order-list", verb: "USE" }];
    expect(await grantHandler.execute(host, null, { policyId: ownPolicyId, entryIds: [entryId], acceptedObjects }, "intent")).toEqual({
      kind: "success",
      data: grantResult,
      affected: {
        objects: [{ objectType: PERMISSION_POLICY, primaryKey: ownPolicyId }],
        objectTypes: [PERMISSION_POLICY, "platform:Role", USER],
      },
    });
    expect(post).toHaveBeenCalledWith(expect.any(String), expect.stringMatching(/\/entries:grant$/), {
      policyId: ownPolicyId, entryIds: [entryId], acceptedObjects,
    }, expect.anything());
  });
});
