import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import * as panelCheck from "@ontomato/contracts/panel-check";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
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
} from "@ontomato/contracts/platform-object-types";
import type { ModelDescription, ModelSettingsData } from "@ontomato/contracts/model-settings";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import {
  modelSettingsDataReadRegistrations,
  PROVIDER_SPECS,
} from "../model-settings-panel";
import { platformTypeEntries } from "../../product-panels/type-table";
import { validateBuiltinProductReferences } from "../../product-panels/references";
import type { RegisteredDataReadContext } from "../../product-panels/registered-data-read";
import { validateProjectionComponent } from "../../product-panels/component-catalogue";
import { describeServerOperation, registeredPanelOperation } from "../../product-panels/server-operations";
import type { PanelOperationHost } from "../../product-panels/server-operations";

vi.mock("../../assistant/skills", () => ({}));
const directory: ModelDescription = {
  match: "exact",
  providerId: "deepseek",
  directoryCapabilities: ["reasoning", "toolUse"],
  capabilities: ["reasoning", "toolUse"],
  directoryReasoningLevels: ["none", "low"],
  directoryWire: { ref: "provider/deepseek/openai-chat-completions", fields: ["thinking.type"] },
  levels: ["none", "low"],
  endpoints: [],
  wireOptions: [],
};

const mockFetch = vi.fn();

const actor = {
  owner: { domainId: "domain-1", userId: "admin-1" },
  credentials: { type: "anonymous" as const, locale: "en" },
};

let storedSettings: ModelSettingsData;

function makeHost(): PanelOperationHost {
  return {
    initiator: actor,
    executor: actor,
    locale: "en",
    requestWorkbench: vi.fn(),
    request: (path, init) => mockFetch(path, init),
  };
}

beforeEach(() => {
  storedSettings = {
    providers: { openai: { requiresApiBase: false, supportsEmbeddings: true } },
    defaultContextWindow: 262144,
    connections: {
      "openai-main": {
        provider: "openai",
        apiBase: "https://api.openai.com/v1",
        apiKey: "******1234",
      },
      "claude-main": {
        provider: "anthropic",
        apiKey: "******9999",
      },
    },
    models: {
      "gpt-4o": {
        connection: "openai-main",
        model: "gpt-4o",
        type: "chat",
        contextWindow: 128000,
        overrides: { capabilities: ["vision"] },
        extraHeaders: { "X-Org": "demo" },
      },
      "embed-3": {
        connection: "openai-main",
        model: "text-embedding-3-small",
        type: "embedding",
        dimensions: 1536,
      },
      "qwen3-rerank": {
        connection: "openai-main",
        model: "qwen3-rerank",
        type: "rerank",
      },
      "claude-sonnet": {
        connection: "claude-main",
        model: "claude-3-7-sonnet",
        type: "chat",
        overrides: { capabilities: ["reasoning"] },
      },
    },
    defaultModel: "gpt-4o",
    embeddingModel: "embed-3",
  };
  mockFetch.mockReset();
});

