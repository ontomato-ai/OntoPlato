import { productProjectionSchema } from "@ontomato/contracts/product-panels";
import { afterEach, describe, expect, it, vi } from "vitest";
import { h } from "vue";
import { ElMessage } from "element-plus/es/components/message/index";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { appsSdkComponentCatalogEntrySchema } from "@ontomato/contracts/apps-sdk";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { definePanel } from "@ontomato/contracts/panel-manifest";
import type { ProductPanelReadRequest } from "@ontomato/contracts/panel-host";
import { currentPanelRecordSchema, type ProductProjection } from "@ontomato/contracts/product-panels";
import {
  ADD_MODEL_ENTRY,
  DELETE_MODEL_CONNECTION,
  DELETE_MODEL_ENTRY,
  DISCOVER_MODEL_CONNECTION,
  MODEL_CONNECTION,
  MODEL_ENTRY,
  MODEL_USAGE,
  PAUSE_VECTOR_REBUILD,
  REBUILD_VECTORS,
  TEST_MODEL_CONNECTION,
  platformObjectTypes,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { randomId } from "@ontomato/contracts/random-id";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import { components } from "../../../../../packages/apps-sdk/src/catalogue";
import { useApplicationCatalog } from "../../../../../packages/platform-web/src/catalog";
import PanelApplicationRoute from "../../../../../packages/platform-web/src/pages/PanelApplicationRoute.vue";
import connectionsSource from "../../../../../packages/builtin-panels/settings/model-connections/panel.json";
import connectionsHtml from "../../../../../packages/builtin-panels/settings/model-connections/panel.html?raw";
import connectionsModule from "../../../../../packages/builtin-panels/settings/model-connections/panel.mjs?raw";
import usageSource from "../../../../../packages/builtin-panels/settings/model-usage/panel.json";
import usageHtml from "../../../../../packages/builtin-panels/settings/model-usage/panel.html?raw";
import usageModule from "../../../../../packages/builtin-panels/settings/model-usage/panel.mjs?raw";
import {
  humanIntents,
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

const appId = "settings";
const connectionsUse = panelUse(
  "model-connections",
  "model-connections",
  "builtin-product-model-connections",
  "/settings/model-config/providers",
);
const usageUse = {
  ...panelUse(
    "model-usage",
    "model-usage",
    "builtin-product-model-usage",
    "/settings/model-config/usage",
  ),
  inputs: {
    domain: { literal: { className: MODEL_USAGE, primaryKey: "domain" } },
  },
};

const READ_OPS = new Set([DISCOVER_MODEL_CONNECTION, TEST_MODEL_CONNECTION]);
const FORM_SAVE_OPS = new Set([`${MODEL_CONNECTION}.save`, ADD_MODEL_ENTRY, `${MODEL_ENTRY}.save`, `${MODEL_USAGE}.save`]);

const objectTypes = Object.fromEntries(
  Object.entries(platformObjectTypes).map(([type, entry]) => [
    type,
    platformTypeTableEntrySchema.parse({
      ...entry,
      operations: entry.operations?.map((id) => {
        const readOnly = READ_OPS.has(id);
        const form = FORM_SAVE_OPS.has(id);
        return {
          id,
          kind: form ? "form.save" : "action",
          effect: readOnly ? "read" : "write",
          batch: false,
          inputSchema: {},
          target: readOnly ? { source: "none" } : form ? { source: "draft" } : { source: "input", input: "target" },
        };
      }),
    }),
  ]),
);

const catalogue = components.map((component) =>
  appsSdkComponentCatalogEntrySchema.parse({
    ...component,
    ...(component.componentId === "OperationButton" ? { config: [{ name: "operation", type: "string", required: true, description: "Operation" }] } : {}),
    ports: { props: [], events: [], slots: [] },
  }),
);

function buildPanel(
  panelId: string,
  name: string,
  source: typeof connectionsSource | typeof usageSource,
  html: string,
  module: string,
) {
  const { members: authoring, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
  const projections = new Map<string, ProductProjection>();
  const members = Object.fromEntries(
    Object.entries(authoring).map(([memberName, definition]) => {
      if (!("component" in definition)) throw new Error(`Expected authored projection for ${memberName}`);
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
        createdAt: "2026-11-23T00:00:00Z",
        updatedAt: "2026-11-23T00:00:00Z",
      }));
      return [memberName, { ...placement, target: { projectionId: definition.id! } }];
    }),
  );
  return {
    panel: currentPanelRecordSchema.parse({
      ...panelRecord(panelId, name, definePanel({ ...manifest, members })),
      visibility: "platform" as const,
      domainId: null,
      ownerId: null,
      editable: false,
      content: { ...source.content, html, module },
    }),
    projections,
  };
}

const builtConnections = buildPanel(
  connectionsUse.panelId,
  "Providers & models",
  connectionsSource,
  connectionsHtml,
  connectionsModule,
);
const builtUsage = buildPanel(
  usageUse.panelId,
  "Model usage",
  usageSource,
  usageHtml,
  usageModule,
);

let unmount = () => {};
afterEach(async () => {
  unmount();
  unmount = () => {};
  useApplicationCatalog().applications.value = [];
  await leaveFrame();
  vi.restoreAllMocks();
});

