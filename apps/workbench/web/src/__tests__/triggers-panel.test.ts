import { productProjectionSchema } from "@ontomato/contracts/product-panels";
import { afterEach, describe, expect, it, vi } from "vitest";
import { h } from "vue";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import { panelAddress, type ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { type ProductProjection } from "@ontomato/contracts/product-panels";
import {
  CHANGE_OBJECT_PERMISSION,
  CREATE_TRIGGER,
  DELETE_TRIGGER,
  RUN_NOW,
  SET_TRIGGER_ENABLED,
  SET_TRIGGER_STATUS,
  TRIGGER,
  UPDATE_OBJECT_COAUTHORS,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { platformTaskStatusSchema } from "@ontomato/contracts/platform-schedules";
import { formatReaderDateTime } from "@ontomato/foundation-ui/time";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import ontologyApp from "../../../../../packages/data-engine-core/src/main/resources/applications/ontology.json";
import source from "../../../../../packages/builtin-panels/schedules/schedules/panel.json";
import html from "../../../../../packages/builtin-panels/schedules/schedules/panel.html?raw";
import module from "../../../../../packages/builtin-panels/schedules/schedules/panel.mjs?raw";
import runDetailSource from "../../../../../packages/builtin-panels/schedules/scheduled-task-run-detail/panel.json";
import runDetailHtml from "../../../../../packages/builtin-panels/schedules/scheduled-task-run-detail/panel.html?raw";
import runDetailModule from "../../../../../packages/builtin-panels/schedules/scheduled-task-run-detail/panel.mjs?raw";
import {
  installPlatform,
  leaveFrame,
  mountPlatformPage,
  nothingAt,
  panelAnswer,
  panelRecord,
  panelSnapshot,
  panelUse,
  type Sent,
} from "./panel-frame";

const appId = "ontology";
const ontologyTriggerUse = ontologyApp.declaration.panelUses.find((item) => item.id === "ontology-triggers")!;
const use = panelUse(
  ontologyTriggerUse.id,
  ontologyTriggerUse.pageKey,
  ontologyTriggerUse.panelId,
  ontologyTriggerUse.path,
);

const objectTypes = Object.fromEntries(
  Object.entries(platformObjectTypes).map(([type, entry]) => [
    type,
    platformTypeTableEntrySchema.parse({
      ...entry,
      operations: entry.operations?.map((id) => {
        const form = id === `${TRIGGER}.save` || id === CREATE_TRIGGER;
        return {
          id,
          kind: form ? "form.save" : "action",
          effect: "write",
          batch: false,
          inputSchema: {},
          target: form
            ? { source: "draft" }
            : id === CHANGE_OBJECT_PERMISSION || id === UPDATE_OBJECT_COAUTHORS
              ? { source: "none" }
              : { source: "input", input: type === "platform:Application" ? "application" : "task" },
        };
      }),
    }),
  ]),
);

const catalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({
    ...component,
    ports: { props: [], events: [], slots: [] },
  }),
);
const projections = new Map<string, ProductProjection>();

function expandPanel(panelId: string, name: string, raw: { manifest: unknown; content?: { messages?: Record<string, Record<string, string>> } }, panelHtml: string, panelModule: string) {
  const { members: authoring, ...manifest } = panelAuthoringManifestSchema.parse(raw.manifest);
  const members = Object.fromEntries(
    Object.entries(authoring).map(([memberName, definition]) => {
      if (!("component" in definition)) return [memberName, definition];
      const { projection, placement } = expandPanelAuthoringMember(memberName, definition, {
        state: manifest.state,
        typeTable: { objectTypes },
        components: catalogue,
      });
      projections.set(definition.id!, productProjectionSchema.parse({
        ...projection,
        id: definition.id!,
        name: memberName,
        description: memberName,
        visibility: "platform",
        domainId: null,
        ownerId: null,
        editable: false,
        revision: 1,
        createdAt: "2026-11-26T00:00:00Z",
        updatedAt: "2026-11-26T00:00:00Z",
      }));
      return [memberName, { ...placement, target: { projectionId: definition.id! } }];
    }),
  );
  return {
    ...panelRecord(panelId, name, definePanel({ ...manifest, members })),
    visibility: "platform" as const,
    domainId: null,
    ownerId: null,
    editable: false as const,
    content: { html: panelHtml, module: panelModule, messages: raw.content?.messages },
  };
}

const triggersPanel = expandPanel(use.panelId, "Task triggers", source, html, module);
const runDetailPanel = expandPanel("builtin-product-scheduled-task-run-detail", "Run detail", runDetailSource, runDetailHtml, runDetailModule);

type DataReadRequest = Extract<ProductPanelReadRequest, { dataName: string }>;

function triggerRow(
  id: string,
  title: string,
  opts: {
    targetKind: "application" | "action" | "workflow";
    targetName: string;
    status: "PENDING_REVIEW" | "PUBLISHED" | "UNUSED";
    enabled: boolean;
    version: number;
    revision: number;
    executorId: string;
    executorName?: string;
    reviewedBy?: string;
    coauthorIds?: string;
    lastRun?: string;
    lastRunStatus?: string;
    lastRunAt?: string;
    nextRun?: string;
    triggerLogic?: string;
  },
) {
  const statusLabels = {
    PENDING_REVIEW: "Pending review",
    PUBLISHED: "Published",
    UNUSED: "Unused",
  };
  const nextRun = opts.nextRun ?? (opts.enabled ? "2026-11-27T09:00:00Z" : "");
  return {
    primaryKey: id,
    label: title,
    fieldLabels: {
      executorId: "Executor",
      executorName: "Executor",
      reviewedBy: "Reviewed by",
      coauthorIds: "Coauthors",
      triggerLogic: "Trigger logic",
      nextRun: "Next run",
      lastRun: "Last run",
      lastRunAt: "Last run time",
    },
    fields: {
      application: opts.targetKind === "application" ? "agents" : "",
      targetKind: opts.targetKind,
      targetId: opts.targetKind === "application" ? "agents" : `${opts.targetKind}-1`,
      targetName: opts.targetName,
      status: opts.status,
      definitionStatus: statusLabels[opts.status],
      version: opts.version,
      revision: opts.revision,
      executorId: opts.executorId,
      executorName: opts.executorName ?? opts.executorId,
      reviewedBy: opts.reviewedBy ?? "",
      coauthorIds: opts.coauthorIds ?? "",
      settings: `${opts.targetKind}: ${opts.targetName}`,
      triggerLogic: opts.triggerLogic ?? "",
      frequency: "Daily 09:00",
      timeZone: "UTC",
      state: opts.enabled ? "on" : "off",
      stateLabel: opts.enabled ? "On" : "Off",
      enabled: opts.enabled,
      pauseCode: "",
      nextRun,
      nextRunAt: nextRun,
      lastRun: opts.lastRun ?? "",
      lastRunStatus: opts.lastRunStatus ?? opts.lastRun ?? "",
      lastRunAt: opts.lastRunAt ?? "",
      lastRunSummary: "",
      latestResultPath: "",
    },
    tones: { state: opts.enabled ? ("success" as const) : ("info" as const) },
    outputs: {
      revision: opts.revision,
      definitionStatus: opts.status,
      targetKind: opts.targetKind,
      enabled: opts.enabled,
      paused: false,
      pauseCode: "",
      latestResultPath: "",
      isRunning: false,
    },
  };
}

const sampleForm = {
  fields: [
    { path: "/task/title", label: "Title", required: true, readOnly: false, control: { kind: "text" as const }, valueSchema: { type: "string" } },
    {
      path: "/task/targetKind",
      label: "Target kind",
      required: true,
      readOnly: false,
      refreshOnChange: true,
      control: {
        kind: "select" as const,
        options: [
          { value: "application", label: "Application", description: null, disabled: false, disabledReason: null },
          { value: "action", label: "Action", description: null, disabled: false, disabledReason: null },
          { value: "workflow", label: "Workflow", description: null, disabled: false, disabledReason: null },
        ],
      },
      valueSchema: { type: "string" },
    },
    {
      path: "/task/targetId",
      label: "Target",
      required: true,
      readOnly: false,
      control: {
        kind: "select" as const,
        options: [
          { value: "wf-1", label: "Approval workflow", description: "Starts case approval", disabled: false, disabledReason: null },
        ],
      },
      valueSchema: { type: "string" },
    },
    {
      path: "/task/executorId",
      label: "Executor",
      required: false,
      readOnly: false,
      control: { kind: "reference" as const, objectType: "platform:User", multiple: false },
      valueSchema: { type: ["string", "null"] },
    },
    {
      path: "/task/coauthorIds",
      label: "Coauthors",
      required: false,
      readOnly: false,
      control: { kind: "reference" as const, objectType: "platform:User", multiple: true },
      valueSchema: { type: "array", items: { type: "string" } },
    },
  ],
  sections: [],
  values: { task: { title: "", targetKind: "workflow", targetId: "wf-1", executorId: "alice", coauthorIds: ["bob"] } },
  errors: [],
  revision: 2,
  save: { method: "POST" as const, path: "/platform/triggers", bodySchema: { type: "object" } },
};

const cleanup: Array<() => void> = [];
afterEach(() => {
  while (cleanup.length) cleanup.pop()!();
  leaveFrame();
  useApplicationCatalog().applications.value = [];
});

function mountTriggersRoute(options: {
  initialState?: Record<string, unknown>;
  onRead: (body: DataReadRequest) => Response;
}) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: "/", component: { render: () => h("div") } },
      { path: use.path, component: PanelApplicationRoute, props: { applicationId: appId, use } },
    ],
  });

  const sent: Sent[] = installPlatform((request) => {
    const { path } = request;
    if (path === `/api/data-query/platform/applications/${appId}/panel-uses`) {
      return Response.json({
        data: {
          applicationId: appId,
          entry: { entryKey: "ontology", path: "/ontology", renderer: "ontology" },
          panelUses: [use],
        },
      });
    }
    if (path === `/api/product-panels/${triggersPanel.id}`) return panelAnswer(triggersPanel, request);
    if (path === `/api/product-panels/${runDetailPanel.id}`) return panelAnswer(runDetailPanel, request);
    if (path === `/api/product-panels/${triggersPanel.id}/snapshot`)
      return panelSnapshot(triggersPanel, Object.fromEntries(projections), request);
    if (path === `/api/product-panels/${runDetailPanel.id}/snapshot`)
      return panelSnapshot(runDetailPanel, Object.fromEntries(projections), request);
    if (path.startsWith("/api/product-projections/")) {
      const projection = projections.get(path.split("/").at(-1)!);
      return projection ? Response.json({ projection }) : Response.json({ error: "missing" }, { status: 404 });
    }
    if (path === "/api/product-panels/read") {
      const body = request.body as ProductPanelReadRequest;
      if ("operations" in body) {
        const member = body.memberPath[0]?.member;
        if (member === "tasks") {
          return Response.json({
            status: "ready",
            value: {
              setEnabled: { kind: "action", handlerRef: SET_TRIGGER_ENABLED, effect: "write", batch: false, label: "Enable", target: { source: "row" }, inputSchema: {}, resultSchema: {} },
              publish: { kind: "action", handlerRef: SET_TRIGGER_STATUS, effect: "write", batch: false, label: "Publish", target: { source: "row" }, inputSchema: {}, resultSchema: {} },
              unuse: { kind: "action", handlerRef: SET_TRIGGER_STATUS, effect: "write", batch: false, label: "Mark unused", target: { source: "row" }, inputSchema: {}, resultSchema: {} },
              runNow: { kind: "action", handlerRef: RUN_NOW, effect: "write", batch: false, label: "Run now", target: { source: "row" }, inputSchema: {}, resultSchema: {} },
              delete: { kind: "action", handlerRef: DELETE_TRIGGER, effect: "write", batch: false, label: "Delete", target: { source: "row" }, inputSchema: {}, resultSchema: {} },
            },
          });
        }
        if (member === "newForm") {
          return Response.json({
            status: "ready",
            value: { create: { kind: "form.save", handlerRef: CREATE_TRIGGER, effect: "write", batch: false, label: "Save", target: { source: "draft" }, inputSchema: {}, resultSchema: {} } },
          });
        }
        if (member === "editForm") {
          return Response.json({
            status: "ready",
            value: { save: { kind: "form.save", handlerRef: `${TRIGGER}.save`, effect: "write", batch: false, label: "Save", target: { source: "draft" }, inputSchema: {}, resultSchema: {} } },
          });
        }
        return Response.json({ status: "ready", value: {} });
      }
      return options.onRead(body);
    }
    if (path === "/api/panel-operations/intents") {
      return Response.json({ intentId: "intent-1", operationId: (request.body as { operationId: string }).operationId, label: "Publish", confirmation: { kind: "none" } });
    }
    if (path === "/api/panel-operations/intents/intent-1/dispatch") {
      return Response.json({
        kind: "dispatched",
        intentId: "intent-1",
        outcome: { kind: "success", data: { id: "tr-2", status: "PUBLISHED", enabled: true, pause: null }, affected: { objects: [], objectTypes: [TRIGGER] } },
      });
    }
    return nothingAt(request);
  }, router);

  useApplicationCatalog().applications.value = [
    {
      id: appId,
      kind: "native",
      rail: "apps",
      category: "build",
      sort: 10,
      entry: { entryKey: "ontology", path: "/ontology", renderer: "ontology" },
      scheduleAdapter: null,
      allowStandalone: false,
      names: ontologyApp.declaration.names,
      descriptions: ontologyApp.declaration.descriptions,
      icon: ontologyApp.declaration.icon,
      releaseId: null,
      groups: [],
      panelUses: [use],
    },
  ];

  const targetAddress = options.initialState ? panelAddress(use.path, options.initialState, triggersPanel.manifest) : use.path;
  return {
    sent,
    router,
    async open() {
      await router.push(targetAddress);
      const { app, element } = mountPlatformPage(() => h(RouterView), router);
      cleanup.push(() => app.unmount());
      return element;
    },
  };
}

