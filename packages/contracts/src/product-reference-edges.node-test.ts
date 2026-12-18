import assert from "node:assert/strict";
import test from "node:test";
import {
  ACTION,
  AGENT_DEFINITION,
  DASHBOARD_CARD,
  FUNCTION,
  METRIC_VIEW,
  TRIGGER,
} from "./platform-object-identifiers";
import { platformObjectTypes } from "./platform-object-types";
import { METRIC_CHART_COMPONENT, projectionBoundObjectTypes } from "./product-panels";
import {
  builtinProductCatalogSchema,
  extractAgentReferenceEdges,
  extractObjectDetailReferenceEdges,
  extractPanelReferenceEdges,
  extractProjectionReferenceEdges,
  normalizeProductReferenceEdges,
} from "./product-reference-edges";

test("extractPanelReferenceEdges extracts fixed, candidate, state-placement, component, and object-detail references deterministically", () => {
  const panel = {
    name: "Workspace",
    manifest: {
      components: {
        headerWidget: "domain-component:custom-header",
        duplicateWidget: "domain-component:custom-header",
      },
      state: {
        chosenPanel: { type: { kind: "object", objectType: "platform:ProductPanel" } },
        chosenProjection: { type: { kind: "object", objectType: "platform:ProductProjection" } },
        selectedOrder: { type: { kind: "object", objectType: "Order" } },
        selectedUnion: {
          type: { kind: "object-union", objectTypes: ["Customer", "Invoice"] },
        },
        selectedAny: { type: { kind: "object", objectType: "@any" } },
        slotPlacement: {
          type: {
            kind: "placement",
            candidates: { panelIds: ["panel-state-b", "panel-state-a"] },
          },
          default: {
            id: "default-slot",
            target: { projectionId: "proj-default" },
          },
        },
      },
      members: {
        subPanel: { target: { panelId: "panel-fixed" } },
        list: { target: { projectionId: "proj-fixed" } },
        dynamicPanel: {
          target: { fromState: "chosenPanel", candidates: { panelIds: ["panel-b", "panel-a", "panel-fixed"] } },
        },
        dynamicProjection: {
          target: { fromState: "chosenProjection", candidates: { projectionIds: ["proj-b", "proj-a"] } },
        },
        orderDetail: {
          target: { fromState: "selectedOrder", candidates: { rule: "objectDetail" } },
        },
        unionDetail: {
          target: { fromState: "selectedUnion", candidates: { rule: "objectDetail" } },
        },
        anyDetail: {
          target: { fromState: "selectedAny", candidates: { rule: "objectDetail" } },
        },
        appEntry: {
          target: { fromPlatform: "currentEntry", candidates: { rule: "applicationEntry" } },
        },
      },
    },
  };

  assert.deepEqual(extractPanelReferenceEdges(panel), [
    { targetKind: "COMPONENT", targetId: "domain-component:custom-header", usage: "member.component" },
    { targetKind: "OBJECT_TYPE", targetId: "Customer", usage: "panel.object-detail-class" },
    { targetKind: "OBJECT_TYPE", targetId: "Invoice", usage: "panel.object-detail-class" },
    { targetKind: "OBJECT_TYPE", targetId: "Order", usage: "panel.object-detail-class" },
    { targetKind: "PANEL", targetId: "panel-a", usage: "member.panel" },
    { targetKind: "PANEL", targetId: "panel-b", usage: "member.panel" },
    { targetKind: "PANEL", targetId: "panel-fixed", usage: "member.panel" },
    { targetKind: "PANEL", targetId: "panel-state-a", usage: "member.panel" },
    { targetKind: "PANEL", targetId: "panel-state-b", usage: "member.panel" },
    { targetKind: "PROJECTION", targetId: "proj-a", usage: "member.projection" },
    { targetKind: "PROJECTION", targetId: "proj-b", usage: "member.projection" },
    { targetKind: "PROJECTION", targetId: "proj-default", usage: "member.projection" },
    { targetKind: "PROJECTION", targetId: "proj-fixed", usage: "member.projection" },
  ]);
});

