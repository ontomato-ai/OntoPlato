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
const readStoredPolicyCatalogMock = vi.hoisted(() => vi.fn());
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...(await original<typeof import("../../../infrastructure/product-storage-client")>()),
  readStoredPolicyCatalog: readStoredPolicyCatalogMock,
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
  readStoredPolicyCatalogMock.mockReset().mockImplementation(async ({ includeDistribution }: { includeDistribution?: boolean }) => ({
    panels: [
      { id: "orders-panel", label: "Orders panel", ownerId: "panel-owner" },
      ...(includeDistribution ? [{ id: "builtin-product-orders", label: "Builtin orders", ownerId: null }] : []),
    ],
    projections: [
      { id: "order-list", label: "Order list", ownerId: "projection-owner" },
    ],
    components: [
      { id: "domain-component:domain-1:order-card", label: "Order card", ownerId: "component-owner" },
      ...(includeDistribution ? [{ id: "@ontomato/sdk:ObjectList", label: "Object list component", ownerId: null }] : []),
    ],
  }));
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
    const snapshotDependencies = [{
      entryKey: entryId,
      dependencies: [
        { objectType: "PANEL", objectKey: "orders-panel", verb: "USE" },
        { objectType: "PROJECTION", objectKey: id, verb: "USE", missingTarget: true },
      ],
    }];
    registeredDependencies.mockResolvedValue(snapshotDependencies);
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
          grantVocabulary: [{
            key: "object",
            kinds: [
              { kind: "PANEL", label: "Panel" },
              { kind: "PROJECTION", label: "Projection" },
            ],
          }],
          projectionGrants: { [id]: "use" },
        },
        errors: [],
        save: { method: "POST", path: "/panel/governance/policies/save", bodySchema: {} },
      },
      entryRoots,
      entryDependencies: snapshotDependencies,
    }, "en");
    expect(registeredDependencies).not.toHaveBeenCalled();
    expect(readStoredPolicyCatalogMock).not.toHaveBeenCalled();
    expect(() => panelFormDescriptionSchema.parse(form)).not.toThrow();
    expect(form.values).toMatchObject({ entryTree: { applications: [{ entries: [{
      id: entryId,
      objects: [
        { id: "orders-panel", gap: false, grantable: true },
        {
          layer: "PRODUCT", kind: "PROJECTION", kindLabel: "Projection", id, gap: true, grantedTier: null, grantable: false,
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

  it("renders deleted/unpublished actions, deleted metrics, deleted ID agents, and uninstalled package components as gaps without relaxing contract checks", async () => {
    const missingDeps = [
      { objectType: "ACTION", objectKey: "deleted-action", verb: "EXECUTE", missingTarget: true },
      { objectType: "ACTION", objectKey: "unpublished-action", verb: "EXECUTE", missingTarget: true },
      { objectType: "METRIC", objectKey: "deleted-metric", verb: "USE", missingTarget: true },
      { objectType: "AGENT", objectKey: "deleted-agent-id", verb: "USE", missingTarget: true },
      { objectType: "COMPONENT", objectKey: "@ontomato-acceptance/package-proof:ProofCard", verb: "USE", missingTarget: true },
    ];
    const snapshotDependencies = [{
      entryKey: entryId,
      dependencies: [
        { objectType: "PANEL", objectKey: "orders-panel", verb: "USE" },
        ...missingDeps,
      ],
    }];
    registeredDependencies.mockResolvedValue(snapshotDependencies);
    const entryRoots = {
      ...rootFacts,
      existingGrants: [
        ...rootFacts.existingGrants,
        { policyId, kind: "ACTION", id: "deleted-action", verb: "EXECUTE", scope },
        { policyId, kind: "METRIC", id: "deleted-metric", verb: "USE", scope: null },
        { policyId, kind: "AGENT", id: "deleted-agent-id", verb: "USE", scope: null },
        { policyId, kind: "COMPONENT", id: "@ontomato-acceptance/package-proof:ProofCard", verb: "USE", scope: null },
      ],
    };
    const baseForm = {
      submitOn: "manual" as const,
      fields: [],
      values: {
        objectCatalog: [{
          layer: "PRODUCT", kind: "PANEL", kindLabel: "Panel", id: "orders-panel",
          label: "Orders panel", builtin: false, field: "/panelGrants", levels: [],
        }],
        grantVocabulary: [{
          key: "object",
          kinds: [
            { kind: "ACTION", label: "Action" },
            { kind: "METRIC", label: "Metric" },
            { kind: "AGENT", label: "Agent" },
            { kind: "COMPONENT", label: "Component" },
          ],
        }],
      },
      errors: [],
      save: { method: "POST" as const, path: "/panel/governance/policies/save", bodySchema: {} },
    };

    const form = await presentPolicyForm({ form: baseForm, entryRoots, entryDependencies: snapshotDependencies }, "en");
    expect(registeredDependencies).not.toHaveBeenCalled();
    expect(readStoredPolicyCatalogMock).not.toHaveBeenCalled();
    expect(() => panelFormDescriptionSchema.parse(form)).not.toThrow();
    const objects = (form.values as { entryTree: { applications: Array<{ entries: Array<{ objects: Array<Record<string, unknown>> }> }> } })
      .entryTree.applications[0]!.entries[0]!.objects;
    expect(objects).toEqual([
      expect.objectContaining({ kind: "PANEL", id: "orders-panel", gap: false, grantable: true }),
      expect.objectContaining({
        layer: "CAPABILITY", kind: "ACTION", kindLabel: "Action", id: "deleted-action",
        requiredVerb: "EXECUTE", gap: true, grantedTier: null, grantable: false, field: "", levels: [],
        restriction: "Object not found or unavailable",
      }),
      expect.objectContaining({
        layer: "CAPABILITY", kind: "ACTION", kindLabel: "Action", id: "unpublished-action",
        requiredVerb: "EXECUTE", gap: true, grantedTier: null, grantable: false, field: "", levels: [],
        restriction: "Object not found or unavailable",
      }),
      expect.objectContaining({
        layer: "CAPABILITY", kind: "METRIC", kindLabel: "Metric", id: "deleted-metric",
        requiredVerb: "USE", gap: true, grantedTier: null, grantable: false, field: "", levels: [],
        restriction: "Object not found or unavailable",
      }),
      expect.objectContaining({
        layer: "CAPABILITY", kind: "AGENT", kindLabel: "Agent", id: "deleted-agent-id",
        requiredVerb: "USE", gap: true, grantedTier: null, grantable: false, field: "", levels: [],
        restriction: "Object not found or unavailable",
      }),
      expect.objectContaining({
        layer: "PRODUCT", kind: "COMPONENT", kindLabel: "Component", id: "@ontomato-acceptance/package-proof:ProofCard",
        requiredVerb: "USE", gap: true, grantedTier: null, grantable: false, field: "", levels: [],
        restriction: "Object not found or unavailable",
      }),
    ]);

    for (const dep of missingDeps) {
      post.mockResolvedValueOnce(json(entryRoots));
      await expect(fillPolicyEntryGaps(viewer, domainId, policyId, {
        entryId,
        objects: [{ kind: dep.objectType, id: dep.objectKey, verb: dep.verb }],
      })).rejects.toMatchObject({ code: "ENTRY_GAP_OBJECT_INVALID" });
    }

    // Companion changes when adding/removing the entry must never emit missing targets.
    post.mockResolvedValueOnce(json({ ...entryRoots, existingGrants: [] }));
    const onAdd = await computePolicyEntryCompanionChanges(viewer, domainId, policyId, [entryId]);
    expect(onAdd.add).toEqual([{ kind: "PANEL", id: "orders-panel", verb: "USE" }]);
    expect(onAdd.remove).toEqual([]);

    // Contract check must NOT be relaxed: omitted or explicit false missingTarget absent from objectCatalog still throws ZodError.
    for (const badDep of [
      { objectType: "COMPONENT", objectKey: "@ontomato-acceptance/package-proof:ProofCard", verb: "USE" },
      { objectType: "COMPONENT", objectKey: "@ontomato-acceptance/package-proof:ProofCard", verb: "USE", missingTarget: false },
    ]) {
      await expect(presentPolicyForm({
        form: baseForm,
        entryRoots,
        entryDependencies: [{ entryKey: entryId, dependencies: [badDep] }],
      }, "en")).rejects.toMatchObject({ name: "ZodError" });
    }

    // Boundary requires grantVocabulary on entry-and-object forms.
    const { grantVocabulary: _omitted, ...valuesWithoutVocabulary } = baseForm.values;
    await expect(presentPolicyForm({
      form: { ...baseForm, values: valuesWithoutVocabulary },
      entryRoots,
      entryDependencies: snapshotDependencies,
    }, "en")).rejects.toMatchObject({ name: "ZodError" });

    // Boundary requires entryRoots and entryDependencies to appear together from the same snapshot.
    await expect(presentPolicyForm({ form: baseForm, entryRoots }, "en"))
      .rejects.toMatchObject({ name: "ZodError" });
    await expect(presentPolicyForm({ form: baseForm, entryDependencies: snapshotDependencies }, "en"))
      .rejects.toMatchObject({ name: "ZodError" });
  });

  it("computes live entry usage and shows missing grants on built-in and domain objects", async () => {
    const reason = "The default domain policy cannot grant EDIT.";
    const snapshotDependencies = await registeredDependencies(domainId, []);
    const snapshotCatalog = [
      { layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "orders-panel", label: "Orders panel", builtin: false, field: "/panelGrants", levels: [] },
      { layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "builtin-product-orders", label: "Builtin orders", builtin: true, field: "/panelGrants", levels: [] },
      { layer: "PRODUCT" as const, kind: "PROJECTION" as const, kindLabel: "Projection", id: "order-list", label: "Order list", builtin: false, field: "/projectionGrants", levels: [] },
      { layer: "PRODUCT" as const, kind: "COMPONENT" as const, kindLabel: "Component", id: "@ontomato/sdk:ObjectList", label: "Object list component", builtin: true, field: "/componentGrants", levels: [] },
      { layer: "CAPABILITY" as const, kind: "AGENT" as const, kindLabel: "Agent", id: "preset-agent", label: "Assistant", builtin: false, field: "/agentGrants", levels: [] },
      { layer: "CAPABILITY" as const, kind: "AGENT" as const, kindLabel: "Agent", id: "custom-agent", label: "Order helper", builtin: false, field: "/agentGrants", levels: [] },
    ];
    const { entryUsage, entryAccess } = policyFormEntryFacts(
      { ...rootFacts, grantRestrictions: { EDIT: reason } },
      snapshotDependencies,
      snapshotCatalog,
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

  it("uses compiled boundPanelRoot dependencies instead of unbound panel defaults", () => {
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
    const { entryAccess } = policyFormEntryFacts(
      boundRoot,
      [{ entryKey: boundEntryId, dependencies: [{ objectType: "ACTION", objectKey: "action-b", verb: "EXECUTE" }] }],
      [],
      "en",
    );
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
      if (url.endsWith("/platform/governance/members")) {
        return json({ members: [
          { id: subjectId, loginCode: "ada", displayName: "Ada", roleIds: ["role-1"] },
          { id: "member-2", loginCode: "bo", displayName: "Bo", roleIds: ["role-1", "role-2"] },
          { id: "member-3", loginCode: "cy", displayName: "Cy", roleIds: ["role-3"] },
        ] });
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

describe("wildcard entry and object gap analysis", () => {
  it("reports missing PANEL:USE gaps for newly added entries covered by ENTRY:* or <appId>/* and clears them when PANEL:* is granted", async () => {
    const newEntry = {
      entryId: "Shop/new-page", appId: "Shop", appLabel: "Shop", useId: "new-page", label: "New page",
      panelIds: ["new-panel"], agentIds: [], entryEntitlement: true,
    };
    const otherAppEntry = {
      entryId: "Ops/monitor", appId: "Ops", appLabel: "Ops", useId: "monitor", label: "Monitor",
      panelIds: ["ops-panel"], agentIds: [], entryEntitlement: true,
    };
    const deps = [
      {
        entryKey: newEntry.entryId,
        dependencies: [
          { objectType: "PANEL" as const, objectKey: "new-panel", verb: "USE" as const },
          { objectType: "ACTION" as const, objectKey: "act-approve", verb: "EXECUTE" as const },
        ],
      },
      {
        entryKey: otherAppEntry.entryId,
        dependencies: [
          { objectType: "PANEL" as const, objectKey: "ops-panel", verb: "USE" as const },
        ],
      },
    ];
    const catalog = [
      {
        layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "*", label: "All panels",
        builtin: false, field: "/panelGrants", levels: [{ id: "none", label: "None" }, { id: "use", label: "Use" }, { id: "edit", label: "Edit" }],
      },
      {
        layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "new-panel", label: "New panel",
        builtin: false, field: "/panelGrants", levels: [{ id: "none", label: "None" }, { id: "use", label: "Use" }, { id: "edit", label: "Edit" }],
      },
      {
        layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "ops-panel", label: "Ops panel",
        builtin: false, field: "/panelGrants", levels: [{ id: "none", label: "None" }, { id: "use", label: "Use" }, { id: "edit", label: "Edit" }],
      },
      {
        layer: "CAPABILITY" as const, kind: "ACTION" as const, kindLabel: "Action", id: "act-approve", label: "Approve",
        builtin: false, field: "/actionGrants", editField: "/actionEditGrants", levels: [],
      },
    ];

    const appWildcardOnly = policyFormEntryFacts(
      {
        ...rootFacts,
        entries: [newEntry, otherAppEntry],
        existingGrants: [{ policyId, kind: "ENTRY", id: "Shop/*", verb: "ENTER", scope: null }],
      },
      deps,
      catalog,
    );
    const shopEntry = appWildcardOnly.entryAccess.entries.find(e => e.entryId === newEntry.entryId)!;
    const opsEntry = appWildcardOnly.entryAccess.entries.find(e => e.entryId === otherAppEntry.entryId)!;
    expect(shopEntry.granted).toBe(true);
    expect(opsEntry.granted).toBe(false);
    // Entry wildcard must NOT skip PANEL:USE or ACTION:EXECUTE gaps!
    expect(shopEntry.missingObjects.map(o => `${o.kind}:${o.id}:${o.verb}`)).toEqual([
      "PANEL:new-panel:USE",
      "ACTION:act-approve:EXECUTE",
    ]);

    const withGlobalAndPanelWildcard = policyFormEntryFacts(
      {
        ...rootFacts,
        entries: [newEntry, otherAppEntry],
        existingGrants: [
          { policyId, kind: "ENTRY", id: "*", verb: "ENTER", scope: null },
          { policyId, kind: "PANEL", id: "*", verb: "USE", scope: null },
          { policyId, kind: "ACTION", id: "*", verb: "EXECUTE", scope: { kind: "all" } },
        ],
      },
      deps,
      catalog,
    );
    expect(withGlobalAndPanelWildcard.entryAccess.entries.every(e => e.granted)).toBe(true);
    expect(withGlobalAndPanelWildcard.entryAccess.entries.every(e => e.missingCount === 0)).toBe(true);
    expect(withGlobalAndPanelWildcard.entryUsage).toEqual([]);
  });

  it("fills missing entry gaps when the entry is granted through <appId>/* and respects PANEL:*", async () => {
    const { fillPolicyEntryGaps } = await import("../policy-access");
    const newEntry = {
      entryId: "Shop/new-page", appId: "Shop", appLabel: "Shop", useId: "new-page", label: "New page",
      panelIds: ["new-panel"], agentIds: [], entryEntitlement: true,
    };
    const readEntryDeps = vi.mocked((await import("../../product-panels/entry-dependencies")).readRegisteredEntryDependencies);
    readEntryDeps.mockResolvedValueOnce([
      {
        entryKey: newEntry.entryId,
        dependencies: [
          { objectType: "PANEL", objectKey: "new-panel", verb: "USE" },
          { objectType: "PROJECTION", objectKey: "new-proj", verb: "USE" },
        ],
      },
    ]);
    post.mockReset().mockImplementation(async (_name, url) => {
      if (url.endsWith("/entry-roots")) {
        return json({
          ...rootFacts,
          entries: [newEntry],
          existingGrants: [
            { policyId, kind: "ENTRY", id: "Shop/*", verb: "ENTER", scope: null },
            { policyId, kind: "PANEL", id: "*", verb: "USE", scope: null },
          ],
        });
      }
      if (url.endsWith("/entries:grant")) {
        return json({ policyId, grantedEntryCount: 0, grantedObjectCount: 1 });
      }
      throw new Error("Unexpected policy request: " + url);
    });

    const filled = await fillPolicyEntryGaps(viewer, domainId, policyId, { entryId: newEntry.entryId });
    expect(filled).toEqual({ policyId, entryId: newEntry.entryId, grantedObjectCount: 1 });
    expect(post).toHaveBeenCalledWith(expect.any(String), expect.stringMatching(/\/entries:grant$/), {
      policyId,
      entryIds: [],
      acceptedObjects: [{ kind: "PROJECTION", id: "new-proj", verb: "USE" }],
      requireGrantedEntryId: newEntry.entryId,
    }, expect.anything());
  });

  it("never pulls virtual object-detail entries into ENTRY:* or object-detail/* wildcards or companion grants", async () => {
    const { computePolicyEntryCompanionChanges } = await import("../policy-access");
    const appEntry = {
      entryId: "Shop/orders", appId: "Shop", appLabel: "Shop", useId: "orders", label: "Orders",
      panelIds: ["orders-panel"], agentIds: [], entryEntitlement: true,
    };
    const deps = [
      {
        entryKey: appEntry.entryId,
        dependencies: [{ objectType: "PANEL" as const, objectKey: "orders-panel", verb: "USE" as const }],
      },
      {
        entryKey: "object-detail:Order",
        dependencies: [{ objectType: "PANEL" as const, objectKey: "order-detail-panel", verb: "USE" as const }],
      },
    ];
    const catalog = [
      {
        layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "orders-panel", label: "Orders panel",
        builtin: false, field: "/panelGrants", levels: [{ id: "none", label: "None" }, { id: "use", label: "Use" }],
      },
      {
        layer: "PRODUCT" as const, kind: "PANEL" as const, kindLabel: "Panel", id: "order-detail-panel", label: "Order detail panel",
        builtin: false, field: "/panelGrants", levels: [{ id: "none", label: "None" }, { id: "use", label: "Use" }],
      },
    ];

    const facts = policyFormEntryFacts(
      {
        ...rootFacts,
        entries: [appEntry],
        existingGrants: [
          { policyId, kind: "ENTRY", id: "*", verb: "ENTER", scope: null },
          { policyId, kind: "ENTRY", id: "object-detail/*", verb: "ENTER", scope: null },
        ],
      },
      deps,
      catalog,
    );
    const shopEntry = facts.entryAccess.entries.find(e => e.entryId === "Shop/orders")!;
    const detailEntry = facts.entryAccess.entries.find(e => e.entryId === "object-detail:Order")!;
    expect(shopEntry.granted).toBe(true);
    expect(detailEntry.granted).toBe(false);

    const readEntryDeps = vi.mocked((await import("../../product-panels/entry-dependencies")).readRegisteredEntryDependencies);
    readEntryDeps.mockResolvedValueOnce(deps);
    post.mockReset().mockResolvedValueOnce(json({ ...rootFacts, entries: [appEntry], existingGrants: [] }));

    const companion = await computePolicyEntryCompanionChanges(viewer, domainId, policyId, ["*"]);
    expect(companion.add).toEqual([{ kind: "PANEL", id: "orders-panel", verb: "USE" }]);
    expect(companion.remove).toEqual([]);
  });
});