describe("model settings form reads", () => {
  it("localizes required fields when refreshing a model form draft", async () => {
    // Create-model form draft refresh and refreshOnChange on /capabilities must not show /name required error.
    const createModelReg = modelSettingsDataReadRegistrations.find(
      item => item.typeId === MODEL_CONNECTION && item.method === "createModelForm",
    )!;
    const renderCreateModel = async (params: Record<string, unknown>) => {
      const ctx = {
        owner: { domainId: "d1", userId: "u1" },
        credentials: { locale: "zh-CN" },
        selection: { kind: "platform", typeId: MODEL_CONNECTION, method: "createModelForm", primaryKey: "openai-main" },
        params,
      } as never;
      const plan = await createModelReg.plan(ctx);
      return plan.present(
        plan.reads.map(() => ({ status: "ready", payload: storedSettings })),
        ctx,
      ) as z.infer<typeof panelFormDescriptionSchema>;
    };
    const vision = await renderCreateModel({ values: { name: "", model: "", type: "vision" }, changedField: "/type" });
    expect(vision.fields.find(field => field.path === "/type")?.control).toMatchObject({
      options: expect.arrayContaining([expect.objectContaining({ value: "vision" })]),
    });
    expect(vision.values.capabilities).toContain("vision");
    // Refreshing on /capabilities returns all current errors; ObjectForm alone decides which untouched required errors to display.
    expect((await renderCreateModel({ values: { name: "", model: "", type: "chat", capabilities: ["vision"] }, changedField: "/capabilities" })).errors).toEqual([
      { field: "/name", code: "required", message: "此项必填。" },
      { field: "/model", code: "required", message: "此项必填。" },
    ]);
    expect((await renderCreateModel({ values: { name: "", model: "", type: "chat" }, changedField: null })).errors).toContainEqual(
      { field: "/name", code: "required", message: "此项必填。" },
    );
  });

  it("displays directory values and lets a restored field follow the next directory match", async () => {
    const model = storedSettings.models["gpt-4o"]!;
    if (model.type !== "chat") throw new Error("Expected a chat fixture");
    delete model.overrides;
    const registration = modelSettingsDataReadRegistrations.find(read => read.typeId === MODEL_ENTRY && read.method === "form")!;
    const render = async (params: Record<string, unknown>, description = directory) => {
      const context = {
        ...actor, params, selection: { kind: "platform", typeId: MODEL_ENTRY, method: "form", primaryKey: "gpt-4o" },
        inputs: {},
        projection: {} as RegisteredDataReadContext["projection"],
        cache: {} as RegisteredDataReadContext["cache"],
      } satisfies RegisteredDataReadContext;
      const plan = await registration.plan(context);
      const result = await plan.present([
        { status: "ready" },
        { status: "ready", payload: storedSettings },
        { status: "ready", payload: { description, preview: [] } },
      ], context);
      return { form: panelFormDescriptionSchema.parse(result), reads: plan.reads };
    };
    const opened = (await render({})).form;
    expect(opened.values).toMatchObject({
      capabilities: ["reasoning", "toolUse"], reasoningLevels: ["none", "low"],
      reasoningWire: directory.directoryWire!.ref, directoryOverrides: [],
    });
    expect(opened.fields.find(field => field.path === "/reasoningWire")).toMatchObject({
      help: "Follow directory",
      control: { options: expect.arrayContaining([expect.objectContaining({
        value: directory.directoryWire!.ref, label: expect.stringContaining("thinking.type"),
      })]) },
    });
    const edited = (await render({
      changedField: "/capabilities",
      values: { ...opened.values, capabilities: ["reasoning"] },
    }, { ...directory, capabilities: ["reasoning"] })).form;
    expect(edited.values.directoryOverrides).toEqual(["capabilities"]);
    expect(edited.fields.find(field => field.path === "/capabilities")?.help).toContain("Directory values");

    const restored = await render({
      changedField: "/capabilities", values: { ...edited.values, capabilities: null },
    });
    expect(restored.form.values.capabilities).toEqual(directory.directoryCapabilities);
    expect(restored.form.values.directoryOverrides).toEqual([]);

    const changedModel = await render({ changedField: "/model", values: { ...restored.form.values, model: "another-model" } });
    expect(changedModel.reads.at(-1)?.call?.parameters.model).not.toHaveProperty("overrides");
  });

  it("shows sendDimensions only for embedding models and defaults it on", async () => {
    const registration = modelSettingsDataReadRegistrations.find(read => read.typeId === MODEL_ENTRY && read.method === "form")!;
    const render = async (primaryKey: string) => {
      const context = {
        ...actor, params: {}, selection: { kind: "platform", typeId: MODEL_ENTRY, method: "form", primaryKey },
        inputs: {},
        projection: {} as RegisteredDataReadContext["projection"],
        cache: {} as RegisteredDataReadContext["cache"],
      } satisfies RegisteredDataReadContext;
      const plan = await registration.plan(context);
      return panelFormDescriptionSchema.parse(await plan.present([
        { status: "ready" },
        { status: "ready", payload: storedSettings },
        { status: "ready", payload: { description: directory, preview: [] } },
      ], context));
    };

    const embedding = await render("embed-3");
    expect(embedding.values).toMatchObject({ dimensions: 1536, sendDimensions: true, responseMode: null });
    expect(embedding.fields.find(field => field.path === "/sendDimensions"))
      .toMatchObject({ section: "parameters", control: { kind: "switch" } });
    expect(embedding.fields.some(field => field.path === "/responseMode")).toBe(false);

    const chat = await render("gpt-4o");
    expect(chat.values).toMatchObject({ responseMode: "stream" });
    expect(chat.fields.find(field => field.path === "/responseMode"))
      .toMatchObject({ section: "parameters", control: { kind: "select" } });
    expect(chat.fields.some(field => field.path === "/sendDimensions")).toBe(false);

    const rerank = await render("qwen3-rerank");
    expect(rerank.values.type).toBe("rerank");
    expect(rerank.fields.find(field => field.path === "/type")?.control).toMatchObject({
      options: expect.arrayContaining([expect.objectContaining({ value: "rerank", label: "Rerank" })]),
    });
    expect(rerank.fields.some(field => ["/dimensions", "/responseMode", "/capabilities"].includes(field.path))).toBe(false);
  });

});