describe("ontology triggers entry (shared builtin-product-scheduled-tasks panel)", () => {
  it("declares the 8-language Task triggers entry without java:ontology scheduleAdapter", () => {
    expect(ontologyApp.scheduleAdapter).toBeNull();
    expect(ontologyTriggerUse.panelId).toBe("builtin-product-scheduled-tasks");
    expect(ontologyTriggerUse.names).toEqual({
      en: "Task triggers",
      "zh-CN": "任务触发",
      "zh-TW": "任務觸發",
      ja: "タスクトリガー",
      ar: "مشغّلات المهام",
      fr: "Déclencheurs de tâches",
      de: "Aufgabenauslöser",
      it: "Trigger delle attività",
    });
  });

  it("renders multi-target triggers with governance metadata, workflow-started status, and Publish action", async () => {
    const rows = [
      triggerRow("tr-1", "Approval dispatch", {
        targetKind: "workflow",
        targetName: "Approval workflow",
        status: "PUBLISHED",
        enabled: true,
        version: 3,
        revision: 4,
        executorId: "alice",
        reviewedBy: "admin",
        coauthorIds: "bob",
        lastRun: "completed",
      }),
      triggerRow("tr-2", "Pending nightly action", {
        targetKind: "action",
        targetName: "Sync ledger",
        status: "PENDING_REVIEW",
        enabled: false,
        version: 1,
        revision: 2,
        executorId: "carol",
      }),
    ];

    const route = mountTriggersRoute({
      onRead(body) {
        const member = body.memberPath[0]?.member;
        if (member === "appFilter") return Response.json({ status: "ready", value: [{ key: "", label: "All", count: 2 }, { key: "workflow", label: "Workflow", count: 1 }, { key: "action", label: "Action", count: 1 }] });
        if (member === "tasks") return Response.json({ status: "ready", value: rows });
        return Response.json({ status: "ready", value: rows[0] });
      },
    });

    const host = await route.open();
    await vi.waitFor(() => {
      expect(host.querySelectorAll(".sdk-sts-card")).toHaveLength(2);
    });

    expect(host.textContent).toContain("Task triggers");
    const cards = [...host.querySelectorAll<HTMLElement>(".sdk-sts-card")];
    // Published workflow card: shows version, reviewer, executor, coauthors, switch, and "Workflow started" instead of "Completed".
    expect(cards[0]!.textContent).toContain("Approval workflow");
    expect(cards[0]!.textContent).toContain("Published · v3");
    expect(cards[0]!.textContent).toContain("Executor: alice");
    expect(cards[0]!.textContent).toContain("Reviewed by: admin");
    expect(cards[0]!.textContent).toContain("Coauthors: bob");
    expect(cards[0]!.textContent).toContain("Workflow started");
    expect(cards[0]!.querySelector(".el-switch")).not.toBeNull();

    // Pending review card remains visible for inspection, but Trigger definitions are not written here.
    expect(cards[1]!.textContent).toContain("Pending review · v1");
    expect(cards[1]!.querySelector(".el-switch")).toBeNull();
    expect(cards[1]!.querySelector('[data-operation="publish"]')).toBeNull();
    expect(route.sent.some(({ path }) => path === "/api/panel-operations/intents")).toBe(false);
  });

  it("shows canonical trigger logic in the selected trigger records", async () => {
    const row = triggerRow("tr-queue", "Queue review", {
      targetKind: "workflow",
      targetName: "Employee review",
      status: "PUBLISHED",
      enabled: true,
      version: 2,
      revision: 3,
      executorId: "hr",
      triggerLogic: [
        "Source: queue · queueName=review-inbox · orderingKey=employeeId · maxConcurrency=1",
        "Activation: workflow · employee-review",
        'Parameters: {"inputs":{"department":"HR"}}',
      ].join("\n"),
    });
    const route = mountTriggersRoute({
      onRead(body) {
        const member = body.memberPath[0]?.member;
        if (member === "appFilter") return Response.json({ status: "ready", value: [{ key: "", label: "All", count: 1 }] });
        if (member === "tasks") return Response.json({ status: "ready", value: [row] });
        if (member === "history") return Response.json({ status: "ready", value: { rows: [] } });
        if (member === "detailSummary" || member === "detailHeader") return Response.json({ status: "ready", value: row });
        return Response.json({ status: "ready", value: row });
      },
    });

    const host = await route.open();
    const card = await vi.waitFor(() => {
      const item = host.querySelector<HTMLElement>(".sdk-sts-card");
      expect(item).not.toBeNull();
      return item!;
    });
    card.click();
    await vi.waitFor(() => {
      expect([...document.body.querySelectorAll(".sdk-object-summary")].map(element => element.textContent))
        .toContainEqual(expect.stringContaining("Trigger logic"));
    });
    expect(document.body.textContent).toContain("Source: queue · queueName=review-inbox · orderingKey=employeeId · maxConcurrency=1");
    expect(document.body.textContent).toContain("Activation: workflow · employee-review");
  });

  it("formats nextRun with the same local date-time formatter as lastRunAt and displays localized lastRun in the detail drawer", async () => {
    const nextRunIso = "2026-12-15T02:25:00Z";
    const lastRunIso = "2026-12-14T02:25:00Z";
    const row = triggerRow("tr-r61", "Nightly sync", {
      targetKind: "action",
      targetName: "Sync ledger",
      status: "PUBLISHED",
      enabled: true,
      version: 1,
      revision: 2,
      executorId: "alice",
      nextRun: nextRunIso,
      lastRun: "Completed",
      lastRunStatus: "completed",
      lastRunAt: lastRunIso,
    });
    const route = mountTriggersRoute({
      onRead(body) {
        const member = body.memberPath[0]?.member;
        if (member === "appFilter") return Response.json({ status: "ready", value: [{ key: "", label: "All", count: 1 }] });
        if (member === "tasks") return Response.json({ status: "ready", value: [row] });
        if (member === "history") return Response.json({ status: "ready", value: { rows: [] } });
        return Response.json({ status: "ready", value: row });
      },
    });

    const host = await route.open();
    const card = await vi.waitFor(() => {
      const item = host.querySelector<HTMLElement>(".sdk-sts-card");
      expect(item).not.toBeNull();
      return item!;
    });
    card.click();

    const summaryText = await vi.waitFor(() => {
      const summary = document.body.querySelector<HTMLElement>(".el-drawer .sdk-object-summary");
      expect(summary?.textContent).toContain("Next run");
      return summary!.textContent!;
    });
    expect(summaryText).toContain("Completed");
    expect(summaryText).not.toContain("completed");
    expect(summaryText).toContain(formatReaderDateTime(nextRunIso, "en"));
    expect(summaryText).toContain(formatReaderDateTime(lastRunIso, "en"));
    expect(summaryText).not.toContain(nextRunIso);
    expect(summaryText).not.toContain(lastRunIso);
  });

  it("loads all triggers by default and restores them when the status filter is cleared", async () => {
    const rows = [
      triggerRow("tr-1", "Approval dispatch", {
        targetKind: "workflow", targetName: "Approval workflow", status: "PUBLISHED",
        enabled: true, version: 1, revision: 2, executorId: "alice",
      }),
      triggerRow("tr-2", "Pending nightly action", {
        targetKind: "action", targetName: "Sync ledger", status: "PENDING_REVIEW",
        enabled: false, version: 1, revision: 2, executorId: "carol",
      }),
    ];
    const route = mountTriggersRoute({
      onRead(body) {
        if (body.memberPath[0]?.member !== "tasks") return Response.json({ status: "empty" });
        const status = platformTaskStatusSchema.optional().parse(body.inputs.status ?? undefined);
        const value = status === undefined ? rows : rows.filter((row) => row.fields.status === status);
        return Response.json({ status: "ready", value });
      },
    });

    const host = await route.open();
    const waitForCards = (count: number) => vi.waitFor(() => {
      expect(host.querySelectorAll(".sdk-sts-card")).toHaveLength(count);
    });
    async function selectStatus(label: string) {
      host.querySelector<HTMLElement>(".schedules-status-filter .el-select__wrapper")!.click();
      const option = await vi.waitFor(() => {
        const item = [...document.querySelectorAll<HTMLElement>(".el-select-dropdown__item")]
          .find((item) => item.textContent?.trim() === label);
        expect(item).toBeDefined();
        return item!;
      });
      option.click();
    }

    await waitForCards(2);
    await selectStatus("Published");
    await waitForCards(1);
    expect(host.querySelector(".sdk-sts-card")?.textContent).toContain("Approval dispatch");
    await selectStatus("All statuses");
    await waitForCards(2);
    await selectStatus("Unused");
    const clear = await vi.waitFor(() => {
      const button = host.querySelector<HTMLButtonElement>(".schedules-empty-actions-bar button");
      expect(button).not.toBeNull();
      return button!;
    });
    clear.click();
    await waitForCards(2);
  });

  it("keeps trigger definitions read-only while retaining filters and run history", async () => {
    const formReads: DataReadRequest[] = [];
    const rows = [
      triggerRow("tr-1", "Approval dispatch", {
        targetKind: "workflow",
        targetName: "Approval workflow",
        status: "PUBLISHED",
        enabled: true,
        version: 1,
        revision: 2,
        executorId: "alice",
      }),
    ];
    const route = mountTriggersRoute({
      onRead(body) {
        const member = body.memberPath[0]?.member;
        if (member === "appFilter") return Response.json({ status: "ready", value: [{ key: "", label: "All", count: 1 }] });
        if (member === "tasks") return Response.json({ status: "ready", value: rows });
        if (member === "executorPicker" || member === "coauthorsPicker") {
          return Response.json({ status: "ready", value: { options: [{ primaryKey: "alice", value: "alice", label: "Alice" }, { primaryKey: "bob", value: "bob", label: "Bob" }] } });
        }
        if (member === "newForm" || member === "editForm") {
          formReads.push(body);
          return Response.json({ status: "ready", value: sampleForm });
        }
        return Response.json({ status: "ready", value: rows[0] });
      },
    });

    const host = await route.open();
    await vi.waitFor(() => expect(host.textContent).toContain("Approval dispatch"));

    expect(host.querySelector('[data-action="new-task"]')).toBeNull();
    expect(host.querySelector('[data-local-action="edit"]')).toBeNull();
    expect(host.querySelector('[data-local-action="delete"]')).toBeNull();
    expect(document.body.querySelector('[data-form="create"]')).toBeNull();
    expect(document.body.querySelector('[data-form="edit"]')).toBeNull();
    expect(formReads).toHaveLength(0);
    expect(route.router.currentRoute.value.fullPath).toBe("/ontology/assets/triggers");
  });
});