async function openBuiltPanel(
  use: typeof connectionsUse | typeof usageUse,
  built: ReturnType<typeof buildPanel>,
  handlers: {
    read: (request: ProductPanelReadRequest) => Response;
    readOperation?: (body: Record<string, unknown>) => Response;
    /** Node's coordinator for the reader's writes (`humanIntents`). */
    intents?: (sent: Sent) => Response | undefined;
  },
) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      {
        path: "/",
        component: { render: () => h(RouterView) },
        children: [
          { path: "/settings/model-config/providers", component: PanelApplicationRoute, props: { applicationId: appId } },
          { path: "/settings/model-config/usage", component: PanelApplicationRoute, props: { applicationId: appId } },
        ],
      },
    ],
  });

  installPlatform(async (sent: Sent) => {
    const { path } = sent;
    if (path === "/api/data-query/platform/applications") {
      return Response.json({
        data: [{
          id: appId,
          kind: "native",
          rail: "bottom",
          category: "admin",
          sort: 20,
          entry: { path: "/settings", renderer: "settings" },
          names: { en: "System settings" },
          descriptions: {},
          icon: "settings",
          panelUses: [connectionsUse, usageUse],
        }],
      });
    }
    if (path === "/api/product-panels/application-entry") {
      return Response.json({
        applicationId: appId,
        use,
        allowStandalone: false,
        frame: null,
        content: null,
        menu: { singleEntry: false, groups: [], panelUses: [connectionsUse, usageUse] },
      });
    }
    if (path === `/api/data-query/platform/applications/${appId}/panel-uses`) {
      return Response.json({
        data: { applicationId: appId, entry: { path: "/settings", renderer: "settings" }, panelUses: [connectionsUse, usageUse] },
      });
    }
    if (path === `/api/product-panels/${use.panelId}`) {
      return panelAnswer(built.panel, sent);
    }
    if (path === `/api/product-panels/${use.panelId}/snapshot`) {
      return panelSnapshot(built.panel, Object.fromEntries(built.projections), sent);
    }
    if (path.startsWith("/api/product-projections/")) {
      const id = decodeURIComponent(path.slice("/api/product-projections/".length));
      const projection = built.projections.get(id);
      if (projection) return Response.json({ projection });
    }
    if (path === "/api/product-panels/read") {
      return handlers.read(sent.body as ProductPanelReadRequest);
    }
    if (path === "/api/panel-operations/read" && handlers.readOperation) {
      return handlers.readOperation(sent.body as Record<string, unknown>);
    }
    if (path === "/api/product-panels/page-skill") {
      return Response.json({ pageKey: use.pageKey, applicationId: appId, useId: use.id, panelId: use.panelId, skills: [] });
    }
    return handlers.intents?.(sent) ?? nothingAt(sent);
  }, router);

  useApplicationCatalog().applications.value = [{
    id: appId,
    kind: "native",
    rail: "bottom",
    category: "admin",
    sort: 20,
    entry: { path: "/settings", renderer: "settings" },
    scheduleAdapter: null,
    releaseId: null,
    names: { en: "System settings" },
    descriptions: {},
    icon: "settings",
    panelUses: [connectionsUse, usageUse],
  }];
  await router.push(use.path);
  await router.isReady();
  const mounted = mountPlatformPage(() => h(RouterView), router);
  unmount = () => {
    mounted.app.unmount();
    mounted.element.remove();
  };
  return { router };
}