describe("registered Java model settings operations", () => {
  const forms = [`${MODEL_CONNECTION}.save`, ADD_MODEL_ENTRY, `${MODEL_ENTRY}.save`, `${MODEL_USAGE}.save`];
  const actionIds = [DELETE_MODEL_CONNECTION, DELETE_MODEL_ENTRY, TEST_MODEL_CONNECTION, DISCOVER_MODEL_CONNECTION];

  it.each([...forms, ...actionIds])("describes %s with the Java owner's eight locale labels", async id => {
    const { handler } = registeredPanelOperation(id)!;
    expect(handler.declared).toBeDefined();
    for (const locale of ["en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"]) {
      const descriptor = await describeServerOperation(handler, locale, "modelSettings");
      expect(descriptor.handlerRef).toBe(id);
      expect(descriptor.label).not.toBe(handler.labelKey);
      expect(descriptor.label.length).toBeGreaterThan(0);
      expect(descriptor.kind).toBe(forms.includes(id) ? "form.save" : "action");
    }
  });

  it.each([
    [DISCOVER_MODEL_CONNECTION, { draft: { name: "provider" } }, { models: [{ id: "model" }] }, "discover"],
    [TEST_MODEL_CONNECTION, { modelName: "model" }, { type: "embedding", dimensions: 1536 }, "test"],
  ] as const)("%s refuses supplied targets and forwards the complete declared read result", async (id, input, value, path) => {
    const { handler, targetType } = registeredPanelOperation(id)!;
    if (handler.effect !== "read") throw new Error("Expected a declared read");
    expect(targetType).toBeUndefined();
    const data = { kind: "json", value };
    const request = vi.fn(async () => Response.json({ kind: "success", data }));
    expect(handler.targetSchema.parse(undefined)).toBeUndefined();
    expect(handler.targetSchema.safeParse({ kind: "draft", id: "draft" }).success).toBe(false);
    expect(handler.targetSchema.safeParse({ kind: "object", objectType: MODEL_CONNECTION, primaryKey: "provider" }).success).toBe(false);
    expect(await handler.execute({ ...makeHost(), request }, { target: undefined, input })).toEqual(data);
    expect(request).toHaveBeenCalledWith(`/api/data-query/internal/panel/model-settings/${path}`, expect.objectContaining({
      body: JSON.stringify(input),
    }));
  });

  it.each([
    [401, "UNAUTHENTICATED", "A current user credential is required"],
    [403, "FORBIDDEN", "Model test permission is required"],
    [422, "MODEL_TEST_FAILED", "The provider rejected the test"],
  ])("preserves status and code %s from the Java read owner", async (status, code, message) => {
    const { handler } = registeredPanelOperation(TEST_MODEL_CONNECTION)!;
    if (handler.effect !== "read") throw new Error("Expected a declared read");
    const body = status === 401 || status === 403 ? { success: false, code, message } : { kind: "refusal", code, message };
    const request = vi.fn(async () => Response.json(body, { status }));
    await expect(handler.execute({ ...makeHost(), request }, { target: undefined, input: { modelName: "model" } }))
      .rejects.toMatchObject({ status, code, message });
  });

  it.each([401, 403])("preserves the structured Java write authentication error %s", async status => {
    const { handler } = registeredPanelOperation(`${MODEL_USAGE}.save`)!;
    if (handler.kind !== "form.save") throw new Error("Expected the model usage form");
    const target = { kind: "object", objectType: MODEL_USAGE, primaryKey: "domain" } as const;
    const code = status === 401 ? "UNAUTHENTICATED" : "FORBIDDEN";
    const message = "Current model management identity is required";
    const request = vi.fn(async () => Response.json({ success: false, code, message }, { status }));
    await expect(handler.execute({ ...makeHost(), request }, target, { values: {} }, "model-usage"))
      .rejects.toMatchObject({ status, code, message });
  });

  it("accepts an explicit null impact and rejects an omitted owner result", async () => {
    const { handler } = registeredPanelOperation(`${MODEL_ENTRY}.save`)!;
    if (handler.effect !== "write") throw new Error("Expected the model edit operation");
    const target = { kind: "object", objectType: MODEL_ENTRY, primaryKey: "embedding" } as const;
    const calls = [{ target, input: { values: { sendDimensions: false }, submittedFields: ["/sendDimensions"] } }];
    const request = vi.fn()
      .mockResolvedValueOnce(Response.json({ success: true, data: null }))
      .mockResolvedValueOnce(Response.json({ success: true }));
    await expect(handler.inspectImpact!.inspect({ ...makeHost(), request }, calls)).resolves.toBeNull();
    await expect(handler.inspectImpact!.inspect({ ...makeHost(), request }, calls)).rejects.toBeDefined();
  });

  it("reports the created entry and refreshes the selected provider", async () => {
    const { handler } = registeredPanelOperation(ADD_MODEL_ENTRY)!;
    if (handler.kind !== "form.save") throw new Error("Expected the add-model form");
    const target = { kind: "object", objectType: MODEL_CONNECTION, primaryKey: "provider" } as const;
    const input = { values: { name: "new-model", type: "chat" }, submittedFields: ["/name", "/type"] };
    const request = vi.fn(async () => Response.json({ kind: "success", data: { id: "new-model", connection: "provider" } }));
    expect(await handler.execute({ ...makeHost(), request }, target, input, "model-add")).toEqual({
      kind: "success",
      data: { id: "new-model" },
      created: { objectType: MODEL_ENTRY, primaryKey: "new-model" },
      affected: {
        objects: [{ objectType: MODEL_CONNECTION, primaryKey: "provider" }],
        objectTypes: [MODEL_CONNECTION, MODEL_ENTRY, MODEL_USAGE],
      },
    });
    expect(request).toHaveBeenCalledWith("/api/data-query/internal/panel/model-settings/add-model", expect.objectContaining({
      method: "POST",
      body: JSON.stringify({ target, input }),
    }));
  });

  it("passes the Java usage refusal through with confirmed fields and the actual refresh targets", async () => {
    const { handler } = registeredPanelOperation(`${MODEL_USAGE}.save`)!;
    if (handler.kind !== "form.save") throw new Error("Expected the model usage form");
    const target = { kind: "object", objectType: MODEL_USAGE, primaryKey: "domain" } as const;
    const receipt = {
      kind: "refusal",
      code: "OBJECT_FORBIDDEN",
      message: "Edit permission is required",
      errors: [{ field: "/taskSelections/retrieval", code: "invalid_option", message: "Edit permission is required" }],
      savedFields: { "/defaultSelection": { modelId: "new-model" } },
    };
    const request = vi.fn(async () => Response.json(receipt));
    expect(await handler.execute({ ...makeHost(), request }, target, { values: {} }, "model-usage")).toEqual({
      ...receipt,
      affected: {
        objects: [{ objectType: MODEL_USAGE, primaryKey: "domain" }],
        objectTypes: [MODEL_USAGE, MODEL_CONNECTION, MODEL_ENTRY],
      },
    });
  });
});