test("extractPanelReferenceEdges tolerates damaged or incomplete definitions without throwing", () => {
  assert.deepEqual(extractPanelReferenceEdges(null), []);
  assert.deepEqual(extractPanelReferenceEdges(undefined), []);
  assert.deepEqual(extractPanelReferenceEdges("broken"), []);
  assert.deepEqual(extractPanelReferenceEdges({ manifest: "not-an-object" }), []);

  const damaged = {
    manifest: {
      state: {
        brokenPlacement: {
          type: { kind: "placement", candidates: { projectionIds: ["proj-1", 42, ""] } },
          default: "not-a-placement",
        },
      },
      members: {
        ok: { target: { panelId: "panel-1" } },
        broken: { target: null },
        missingTarget: "bad",
      },
      components: {
        bad: 123,
        good: "domain-component:widget",
      },
    },
  };

  assert.deepEqual(extractPanelReferenceEdges(damaged), [
    { targetKind: "COMPONENT", targetId: "domain-component:widget", usage: "member.component" },
    { targetKind: "PANEL", targetId: "panel-1", usage: "member.panel" },
    { targetKind: "PROJECTION", targetId: "proj-1", usage: "member.projection" },
  ]);
});

test("extractAgentReferenceEdges emits only domain skill references and ignores provider skills and delegation targets", () => {
  assert.deepEqual(extractAgentReferenceEdges({
    skills: [
      { namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-query" },
      { namespace: { kind: "domain", domainId: "univ_demo" }, name: "zeta-skill" },
      { namespace: { kind: "domain", domainId: "univ_demo" }, name: "alpha-skill", preload: true },
      { namespace: { kind: "domain", domainId: "univ_demo" }, name: "alpha-skill" },
    ],
    delegationTargets: [{ providerId: "workbench", agentId: "other-agent" }],
  }), [
    { targetKind: "SKILL", targetId: "alpha-skill", usage: "agent.skill" },
    { targetKind: "SKILL", targetId: "zeta-skill", usage: "agent.skill" },
  ]);
  assert.deepEqual(extractAgentReferenceEdges(null), []);
});

test("extractProjectionReferenceEdges extracts component, object types, actions, metrics, read functions, agents, and dashboard cards", () => {
  const projection = {
    componentId: "@ontomato/sdk:ObjectList",
    inputs: {
      selectedOrder: { kind: "object", objectType: "Order" },
      childLine: { kind: "child-object", parentType: "Invoice", collection: "lines" },
      batchOrders: { kind: "list", items: { kind: "object", objectType: "Shipment" } },
      mixed: { kind: "object-union", objectTypes: ["Warehouse"], layers: ["governance"] },
      wildcard: { kind: "object", objectType: "@any" },
    },
    data: {
      students: { source: { type: { kind: "ObjectType", id: "Student" } }, read: "query", params: {} },
      orderDetail: { source: { object: { input: "selectedOrder" } }, read: "record", params: {} },
      invoiceLine: { source: { object: { input: "childLine" } }, read: "record", params: {} },
      mixedItem: { source: { object: { input: "mixed" } }, read: "record", params: {} },
      wildcardItem: { source: { object: { input: "wildcard" } }, read: "record", params: {} },
      literalMetric: { source: { object: { literal: { className: METRIC_VIEW, primaryKey: "metric-literal" } } }, read: "result", params: {} },
      literalAgent: { source: { object: { literal: { className: AGENT_DEFINITION, primaryKey: "agent-literal" } } }, read: "record", params: {} },
      literalFn: { source: { object: { literal: { className: FUNCTION, primaryKey: "fn-read-1" } } }, read: "record", params: {} },
      literalAction: { source: { object: { literal: { className: ACTION, primaryKey: "action-literal" } } }, read: "record", params: {} },
    },
    operations: {
      approve: {
        operation: { kind: "Action", id: "order.approve" },
        target: { input: "batchOrders" },
      },
      patchLiteral: {
        operation: { kind: "Action", id: "customer.update" },
        target: { literal: { className: "Customer", primaryKey: "cust-1" } },
      },
      runTrigger: {
        operation: { kind: "PlatformOperation", id: "triggers.runNow" },
      },
    },
    conversationEntry: {
      target: { kind: "id", id: "agent-chat" },
    },
    config: {
      rowActions: {
        items: [
          { kind: "conversation", id: "askPreset", target: { kind: "preset", agentKind: "app-builder" } },
          { kind: "conversation", id: "askDefault", target: { kind: "page-default" } },
          { kind: "conversation", id: "askCustom", target: { kind: "id", id: "agent-row" } },
        ],
      },
    },
  };

  const edges = extractProjectionReferenceEdges(projection);
  const governanceTypes = Object.entries(platformObjectTypes)
    .filter(([, decl]) => decl.layer === "governance")
    .map(([id]) => id);

  // Every bound object type from projectionBoundObjectTypes is present as projection.object-type.
  const extractedObjectTypes = edges
    .filter(edge => edge.usage === "projection.object-type")
    .map(edge => edge.targetId);
  assert.deepEqual(extractedObjectTypes, projectionBoundObjectTypes(projection));

  for (const typeId of ["Student", "Order", "Invoice", "Shipment", "Warehouse", "Customer", TRIGGER, ...governanceTypes]) {
    assert.ok(
      edges.some(edge => edge.targetKind === "OBJECT_TYPE" && edge.targetId === typeId && edge.usage === "projection.object-type"),
      `Expected OBJECT_TYPE edge for ${typeId}`,
    );
  }
  assert.equal(edges.some(edge => edge.targetId === "@any"), false);

  assert.ok(edges.some(edge => edge.targetKind === "COMPONENT" && edge.targetId === "@ontomato/sdk:ObjectList" && edge.usage === "projection.component"));
  assert.ok(edges.some(edge => edge.targetKind === "ACTION" && edge.targetId === "order.approve" && edge.usage === "projection.action"));
  assert.ok(edges.some(edge => edge.targetKind === "ACTION" && edge.targetId === "customer.update" && edge.usage === "projection.action"));
  assert.ok(edges.some(edge => edge.targetKind === "ACTION" && edge.targetId === "action-literal" && edge.usage === "projection.action"));
  assert.ok(edges.some(edge => edge.targetKind === "METRIC" && edge.targetId === "metric-literal" && edge.usage === "projection.metric"));
  assert.ok(edges.some(edge => edge.targetKind === "READ_FUNCTION" && edge.targetId === "fn-read-1" && edge.usage === "projection.read-function"));
  assert.ok(edges.some(edge => edge.targetKind === "AGENT" && edge.targetId === "agent-chat" && edge.usage === "projection.agent"));
  assert.ok(edges.some(edge => edge.targetKind === "AGENT" && edge.targetId === "agent-row" && edge.usage === "projection.agent"));
  assert.ok(edges.some(edge => edge.targetKind === "AGENT" && edge.targetId === "agent-literal" && edge.usage === "projection.agent"));
  assert.ok(edges.some(edge => edge.targetKind === "AGENT" && edge.targetId === "preset:app-builder" && edge.usage === "projection.agent"));
});

test("extractProjectionReferenceEdges extracts chart projection dashboard-card and metric edges matching chart-sources.ts", () => {
  const cardKey = "dash-1/card-2";
  const chartProjection = {
    componentId: METRIC_CHART_COMPONENT,
    metricId: "metric-revenue",
    inputs: {},
    outputs: {},
    config: {},
    data: {
      template: {
        source: { object: { literal: { className: DASHBOARD_CARD, primaryKey: cardKey } } },
        read: "chartTemplate",
        params: {},
      },
      result: {
        source: { object: { literal: { className: DASHBOARD_CARD, primaryKey: cardKey } } },
        read: "result",
        params: {},
      },
    },
  };

  assert.deepEqual(extractProjectionReferenceEdges(chartProjection), [
    { targetKind: "COMPONENT", targetId: METRIC_CHART_COMPONENT, usage: "projection.component" },
    { targetKind: "DASHBOARD_CARD", targetId: cardKey, usage: "projection.dashboard-card" },
    { targetKind: "METRIC", targetId: "metric-revenue", usage: "projection.metric" },
    { targetKind: "OBJECT_TYPE", targetId: DASHBOARD_CARD, usage: "projection.object-type" },
    { targetKind: "OBJECT_TYPE", targetId: METRIC_VIEW, usage: "projection.object-type" },
  ]);
});

test("extractProjectionReferenceEdges tolerates damaged definitions without throwing", () => {
  assert.deepEqual(extractProjectionReferenceEdges(null), []);
  assert.deepEqual(extractProjectionReferenceEdges([]), []);
  assert.deepEqual(extractProjectionReferenceEdges({
    componentId: "@ontomato/sdk:MetricCard",
    data: "invalid",
    operations: [1, 2, 3],
    config: { rowActions: { items: [null, { kind: "conversation", target: "bad" }] } },
  }), [
    { targetKind: "COMPONENT", targetId: "@ontomato/sdk:MetricCard", usage: "projection.component" },
  ]);
});

test("extractProjectionReferenceEdges keeps the Interface type reference", () => {
  const projection = {
    componentId: "@ontomato/sdk:ObjectList",
    inputs: {},
    outputs: {},
    config: {},
    data: {
      facilities: {
        source: { type: { kind: "Interface", id: "Facility" } },
        read: "query",
        params: {},
      },
    },
  };

  const edges = extractProjectionReferenceEdges(projection);
  assert.ok(edges.some(edge =>
    edge.targetKind === "INTERFACE"
    && edge.targetId === "Facility"
    && edge.usage === "projection.interface"));
  assert.equal(edges.some(edge => edge.targetKind === "INTERFACE"), true);
});

test("extractObjectDetailReferenceEdges produces deterministic edges", () => {
  assert.deepEqual(extractObjectDetailReferenceEdges("Order", "panel-order-detail"), [
    { targetKind: "OBJECT_TYPE", targetId: "Order", usage: "object-detail.object-type" },
    { targetKind: "PANEL", targetId: "panel-order-detail", usage: "object-detail.panel" },
  ]);
});

test("normalizeProductReferenceEdges deduplicates and sorts by (targetKind, targetId, usage)", () => {
  assert.deepEqual(
    normalizeProductReferenceEdges([
      { targetKind: "PROJECTION", targetId: "b", usage: "member.projection" },
      { targetKind: "PANEL", targetId: "a", usage: "member.panel" },
      { targetKind: "PROJECTION", targetId: "b", usage: "member.projection" },
      { targetKind: "PROJECTION", targetId: "a", usage: "member.projection" },
    ]),
    [
      { targetKind: "PANEL", targetId: "a", usage: "member.panel" },
      { targetKind: "PROJECTION", targetId: "a", usage: "member.projection" },
      { targetKind: "PROJECTION", targetId: "b", usage: "member.projection" },
    ],
  );
});

test("builtinProductCatalogSchema validates the build-time builtin catalog structure", () => {
  const sample = {
    schemaVersion: 2,
    items: [
      {
        kind: "PANEL",
        id: "builtin-product-home",
        name: "Home",
        template: false,
        definition: { name: "Home", description: "", visibility: "platform",
          manifest: { state: {}, members: {} }, content: { html: "<div></div>" } },
        references: [
          { targetKind: "PROJECTION", targetId: "builtin-product-home-list", usage: "member.projection" },
        ],
      },
      {
        kind: "PROJECTION",
        id: "builtin-product-home-list",
        name: "Home list",
        definition: { name: "Home list", description: "", visibility: "platform",
          componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, data: {}, config: {} },
        references: [
          { targetKind: "COMPONENT", targetId: "@ontomato/sdk:ObjectList", usage: "projection.component" },
        ],
      },
      {
        kind: "COMPONENT",
        id: "@ontomato/sdk:ObjectList",
        name: "ObjectList",
        references: [],
      },
    ],
  };
  assert.deepEqual(builtinProductCatalogSchema.parse(sample), sample);
  assert.equal(builtinProductCatalogSchema.safeParse({ ...sample, schemaVersion: 1 }).success, false);
});