describe("built-in model panels", () => {
  it("keeps many providers inside the page with the provider list scrolling in the sidebar", () => {
    const css = connectionsHtml.match(/<style[^>]*>([\s\S]*?)<\/style>/)?.[1] ?? "";
    expect(css).toMatch(/\.mc-page\s*\{[^}]*height:\s*100%;[^}]*overflow:\s*hidden;/s);
    expect(css).toMatch(/\.mc-connections-list\s*\{[^}]*flex:\s*1 1 auto;[^}]*min-height:\s*0;[^}]*overflow:\s*hidden;/s);
    expect(connectionsHtml).toMatch(/<projection\s+[^>]*slot="connections"[^>]*class="mc-connections-list"/s);
  });

  it("mounts the model connections panel with a blank password input, tests a model row, and discovers models", async () => {
    const readOps: Record<string, unknown>[] = [];
    await openBuiltPanel(connectionsUse, builtConnections, {
      read(request) {
        const slot = request.memberPath.at(-1)!.member;
        if ("operations" in request && request.operations) {
          if (slot === "connectionForm") {
            return Response.json({
              status: "ready",
              value: {
                save: {
                  kind: "form.save",
                  handlerRef: `${MODEL_CONNECTION}.save`,
                  label: "Save connection",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          if (slot === "deleteConnection") {
            return Response.json({
              status: "ready",
              value: {
                delete: {
                  kind: "action",
                  handlerRef: DELETE_MODEL_CONNECTION,
                  label: "Delete connection",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          if (slot === "discoverModels") {
            return Response.json({
              status: "ready",
              value: {
                discover: {
                  kind: "action",
                  handlerRef: DISCOVER_MODEL_CONNECTION,
                  label: "Fetch model list",
                  effect: "read",
                  target: { source: "none" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          if (slot === "modelsList") {
            return Response.json({
              status: "ready",
              value: {
                testModel: {
                  kind: "action",
                  handlerRef: TEST_MODEL_CONNECTION,
                  label: "Test",
                  effect: "read",
                  target: { source: "none" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
                deleteModel: {
                  kind: "action",
                  handlerRef: DELETE_MODEL_ENTRY,
                  label: "Delete",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          if (slot === "createModelForm") {
            return Response.json({
              status: "ready",
              value: {
                save: {
                  kind: "form.save",
                  handlerRef: ADD_MODEL_ENTRY,
                  label: "Add model",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          return Response.json({ status: "ready", value: {} });
        }
        if (slot === "connections") {
          return Response.json({
            status: "ready",
            value: [{
              primaryKey: "openai-main",
              label: "openai-main",
              subtitle: "OpenAI / OpenAI Compatible (Responses) · 1 models",
              fields: { provider: "openai", providerLabel: "OpenAI", apiBase: "https://api.openai.com/v1", modelCount: "1" },
            }],
          });
        }
        if (slot === "connectionHeader") {
          return Response.json({
            status: "ready",
            value: {
              primaryKey: "openai-main",
              label: "openai-main",
              subtitle: "OpenAI · 1 models",
              fields: {},
              outputs: { provider: "openai", supportsEmbeddings: true, modelCount: 1 },
            },
          });
        }
        if (slot === "connectionForm") {
          return Response.json({
            status: "ready",
            value: {
              values: { name: "openai-main", provider: "openai", apiBase: "https://api.openai.com/v1", apiKey: "" },
              fields: [
                { path: "/name", label: "Connection name", required: true, readOnly: true, valueSchema: { type: "string" }, control: { kind: "text" } },
                { path: "/apiKey", label: "API key", required: false, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text", secret: true } },
              ],
              errors: [],
              save: { method: "POST", path: "/api/data-query/model-settings/save", bodySchema: {} },
            },
          });
        }
        if (slot === "modelsList") {
          return Response.json({
            status: "ready",
            value: [{
              primaryKey: "gpt-4o",
              className: MODEL_ENTRY,
              label: "gpt-4o",
              fields: {
                nameParts: ["gpt-4o", "Default chat"],
                upstreamModel: "gpt-4o",
                type: "chat",
                typeLabel: "Chat",
                specs: { kind: "json", value: { text: "256K", capabilities: [{ icon: "◉", label: "Image input" }] } },
                defaultTag: "Default chat",
              },
            }],
            rowOperations: {
              [`${MODEL_ENTRY}:gpt-4o`]: {
                testModel: { available: true },
                deleteModel: { available: true },
              },
            },
          });
        }
        if (slot === "usagesList") {
          return Response.json({ status: "empty" });
        }
        if (slot === "createModelForm") {
          const restored = request.runtimeParams?.changedField === "/capabilities";
          return Response.json({
            status: "ready",
            value: {
              values: {
                name: "", model: "", contextWindow: null, capabilities: restored ? ["reasoning"] : ["vision"],
                directoryOverrides: restored ? [] : ["capabilities"],
              },
              sections: [{ key: "capabilities", title: "Capabilities" }, { key: "parameters", title: "Parameters" },
                { key: "request", title: "Headers and request body" }],
              fields: [
                { path: "/name", label: "Public name", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
                { path: "/model", label: "Upstream model ID", required: true, readOnly: false, valueSchema: { type: "string" }, control: { kind: "text" } },
                { path: "/capabilities", label: "Capabilities", section: "capabilities", required: false, readOnly: false,
                  valueSchema: { type: ["array", "null"] }, refreshOnChange: true,
                  control: { kind: "select", multiple: true, options: [
                    { value: "vision", label: "Image input", description: null, disabled: false, disabledReason: null },
                    { value: "reasoning", label: "Reasoning", description: null, disabled: false, disabledReason: null },
                  ] } },
                { path: "/contextWindow", label: "Context window", section: "parameters", required: false, readOnly: false,
                  valueSchema: { type: ["number", "null"] }, control: { kind: "number", presentation: "stepper", placeholder: "262144" } },
              ],
              errors: [],
              save: { method: "POST", path: "/api/data-query/model-settings/add-model", bodySchema: {} },
            },
          });
        }
        return Response.json({ status: "empty" });
      },
      readOperation(body) {
        readOps.push(body);
        if (String(body.operationId).endsWith(".testModel")) {
          return Response.json({ kind: "json", value: { type: "chat", content: "pong" } });
        }
        return Response.json({ kind: "json", value: { models: [{ id: "gpt-4o" }, { id: "gpt-4.1" }] } });
      },
    });

    await vi.waitFor(() => {
      const apiKeyInput = document.querySelector<HTMLInputElement>('[data-field="/apiKey"] input');
      expect(apiKeyInput?.type).toBe("password");
      expect(apiKeyInput?.value).toBe("");
    });

    const testBtn = await vi.waitFor(() => {
      const btn = document.querySelector<HTMLButtonElement>('[data-operation="testModel"]');
      expect(btn).not.toBeNull();
      return btn!;
    });
    testBtn.click();

    await vi.waitFor(() => {
      expect(document.querySelector(".mc-test-status")?.textContent).toContain("pong");
    });
    expect(readOps.some((entry) => String(entry.operationId).endsWith(".testModel"))).toBe(true);

    const discoverBtn = [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Fetch model list")!;
    discoverBtn.click();

    await vi.waitFor(() => {
      expect(document.body.textContent).toContain("gpt-4.1");
    });
    expect(readOps.some((entry) => String(entry.operationId).endsWith(".discover"))).toBe(true);

    const addManuallyBtn = [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Add manually");
    expect(addManuallyBtn).toBeDefined();
    addManuallyBtn!.click();

    const cancelBtn = await vi.waitFor(() => {
      const actions = document.querySelector(".sdk-owner-form-actions");
      expect(actions).not.toBeNull();
      const buttons = [...actions!.querySelectorAll<HTMLButtonElement>("button")];
      expect(buttons.map((button) => button.textContent?.trim())).toEqual(["Cancel", "Add model"]);
      return buttons[0]!;
    });
    cancelBtn.click();

    await vi.waitFor(() => {
      expect(document.querySelector(".sdk-owner-form-actions")).toBeNull();
    });
    const addModel = [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Add model");
    expect(addModel).toBeDefined();
    addModel!.click();

    const parameterTab = await vi.waitFor(() => {
      const tab = [...document.querySelectorAll<HTMLButtonElement>(".mc-model-form-tabs [role=tab]")]
        .find((item) => item.textContent?.trim() === "Parameters");
      expect(tab).toBeDefined();
      return tab!;
    });
    parameterTab.click();
    await vi.waitFor(() => {
      expect(document.querySelector('[data-field="/model"] input')).not.toBeNull();
      expect(document.querySelector('[data-field="/contextWindow"] input')?.getAttribute("placeholder")).toBe("262144");
    });
    const preset = [...document.querySelectorAll<HTMLButtonElement>(".mc-model-form-presets button")]
      .find((item) => item.textContent?.trim() === "128K")!;
    preset.click();
    await vi.waitFor(() =>
      expect(document.querySelector<HTMLInputElement>('[data-field="/contextWindow"] input')?.value).toBe("131072"));

    const capabilityTab = [...document.querySelectorAll<HTMLButtonElement>(".mc-model-form-tabs [role=tab]")]
      .find(button => button.textContent?.trim() === "Capabilities")!;
    capabilityTab.click();
    const restoreDirectory = () => [...document.querySelectorAll<HTMLButtonElement>('[data-field="/capabilities"] button')]
      .find(button => button.textContent?.trim() === "Follow directory");
    const restoreButton = await vi.waitFor(() => {
      expect(document.querySelector('[data-field="/capabilities"]')?.textContent).toContain("Image input");
      expect(restoreDirectory()).toBeDefined();
      return restoreDirectory()!;
    });
    restoreButton.click();
    await vi.waitFor(() => {
      expect(document.querySelector('[data-field="/capabilities"]')?.textContent).toContain("Reasoning");
      expect(restoreDirectory()).toBeUndefined();
    });
  });

  /*
   * The provider's models are a list read from the selected provider (`models`, rows of `platform:ModelEntry`). Deleting
   * one from its row, the owner names that type among the ones whose lists follow the write; the list is then read again
   * from the owner and the deleted row leaves without the page being refreshed (reported 2026-12-08: the row stayed).
   */
  it("reads the provider's model list again once a row's delete returns, so the deleted model leaves", async () => {
    const model = (primaryKey: string) => ({
      primaryKey, className: MODEL_ENTRY, label: primaryKey,
      fields: { nameParts: [primaryKey], type: "chat", typeLabel: "Chat", specs: { kind: "json", value: { text: "128K", capabilities: [] } } },
    });
    let models = ["gpt-4o", "gpt-4.1"];
    let modelReads = 0;
    await openBuiltPanel(connectionsUse, builtConnections, {
      read(request) {
        const slot = request.memberPath.at(-1)!.member;
        if ("operations" in request && request.operations) {
          return Response.json({
            status: "ready",
            value: slot === "modelsList"
              ? {
                  deleteModel: {
                    kind: "action", handlerRef: DELETE_MODEL_ENTRY, label: "Delete", effect: "write",
                    target: { source: "row" }, inputSchema: {}, resultSchema: {}, batch: false,
                  },
                }
              : {},
          });
        }
        if (slot === "connections") {
          return Response.json({ status: "ready", value: [{ primaryKey: "openai-main", label: "openai-main", fields: {} }] });
        }
        if (slot === "modelsList") {
          modelReads += 1;
          return Response.json({
            status: "ready",
            value: models.map(model),
            rowOperations: Object.fromEntries(models.map((name) => [`${MODEL_ENTRY}:${name}`, { deleteModel: { available: true } }])),
          });
        }
        return Response.json({ status: "empty" });
      },
      // The owner's delete as `modelEntries.delete` answers it: the entry removed, and the types whose lists follow.
      intents: humanIntents((_operationId, { target }) => {
        if (target?.kind !== "object") throw new Error("A model's delete names the model it deletes");
        const removed = { objectType: MODEL_ENTRY, primaryKey: target.primaryKey };
        models = models.filter((name) => name !== removed.primaryKey);
        return {
          kind: "success", data: {},
          affected: { objects: [removed], objectTypes: [MODEL_CONNECTION, MODEL_ENTRY, MODEL_USAGE], removed: [removed] },
        };
      }),
    });

    const rowNames = () => [...document.querySelectorAll<HTMLElement>("tr[data-row-item='true']")]
      .map((row) => row.textContent ?? "");
    const deleteButton = await vi.waitFor(() => {
      const row = [...document.querySelectorAll<HTMLElement>("tr[data-row-item='true']")]
        .find((item) => item.textContent?.includes("gpt-4o"));
      const button = row?.querySelector<HTMLButtonElement>('[data-operation="deleteModel"]');
      if (!button || button.disabled) throw new Error("The row's delete is not ready");
      return button;
    });
    expect(rowNames()).toHaveLength(2);
    const readsBefore = modelReads;
    deleteButton.click();

    await vi.waitFor(() => expect(models).toEqual(["gpt-4.1"]));
    await vi.waitFor(() => {
      expect(modelReads).toBeGreaterThan(readsBefore);
      expect(rowNames()).toHaveLength(1);
    });
    expect(rowNames()[0]).toContain("gpt-4.1");
  });

  /*
   * The provider's header is the provider's own record: "· N models", and the `modelCount` and `existingModelIds` outputs
   * the model fetch marks added models by. A model's delete names the provider it belongs to among the objects it
   * changed, so the header is read again and the fetch no longer offers the deleted model as added (reported
   * 2026-12-08: the header kept the old count and the fetch still marked the deleted model).
   */
  it("reads the provider's own record again once a model's delete names it, so its count and added models follow", async () => {
    const model = (primaryKey: string) => ({
      primaryKey, className: MODEL_ENTRY, label: primaryKey,
      fields: { nameParts: [primaryKey], type: "chat", typeLabel: "Chat", specs: { kind: "json", value: { text: "128K", capabilities: [] } } },
    });
    const action = (handlerRef: string, effect: "read" | "write", target: Record<string, unknown>) => ({
      kind: "action", handlerRef, label: handlerRef, effect, target, inputSchema: {}, resultSchema: {}, batch: false,
    });
    let models = ["gpt-4o", "gpt-4.1"];
    await openBuiltPanel(connectionsUse, builtConnections, {
      read(request) {
        const slot = request.memberPath.at(-1)!.member;
        if ("operations" in request && request.operations) {
          const value = slot === "modelsList" ? { deleteModel: action(DELETE_MODEL_ENTRY, "write", { source: "row" }) }
            : slot === "discoverModels" ? { discover: action(DISCOVER_MODEL_CONNECTION, "read", { source: "none" }) }
            : {};
          return Response.json({ status: "ready", value });
        }
        if (slot === "connections") {
          return Response.json({ status: "ready", value: [{ primaryKey: "openai-main", label: "openai-main", fields: {} }] });
        }
        if (slot === "connectionHeader") {
          return Response.json({
            status: "ready",
            value: {
              primaryKey: "openai-main", label: "openai-main", subtitle: `OpenAI · ${models.length} models`, fields: {},
              outputs: { provider: "openai", supportsEmbeddings: true, modelCount: models.length, existingModelIds: JSON.stringify(models) },
            },
          });
        }
        if (slot === "modelsList") {
          return Response.json({
            status: "ready",
            value: models.map(model),
            rowOperations: Object.fromEntries(models.map((name) => [`${MODEL_ENTRY}:${name}`, { deleteModel: { available: true } }])),
          });
        }
        return Response.json({ status: "empty" });
      },
      readOperation: () => Response.json({ kind: "json", value: { models: [{ id: "gpt-4o" }, { id: "gpt-4.1" }] } }),
      // The owner's delete as `modelEntries.delete` answers it: the entry removed, and the provider it belonged to.
      intents: humanIntents((_operationId, { target }) => {
        if (target?.kind !== "object") throw new Error("A model's delete names the model it deletes");
        const removed = { objectType: MODEL_ENTRY, primaryKey: target.primaryKey };
        models = models.filter((name) => name !== removed.primaryKey);
        return {
          kind: "success", data: {},
          affected: {
            objects: [removed, { objectType: MODEL_CONNECTION, primaryKey: "openai-main" }],
            objectTypes: [MODEL_CONNECTION, MODEL_ENTRY, MODEL_USAGE],
            removed: [removed],
          },
        };
      }),
    });

    const deleteButton = await vi.waitFor(() => {
      expect(document.body.textContent).toContain("OpenAI · 2 models");
      const row = [...document.querySelectorAll<HTMLElement>("tr[data-row-item='true']")]
        .find((item) => item.textContent?.includes("gpt-4o"));
      const button = row?.querySelector<HTMLButtonElement>('[data-operation="deleteModel"]');
      if (!button || button.disabled) throw new Error("The row's delete is not ready");
      return button;
    });
    deleteButton.click();

    await vi.waitFor(() => {
      expect(models).toEqual(["gpt-4.1"]);
      expect(document.body.textContent).toContain("OpenAI · 1 models");
    });
    [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Fetch model list")!.click();
    const added = (id: string) => [...document.querySelectorAll<HTMLElement>(".mc-discover-row")]
      .find((row) => row.querySelector(".mc-discover-name")?.textContent?.trim() === id)
      ?.querySelector(".mc-discover-added") ?? null;
    await vi.waitFor(() => {
      expect(added("gpt-4.1")).not.toBeNull();
      expect(document.querySelectorAll(".mc-discover-row")).toHaveLength(2);
    });
    expect(added("gpt-4o")).toBeNull();
  });

  it("mounts model-usage panel, shows domain defaults, vector rebuild banner/button from owner outputs, and agent usages", async () => {
    await openBuiltPanel(usageUse, builtUsage, {
      read(request) {
        const slot = request.memberPath.at(-1)!.member;
        if ("operations" in request && request.operations) {
          if (slot === "usageForm") {
            return Response.json({
              status: "ready",
              value: {
                save: {
                  kind: "form.save",
                  handlerRef: `${MODEL_USAGE}.save`,
                  label: "Save model usage",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          if (slot === "rebuildVectors") {
            return Response.json({
              status: "ready",
              value: {
                rebuildVectors: {
                  kind: "action",
                  handlerRef: REBUILD_VECTORS,
                  label: "Rebuild vectors",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          if (slot === "pauseVectorRebuild") {
            return Response.json({
              status: "ready",
              value: {
                pauseVectorRebuild: {
                  kind: "action",
                  handlerRef: PAUSE_VECTOR_REBUILD,
                  label: "Pause rebuild",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          return Response.json({ status: "ready", value: {} });
        }
        if (slot === "usageForm") {
          return Response.json({
            status: "ready",
            value: {
              values: { defaultSelection: { modelId: "gpt-4o", reasoningLevel: "low" }, embeddingModel: "embed-3" },
              sections: [{ key: "defaults", title: "Domain defaults" }],
              fields: [
                {
                  path: "/defaultSelection",
                  section: "defaults",
                  label: "Domain default chat model",
                  required: false,
                  readOnly: false,
                  valueSchema: { type: "object" },
                  control: {
                    kind: "select",
                    presentation: "cascade",
                    options: [
                      { value: { modelId: null }, label: "No default", description: null, disabled: false, disabledReason: null },
                      { value: { modelId: "gpt-4o" }, label: "Default (omit)", groupPath: ["gpt-4o"], description: null, disabled: false, disabledReason: null },
                      { value: { modelId: "gpt-4o", reasoningLevel: "low" }, label: "Low", groupPath: ["gpt-4o"], description: null, disabled: false, disabledReason: null },
                    ],
                  },
                },
                {
                  path: "/embeddingModel",
                  section: "defaults",
                  label: "Domain embedding model",
                  required: false,
                  readOnly: false,
                  valueSchema: { type: "string" },
                  control: {
                    kind: "select",
                    options: [
                      { value: "@none", label: "No embedding", description: null, disabled: false, disabledReason: null },
                      { value: "embed-3", label: "embed-3 · 1536 dim", description: null, disabled: false, disabledReason: null },
                    ],
                  },
                },
              ],
              errors: [],
              save: { method: "POST", path: "/api/data-query/model-settings/save", bodySchema: {} },
            },
          });
        }
        if (slot === "vectorStatus") {
          return Response.json({
            status: "ready",
            value: {
              primaryKey: "domain",
              label: "Rebuild needed",
              fields: {
                stateLabel: "Rebuild needed",
                progress: "0 / 10",
                message: "Embedding configuration changed; rebuild vectors (0/10).",
                tone: "warning",
              },
              outputs: {
                configured: true,
                state: "PENDING",
                tone: "warning",
                alive: false,
                canRebuild: true,
                canResume: false,
                canPause: false,
              },
            },
          });
        }
        return Response.json({ status: "empty" });
      },
    });

    await vi.waitFor(() => {
      expect(document.body.textContent).toContain("Embedding configuration changed; rebuild vectors (0/10).");
      const form = document.querySelector(".mu-form-wrap");
      // The model and its reasoning level are one field, closed on "model · level".
      expect(form?.querySelector('[data-field="/defaultSelection"] .sdk-form-cascade-value')?.textContent?.trim(),
        form?.textContent?.trim()).toBe("gpt-4o · Low");
      expect(form?.querySelector('[data-field="/defaultReasoningLevel"]')).toBeNull();
    });
    const rebuildBtn = [...document.querySelectorAll<HTMLButtonElement>("button")]
      .find((button) => button.textContent?.trim() === "Rebuild vectors");
    expect(rebuildBtn).toBeDefined();
  });

  /*
   * The vector buttons are named by their owner's formal operation label in the reader's language; the page words only
   * the resume variant the owner has no name for. A successful press is said once, in the owner's own message: a started
   * rebuild as a success, a requested pause as information. A refusal or a cancelled confirmation says no success.
   */
  describe("vector rebuild buttons", () => {
    const owner = {
      en: { rebuild: "Rebuild vectors", pause: "Pause rebuild", started: "Vector rebuild started.", paused: "Vector rebuild pause requested." },
      "zh-CN": { rebuild: "重建向量", pause: "暂停重建", started: "已开始重建向量。", paused: "已请求暂停重建。" },
    } as const;
    type Locale = keyof typeof owner;
    const vectorAction = (handlerRef: string, label: string) => ({
      kind: "action", handlerRef, label, effect: "write", target: { source: "input", input: "target" },
      inputSchema: {}, resultSchema: {}, batch: false,
    });
    const statuses = {
      pending: { state: "PENDING", alive: false, canRebuild: true, canResume: false, canPause: false },
      paused: { state: "PAUSED", alive: false, canRebuild: true, canResume: true, canPause: false },
      running: { state: "RUNNING", alive: true, canRebuild: false, canResume: false, canPause: true },
      pausing: { state: "PAUSING", alive: true, canRebuild: false, canResume: false, canPause: false },
    } as const;
    const domain = { objectType: MODEL_USAGE, primaryKey: "domain" };
    /** The vector owner's success, carrying its own message in the reader's language. */
    const succeeded = (message: string) => ({ kind: "success", data: {}, message, affected: { objects: [domain], objectTypes: [MODEL_USAGE] } });

    afterEach(async () => {
      workbenchI18n().global.locale.value = "en";
      // A message still shown would absorb the next test's same words (Element Plus groups repeats).
      ElMessage.closeAll();
      await vi.waitFor(() => expect(document.querySelector(".el-message")).toBeNull());
    });

    async function openVectorSection(
      locale: Locale,
      status: keyof typeof statuses,
      answer: (operationId: string) => unknown,
      { confirm = false }: { confirm?: boolean } = {},
    ) {
      const dispatched: string[] = [];
      const prepared = new Map<string, { intentId: string; operationId: string; label: string; confirmation: unknown }>();
      await openBuiltPanel(usageUse, builtUsage, {
        read(request) {
          const slot = request.memberPath.at(-1)!.member;
          if ("operations" in request && request.operations) {
            if (slot === "rebuildVectors")
              return Response.json({ status: "ready", value: { rebuildVectors: vectorAction(REBUILD_VECTORS, owner[locale].rebuild) } });
            if (slot === "pauseVectorRebuild")
              return Response.json({ status: "ready", value: { pauseVectorRebuild: vectorAction(PAUSE_VECTOR_REBUILD, owner[locale].pause) } });
            return Response.json({ status: "ready", value: {} });
          }
          if (slot === "vectorStatus") {
            return Response.json({
              status: "ready",
              value: { primaryKey: "domain", label: "", fields: { message: "", tone: "info" }, outputs: { configured: true, tone: "info", ...statuses[status] } },
            });
          }
          return Response.json({ status: "empty" });
        },
        // Node's coordinator for the reader's writes: the rebuild's impact is confirmed where `confirm` asks.
        intents(request) {
          if (request.method === "POST" && request.path === "/api/panel-operations/intents") {
            const { operationId } = request.body as { operationId: string };
            const intent = {
              intentId: randomId(), operationId, label: operationId,
              confirmation: confirm
                ? { kind: "impact", impact: { summary: "Start rebuilding all domain vectors now?", total: 1, objects: [] } }
                : { kind: "none" },
            };
            prepared.set(intent.intentId, intent);
            return Response.json(intent);
          }
          const read = /^\/api\/panel-operation-intents\/([^/?]+)$/.exec(request.path);
          if (read && request.method === "GET") return Response.json(prepared.get(read[1]!));
          const dispatch = /^\/api\/panel-operations\/intents\/([^/]+)\/dispatch$/.exec(request.path);
          if (dispatch && request.method === "POST") {
            const { intentId, operationId } = prepared.get(dispatch[1]!)!;
            dispatched.push(operationId);
            return Response.json({ kind: "dispatched", intentId, outcome: answer(operationId) });
          }
          return undefined;
        },
      });
      workbenchI18n().global.locale.value = locale;
      const button = () => document.querySelector<HTMLButtonElement>(".mu-vector-actions button");
      await vi.waitFor(() => expect(button()).not.toBeNull());
      return { button: () => button()!, dispatched };
    }

    /**
     * Every message the page shows from now on. Element Plus `grouping` is disabled and `panel.notify` deduplicates
     * repeated notifications in a short window without rendering a count badge, so `repeated` must always stay `false`
     * and only one toast element should be added per operation.
     */
    function watchToasts() {
      const added: HTMLElement[] = [];
      const observer = new MutationObserver((records) => {
        for (const record of records) for (const node of record.addedNodes)
          if (node instanceof HTMLElement && node.matches(".el-message")) added.push(node);
      });
      observer.observe(document.body, { childList: true, subtree: true });
      return {
        stop: () => observer.disconnect(),
        seen: () => added.map((toast) => ({
          text: toast.querySelector(".el-message__content")?.textContent?.trim(),
          tone: ["success", "info", "warning", "error"].find((tone) => toast.classList.contains(`el-message--${tone}`)),
          repeated: Boolean(toast.querySelector(".el-message__badge")),
        })),
      };
    }

    it.each(["en", "zh-CN"] as const)("names the rebuild by its owner and says it started once, as a success (%s)", async (locale) => {
      const { button, dispatched } = await openVectorSection(locale, "pending", () => succeeded(owner[locale].started));
      await vi.waitFor(() => expect(button().textContent?.trim()).toBe(owner[locale].rebuild));
      const toasts = watchToasts();
      button().click();
      await vi.waitFor(() => expect(toasts.seen()).toHaveLength(1));
      await new Promise((settle) => setTimeout(settle, 50));
      toasts.stop();
      expect(toasts.seen()).toEqual([{ text: owner[locale].started, tone: "success", repeated: false }]);
      expect(dispatched).toEqual(["rebuildVectors.rebuildVectors"]);
    });

    it.each([
      ["en", "Resume rebuild"],
      ["zh-CN", "继续重建"],
    ] as const)("keeps the page's resume wording on the same rebuild operation and says it once (%s)", async (locale, resume) => {
      const { button, dispatched } = await openVectorSection(locale, "paused", () => succeeded(owner[locale].started));
      await vi.waitFor(() => expect(button().textContent?.trim()).toBe(resume));
      const toasts = watchToasts();
      button().click();
      await vi.waitFor(() => expect(toasts.seen()).toHaveLength(1));
      await new Promise((settle) => setTimeout(settle, 50));
      toasts.stop();
      expect(toasts.seen()).toEqual([{ text: owner[locale].started, tone: "success", repeated: false }]);
      expect(dispatched).toEqual(["rebuildVectors.rebuildVectors"]);
    });

    it.each(["en", "zh-CN"] as const)("names the pause by its owner and says the request once, as information (%s)", async (locale) => {
      const { button, dispatched } = await openVectorSection(locale, "running", () => succeeded(owner[locale].paused));
      await vi.waitFor(() => {
        expect(button().textContent?.trim()).toBe(owner[locale].pause);
        expect(button().disabled).toBe(false);
      });
      const toasts = watchToasts();
      button().click();
      await vi.waitFor(() => expect(toasts.seen()).toHaveLength(1));
      await new Promise((settle) => setTimeout(settle, 50));
      toasts.stop();
      expect(toasts.seen()).toEqual([{ text: owner[locale].paused, tone: "info", repeated: false }]);
      expect(dispatched).toEqual(["pauseVectorRebuild.pauseVectorRebuild"]);
    });

    it.each(["en", "zh-CN"] as const)("keeps the pause shown but disabled while a pause is already requested (%s)", async (locale) => {
      const { button } = await openVectorSection(locale, "pausing", () => succeeded(owner[locale].paused));
      await vi.waitFor(() => expect(button().textContent?.trim()).toBe(owner[locale].pause));
      expect(button().disabled).toBe(true);
    });

    it.each([
      ["pending", "refusal", "VECTOR_REBUILD_FAILED", "Vector rebuild is not needed"],
      ["running", "refusal", "VECTOR_REBUILD_PAUSE_FAILED", "No vector rebuild is running"],
      ["pending", "failure", "VECTOR_REBUILD_FAILED", "Unable to start vector rebuild"],
      ["running", "failure", "VECTOR_REBUILD_PAUSE_FAILED", "Unable to pause vector rebuild"],
    ] as const)("says no success when the owner answers a %s press with a %s", async (status, kind, code, message) => {
      const { button, dispatched } = await openVectorSection("en", status, () => ({ kind, code, message }));
      await vi.waitFor(() => expect(button().disabled).toBe(false));
      const toasts = watchToasts();
      button().click();
      if (kind === "refusal") {
        await vi.waitFor(() => expect(toasts.seen()).toEqual([{ text: message, tone: "error", repeated: false }]));
        await new Promise((settle) => setTimeout(settle, 50));
        toasts.stop();
        expect(document.querySelector(".mu-vector-actions [role='alert']")).toBeNull();
      } else {
        await vi.waitFor(() => expect(document.querySelector(".mu-vector-actions [role='alert']")?.textContent?.trim()).toBe(message));
        await new Promise((settle) => setTimeout(settle, 50));
        toasts.stop();
        expect(toasts.seen()).toEqual([]);
      }
      expect(dispatched).toHaveLength(1);
    });

    it("dispatches nothing and says nothing when the rebuild's confirmation is cancelled", async () => {
      const { button, dispatched } = await openVectorSection("en", "pending", () => succeeded(owner.en.started), { confirm: true });
      await vi.waitFor(() => expect(button().disabled).toBe(false));
      const toasts = watchToasts();
      button().click();
      const cancel = await vi.waitFor(() => {
        const found = [...document.querySelectorAll<HTMLButtonElement>(".el-message-box__btns button, .el-dialog button")]
          .find((candidate) => candidate.textContent?.trim() === "Cancel");
        if (!found) throw new Error("The rebuild's impact is not being confirmed");
        return found;
      });
      cancel.click();
      await new Promise((settle) => setTimeout(settle, 100));
      toasts.stop();
      expect(dispatched).toEqual([]);
      expect(toasts.seen()).toEqual([]);
      expect(document.querySelector(".mu-vector-actions [role='alert']")).toBeNull();
    });
  });

  it("refreshes model-connections header and list after connectionForm save via owner affected without manual refreshObjects", async () => {
    let baseUrl = "https://api.openai.com/v1";
    let headerReads = 0;
    let modelsReads = 0;

    await openBuiltPanel(connectionsUse, builtConnections, {
      read(request) {
        const slot = request.memberPath.at(-1)!.member;
        if ("operations" in request && request.operations) {
          if (slot === "connectionForm") {
            return Response.json({
              status: "ready",
              value: {
                save: {
                  kind: "form.save",
                  handlerRef: `${MODEL_CONNECTION}.save`,
                  label: "Save connection",
                  effect: "write",
                  target: { source: "input", input: "target" },
                  inputSchema: {},
                  resultSchema: {},
                  batch: false,
                },
              },
            });
          }
          return Response.json({ status: "ready", value: {} });
        }
        if (slot === "connections") {
          return Response.json({
            status: "ready",
            value: [{ primaryKey: "openai-main", label: "openai-main", subtitle: baseUrl, fields: {} }],
          });
        }
        if (slot === "connectionHeader") {
          headerReads += 1;
          return Response.json({
            status: "ready",
            value: {
              primaryKey: "openai-main",
              label: "openai-main",
              subtitle: `OpenAI · ${baseUrl}`,
              fields: {},
              outputs: { provider: "openai", supportsEmbeddings: true, modelCount: 1, existingModelIds: '["gpt-4o"]' },
            },
          });
        }
        if (slot === "connectionForm") {
          return Response.json({
            status: "ready",
            value: {
              values: { baseUrl },
              fields: [
                {
                  path: "/baseUrl",
                  label: "Base URL",
                  required: true,
                  readOnly: false,
                  valueSchema: { type: "string" },
                  control: { kind: "text" },
                },
              ],
              errors: [],
              save: { method: "POST", path: "/api/data-query/model-settings/save", bodySchema: {} },
            },
          });
        }
        if (slot === "modelsList") {
          modelsReads += 1;
          return Response.json({ status: "ready", value: [] });
        }
        return Response.json({ status: "empty" });
      },
      intents: humanIntents((operationId, call) => {
        if (operationId !== "connectionForm.save") throw new Error(`Unexpected operation ${operationId}`);
        const values = (call.input as { values?: { baseUrl?: string } }).values;
        baseUrl = values?.baseUrl ?? baseUrl;
        return {
          kind: "success",
          data: { id: "openai-main" },
          affected: {
            objects: [{ objectType: MODEL_CONNECTION, primaryKey: "openai-main" }],
            objectTypes: [MODEL_CONNECTION, MODEL_ENTRY, MODEL_USAGE],
          },
        };
      }),
    });

    const urlInput = await vi.waitFor(() => {
      expect(document.body.textContent).toContain("OpenAI · https://api.openai.com/v1");
      const input = document.querySelector<HTMLInputElement>('[data-field="/baseUrl"] input');
      if (!input) throw new Error("baseUrl input not mounted");
      return input;
    });
    const headerReadsBefore = headerReads;
    const modelsReadsBefore = modelsReads;

    urlInput.value = "https://proxy.example.com/v1";
    urlInput.dispatchEvent(new Event("input", { bubbles: true }));
    urlInput.dispatchEvent(new Event("change", { bubbles: true }));

    const saveBtn = await vi.waitFor(() => {
      const btn = [...document.querySelectorAll<HTMLButtonElement>("button")]
        .find((button) => button.textContent?.trim() === "Save" && !button.disabled);
      if (!btn) throw new Error("Save button not enabled");
      return btn;
    });
    saveBtn.click();

    await vi.waitFor(() => {
      expect(document.body.textContent).toContain("OpenAI · https://proxy.example.com/v1");
    });
    // Platform affected refreshed header and modelsList once each (no duplicate manual refreshObjects).
    expect(headerReads - headerReadsBefore).toBe(1);
    expect(modelsReads - modelsReadsBefore).toBe(1);
  });
});