describe("built-in model panels validation", () => {
  it("passes checkBuiltinPanelSource, projection expansion, reference checks, settings.json uses, and avoids usePanelData", async () => {
    const repoRoot = resolve(__dirname, "../../../../../..");
    const { checkBuiltinPanelSource } = await import(resolve(repoRoot, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs"));
    const { components } = await import(resolve(repoRoot, "packages/apps-sdk/src/catalogue.ts"));

    const typeMap = platformTypeEntries();
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations.filter((operation) => operation.effect === "read" && operation.target.source === "draft").map((operation) => operation.id),
    );
    const connOps = typeMap.get(MODEL_CONNECTION)?.operations?.map((operation) => operation.id) ?? [];
    expect(connOps).toContain(DISCOVER_MODEL_CONNECTION);
    expect(connOps).toContain(TEST_MODEL_CONNECTION);
    expect(typeMap.get(MODEL_CONNECTION)?.reads).toHaveProperty("usages");

    const typeTable = {
      objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(typeMap)),
    };
    const catalogueMap = new Map(components.map((component: { module: string; componentId: string }) => {
      const pkg = component.module.split("/", component.module.startsWith("@") ? 2 : 1).join("/");
      return [`${pkg}:${component.componentId}`, component];
    }));
    const readCatalogue = async () => ({ version: "1.1.2", digest: "test", components: catalogueMap });

    const panels = new Map();
    const projections = new Map();
    for (const dirName of ["model-connections", "model-usage"]) {
      const dir = builtinPanelDir(dirName);
      await checkBuiltinPanelSource(dir, { ...panelCheck, draftReadOperationIds });
      const mod = readFileSync(resolve(dir, "panel.mjs"), "utf8");
      expect(mod).not.toContain("usePanelData");

      const reg = JSON.parse(readFileSync(resolve(dir, "registration.json"), "utf8"));
      const desc = JSON.parse(readFileSync(resolve(dir, "panel.json"), "utf8"));
      const html = readFileSync(resolve(dir, "panel.html"), "utf8");
      if (dirName === "model-connections") {
        expect(desc.manifest.members).toHaveProperty("usagesList");
        expect(desc.manifest.members.connections.config).toMatchObject({
          searchable: true,
          statusStyle: "dot",
          statusField: "statusLabel",
          subtitleField: "summary",
        });
        expect(desc.manifest.members.connectionForm.config).toMatchObject({ columns: 2 });
        expect(desc.manifest.members.deleteConnection.config).toMatchObject({ type: "danger", icon: "trash-2" });
        expect(desc.manifest.members.deleteConnection.config.plain).toBeUndefined();
        expect(desc.manifest.members.modelsList.config).toMatchObject({ groupBy: "typeLabel" });
        expect(desc.manifest.members.modelsList.config.rowActions.items[0]).toMatchObject({
          kind: "operation",
          operation: "testModel",
        });
        expect(desc.manifest.members.createModelForm.config).toMatchObject({ columns: 2 });
        expect(desc.manifest.members.editModelForm.config).toMatchObject({ columns: 2 });
        expect(html).toContain("usagesList");
        expect(html).not.toContain("openUsage");
      }
      if (dirName === "model-usage") {
        expect(desc.manifest.members.usageForm.config).toMatchObject({ showToc: false });
        expect(html).not.toContain("openConnections");
        expect(mod).toContain("setInterval");
      }
      const { state, members, ...decl } = desc.manifest;
      const placements = Object.fromEntries(Object.entries(members).map(([member, def]) => {
        if (!("component" in (def as Record<string, unknown>))) return [member, def];
        const typed = def as { id: string; name?: string; description?: string };
        const { projection, placement } = panelCheck.expandPanelAuthoringMember(member, def as never, {
          state,
          components: [...catalogueMap.values()] as never,
          typeTable,
        });
        projections.set(typed.id, panelCheck.builtinProductProjectionInputSchema.parse({
          ...projection,
          visibility: "platform",
          name: typed.name ?? member,
          description: typed.description ?? member,
        }));
        return [member, { ...placement, target: { projectionId: typed.id } }];
      }));
      const { id, input } = reg.panels[0];
      panels.set(id, panelCheck.builtinProductPanelInputSchema.parse({
        ...input,
        visibility: "platform",
        manifest: { ...decl, state, members: placements },
        content: { ...desc.content, html, module: mod },
      }));
    }

    for (const [id, proj] of projections) {
      await validateProjectionComponent(id, proj, readCatalogue as never);
    }
    await validateBuiltinProductReferences(panels, projections, readCatalogue as never);

    const settings = JSON.parse(readFileSync(resolve(repoRoot, "packages/data-engine-core/src/main/resources/applications/settings.json"), "utf8"));
    const uses = settings.declaration.panelUses as Array<{ id: string; panelId?: string; kind?: string }>;
    for (const use of uses) {
      if (use.kind === "native") {
        panelCheck.builtinNativeEntrySchema.parse(use);
      } else {
        panelCheck.builtinApplicationPanelUseSchema.parse(use);
      }
    }
    const modelUses = uses.filter((use) => use.id === "model-usage" || use.id === "model-connections");
    expect(modelUses).toHaveLength(2);
    for (const use of modelUses) {
      expect(panels.has(use.panelId!)).toBe(true);
    }
  });

  it("displays each default provider's single-source API base URL and keeps optional providers non-required", async () => {
    const { defaultApiBase, modelProviderSchema, requiresApiBase } = await import("@ontomato/contracts/model-settings");
    for (const provider of modelProviderSchema.options) {
      const defaultUrl = defaultApiBase(provider);
      if (defaultUrl) {
        expect(PROVIDER_SPECS[provider].apiBasePlaceholder).toBe(defaultUrl);
        expect(requiresApiBase(provider)).toBe(false);
      } else {
        expect(requiresApiBase(provider)).toBe(true);
        expect(PROVIDER_SPECS[provider].apiBasePlaceholder.length).toBeGreaterThan(0);
      }
    }
    expect(PROVIDER_SPECS.moonshot.apiBasePlaceholder).toBe("https://api.moonshot.cn/v1");
  });
});

describe("registered vector operation errors", () => {
  const target = { kind: "object" as const, objectType: MODEL_USAGE, primaryKey: "domain" };
  const ownerMessage = "Owner refused this request";

  it.each([
    [REBUILD_VECTORS, "en", "VECTOR_REBUILD_FAILED", "Unable to start vector rebuild"],
    [REBUILD_VECTORS, "zh-CN", "VECTOR_REBUILD_FAILED", "无法启动向量重建"],
    [PAUSE_VECTOR_REBUILD, "en", "VECTOR_REBUILD_PAUSE_FAILED", "Unable to pause vector rebuild"],
    [PAUSE_VECTOR_REBUILD, "zh-CN", "VECTOR_REBUILD_PAUSE_FAILED", "无法暂停向量重建"],
  ])("preserves the owner's %s failure receipt in %s", async (id, locale, code, fallback) => {
    const handler = registeredPanelOperation(id)!.handler;
    if (handler.kind !== "action" || handler.effect !== "write" || handler.batch || handler.targetInput === undefined)
      throw new Error(id);
    const host = { ...makeHost(), locale };

    mockFetch.mockResolvedValueOnce(Response.json({ kind: "failure", code, message: fallback }));
    expect(await handler.execute(host, target, {}, "intent")).toEqual({ kind: "failure", code, message: fallback });
    mockFetch.mockResolvedValueOnce(Response.json({ kind: "failure", code, message: ownerMessage }));
    expect(await handler.execute(host, target, {}, "intent")).toEqual({ kind: "failure", code, message: ownerMessage });
  });

  it.each([
    ["en", "Owner request failed: /businessConfig/vectorRebuildStatus"],
    ["zh-CN", "属主请求失败：/businessConfig/vectorRebuildStatus"],
  ])("localizes a missing impact read message in %s and preserves the path and status", async (locale, fallback) => {
    const handler = registeredPanelOperation(REBUILD_VECTORS)!.handler;
    if (handler.effect !== "write") throw new Error("Expected a vector write");
    const inspect = () => handler.inspectImpact!.inspect({ ...makeHost(), locale }, [{ target, input: {} }]);

    mockFetch.mockResolvedValueOnce(Response.json({ success: false }));
    await expect(inspect()).rejects.toMatchObject({ status: 422, code: "MODEL_SETTINGS_UNAVAILABLE", message: fallback });
    mockFetch.mockResolvedValueOnce(Response.json({ success: false, message: ownerMessage }));
    await expect(inspect()).rejects.toMatchObject({ status: 422, code: "MODEL_SETTINGS_UNAVAILABLE", message: ownerMessage });
  });
});
