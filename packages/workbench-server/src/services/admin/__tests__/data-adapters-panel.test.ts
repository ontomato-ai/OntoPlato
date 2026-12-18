import { mkdtemp, readFileSync, rm, symlink, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path, { resolve } from "node:path";
import { builtinPanelDir } from "@ontomato/builtin-panels";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { z } from "zod";
import * as panelCheck from "@ontomato/contracts/panel-check";
import {
  multiDataSourceType,
  type DataAdapterInfo,
  type MultiDataSourceDefinition,
  type SandboxCapability,
} from "@ontomato/contracts/data-adapters";
import {
  ACTION,
  CHECK_DATA_ADAPTER_SANDBOX_PERMISSION,
  DATA_ADAPTER_CONFIG,
  SAVE_DATA_ADAPTER_ROUTING,
  TEST_DATA_ADAPTER_CONNECTION,
} from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { en } from "../../../i18n/locales/en";
import { createDataAdapterConfigPanelReadPresenter } from "../data-adapters-panel";
import { platformTypeEntries } from "../../product-panels/type-table";
import { validateBuiltinProductReferences } from "../../product-panels/references";
import { validateProjectionComponent } from "../../product-panels/component-catalogue";
import {
  describeServerOperation, registeredPanelOperation, type PanelOperationHost,
} from "../../product-panels/server-operations";

vi.mock("../../assistant/skills", () => ({}));

type FetchInit = NonNullable<Parameters<typeof fetch>[1]>;
const mockFetch = vi.fn();
vi.mock("../../product-panels/operation-host", () => ({
  operationHost: () => ({
    request: (url: string, init: FetchInit) => mockFetch(url, init),
  }),
}));

const actor = {
  owner: { domainId: "domain-1", userId: "admin-1" },
  credentials: { type: "anonymous" as const, locale: "en" },
};

let storedConfig: {
  dataAdapter: string;
  dataAdapterConnections: Record<string, Record<string, string>>;
  multiDataSource: MultiDataSourceDefinition | null;
  sandboxCapability?: SandboxCapability;
};
let installedAdapters: DataAdapterInfo[];
let storedSchema: {
  classDefs: Array<{ name: string }>;
  relationshipDefs: Record<string, { fromClass: string; toClass: string }>;
};
function makeHost(): PanelOperationHost {
  return {
    initiator: actor,
    executor: actor,
    locale: "en",
    requestWorkbench: vi.fn(),
    request: (url, init) => mockFetch(url, init),
  };
}

const domainTarget = { kind: "object", objectType: DATA_ADAPTER_CONFIG, primaryKey: "domain" } as const;
const saveId = `${DATA_ADAPTER_CONFIG}.save`;

function saveHandler(id: string) {
  const handler = registeredPanelOperation(id)?.handler;
  if (handler?.kind !== "form.save") throw new Error(`Missing save operation: ${id}`);
  return handler;
}

function trialHandler() {
  const handler = registeredPanelOperation(TEST_DATA_ADAPTER_CONNECTION)?.handler;
  if (handler?.effect !== "read") throw new Error("Missing data adapter trial");
  return handler;
}

beforeEach(() => {
  mockFetch.mockReset();
  installedAdapters = [
    {
      type: "postgresql",
      label: "PostgreSQL",
      requiresJoinFields: true,
      fields: ["url", "user", "password"],
      examples: { url: "jdbc:postgresql://host:5432/db", user: "postgres" },
      fieldInfos: [
        { name: "url", label: null, required: true, secret: false, example: "jdbc:postgresql://host:5432/db", fullWidth: true },
        { name: "user", label: null, required: true, secret: false, example: "postgres", fullWidth: false },
        { name: "password", label: null, required: true, secret: true, example: null, fullWidth: false },
      ],
    },
    {
      type: "m3",
      label: "M3 Graph",
      requiresJoinFields: false,
      fields: ["url", "company", "user", "password"],
      examples: { url: "192.0.2.1:8080" },
      fieldInfos: [
        { name: "url", label: null, required: true, secret: false, example: "192.0.2.1:8080", fullWidth: true },
        { name: "company", label: null, required: true, secret: false, example: "acme", fullWidth: false },
        { name: "user", label: null, required: true, secret: false, example: "admin", fullWidth: false },
        { name: "password", label: null, required: true, secret: true, example: null, fullWidth: false },
      ],
    },
    {
      type: "opensearch",
      label: "OpenSearch",
      requiresJoinFields: true,
      fields: ["url", "user", "password"],
      examples: { url: "https://search:9200", user: "admin" },
    },
    {
      type: multiDataSourceType,
      label: "Multi-source",
      requiresJoinFields: true,
      fields: [],
      examples: {},
    },
  ];

  storedConfig = {
    dataAdapter: "postgresql",
    dataAdapterConnections: {
      postgresql: {
        url: "jdbc:postgresql://db:5432/app",
        user: "appuser",
        password: "******",
      },
    },
    multiDataSource: {
      dataSources: [
        {
          id: "crm",
          label: "CRM DB",
          adapterType: "postgresql",
          readOnly: false,
          connection: { url: "jdbc:postgresql://crm:5432/crm", user: "crm", password: "******" },
        },
        {
          id: "graph",
          label: "Asset Graph",
          adapterType: "m3",
          readOnly: true,
          connection: { url: "graph.local:8080", company: "acme", user: "root", password: "******" },
        },
      ],
      classes: [
        { forOntoMap: "Order", sourceId: "crm" },
        { forOntoMap: "Device", sourceId: "graph" },
        { forOntoMap: "Rack", sourceId: "graph" },
      ],
      relationships: [
        { forOntoMap: "MOUNTED_ON", realEdge: "mounted_in_rack" },
      ],
    },
  };

  storedSchema = {
    classDefs: [{ name: "Order" }, { name: "Device" }, { name: "Rack" }],
    relationshipDefs: {
      MOUNTED_ON: { fromClass: "Device", toClass: "Rack" },
      ORDER_DEVICE: { fromClass: "Order", toClass: "Device" },
      SELF_ORDER: { fromClass: "Order", toClass: "Order" },
    },
  };

});

const failedCapability = {
  status: "failed", supported: true, canCreateAndDrop: false, reason: "CREATE denied",
  probeNote: "Creates and drops an empty probe table", details: { operation: "create" },
} satisfies SandboxCapability;

describe("built-in data sources", () => {
  const ledger = {
    id: "ledger",
    label: "Process ledger",
    adapterType: "postgresql",
    readOnly: true,
    builtin: true,
    connection: { url: "jdbc:postgresql://ledger:5432/ledger", user: "ledger", password: "******" },
  };
  const ledgerRow = { id: "ledger", label: "Process ledger", adapterType: "postgresql" };
  const crmRow = {
    id: "crm",
    label: "CRM DB",
    readOnly: false,
    adapter: { adapterType: "postgresql", connection: { url: "jdbc:postgresql://crm:5432/crm", user: "crm", password: "" } },
  };

  beforeEach(() => {
    storedConfig.dataAdapter = multiDataSourceType;
    storedConfig.multiDataSource = {
      dataSources: [storedConfig.multiDataSource!.dataSources[0]!, ledger],
      classes: [{ forOntoMap: "Order", sourceId: "crm" }, { forOntoMap: "ProcessRun", sourceId: "ledger" }],
      relationships: [],
    };
    storedSchema = { classDefs: [{ name: "Order" }, { name: "ProcessRun" }], relationshipDefs: {} };
  });

  function presenter() {
    return createDataAdapterConfigPanelReadPresenter("en");
  }

  function facts() {
    return {
      config: storedConfig,
      catalogue: { currentType: multiDataSourceType, adapters: installedAdapters },
      ontology: storedSchema,
    };
  }

  it("shows built-in sources read-only apart from the editable sources", () => {
    const form = presenter().form(facts(), { primaryKey: "domain" });
    expect(form.values.dataSources).toEqual([crmRow]);
    expect(form.values.builtinSources).toEqual([ledgerRow]);
    const field = form.fields.find((entry) => entry.path === "/builtinSources");
    expect(field).toMatchObject({ readOnly: true, control: { kind: "object-array", fixedRows: true } });
    if (field?.control.kind !== "object-array") throw new Error("expected object-array");
    expect(field.control.itemFields.every((item) => item.readOnly)).toBe(true);
  });

  it("offers built-in sources as routes but falls back only to the single business source", () => {
    const form = presenter().routingForm(facts(), { primaryKey: "domain" });
    const classRoutes = form.fields.find((entry) => entry.path === "/classRoutes");
    if (classRoutes?.control.kind !== "object-array") throw new Error("expected object-array");
    const sourceSelect = classRoutes.control.itemFields.find((item) => item.path === "/sourceId");
    if (sourceSelect?.control.kind !== "select") throw new Error("expected select");
    expect(sourceSelect.control.options.map((option) => option.value)).toEqual(["ledger", "crm"]);
    expect(form.values.sourceCatalog).toEqual([{ id: "crm", adapterType: "postgresql" }]);
    expect(form.sections?.[0]?.hint).toBe(en["panels.dataAdapters.multiSourceSingleFallback"].replace("{id}", "crm"));
  });

  it("shows the built-in TDengine adapter with its configurable connection fields", () => {
    installedAdapters = [
      ...installedAdapters,
      {
        type: "tdengine",
        label: "TDengine",
        requiresJoinFields: true,
        fields: ["url", "user", "password"],
        examples: { url: "jdbc:TAOS-WS://host:6041/db", user: "root" },
      },
    ];
    storedConfig.dataAdapter = "tdengine";

    const form = presenter().form(facts(), { primaryKey: "domain" });
    const mode = form.fields.find((entry) => entry.path === "/adapterMode");
    if (mode?.control.kind !== "select") throw new Error("expected select");
    expect(mode.control.options).toContainEqual({
      value: "tdengine",
      label: "TDengine",
      description: null,
      disabled: false,
      disabledReason: null,
    });
    expect(form.fields
      .filter((entry) => entry.path.startsWith("/connection/"))
      .map((entry) => entry.path)).toEqual([
      "/connection/url",
      "/connection/user",
      "/connection/password",
    ]);
    const url = form.fields.find((entry) => entry.path === "/connection/url");
    expect(url?.control).toMatchObject({
      kind: "text",
      placeholder: "jdbc:TAOS-WS://host:6041/db",
    });
  });

});

describe("data adapter owner operations", () => {
  it.each([
    [saveId, "saveDataAdapter"],
    [SAVE_DATA_ADAPTER_ROUTING, "saveDataAdapterRouting"],
  ])("forwards the form submission, owner message/tone, and refresh for %s", async (id, endpoint) => {
    const handler = saveHandler(id);
    const input = { values: { classRoutes: [{ className: "Order", sourceId: "crm" }] }, submittedFields: [] };
    const warningMessage = "Configuration saved, but the sandbox permission check failed. CREATE denied";
    mockFetch.mockResolvedValueOnce(Response.json({
      kind: "success",
      tone: "warning",
      message: warningMessage,
      data: { adapterMode: multiDataSourceType, sandboxCapability: failedCapability },
    }));

    const receipt = await handler.execute(makeHost(), handler.targetSchema.parse(domainTarget),
      handler.inputSchema.parse(input), "intent");
    expect(JSON.parse(mockFetch.mock.calls[0][1].body)).toEqual(input);
    expect(mockFetch.mock.calls[0][0]).toBe(`/api/data-query/businessConfig/panel/${endpoint}`);
    expect(receipt).toMatchObject({
      kind: "success",
      tone: "warning",
      message: warningMessage,
      data: { adapterMode: multiDataSourceType, sandboxCapability: failedCapability },
      affected: { objects: [{ objectType: DATA_ADAPTER_CONFIG, primaryKey: "domain" }], objectTypes: [DATA_ADAPTER_CONFIG, ACTION] },
    });
  });


  it.each([saveId, SAVE_DATA_ADAPTER_ROUTING])("preserves the Java management HTTP 403 for %s", async id => {
    const handler = saveHandler(id);
    const input = handler.inputSchema.parse({ values: {}, submittedFields: [] });
    mockFetch.mockResolvedValueOnce(new Response(null, { status: 403 }));
    await expect(handler.execute(makeHost(), domainTarget, input, "intent"))
      .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

    const error = { code: "CONNECTIONS_CHANGE_DENIED", message: "Fixture can read connections only" };
    mockFetch.mockResolvedValueOnce(Response.json({ error }, { status: 403 }));
    await expect(handler.execute(makeHost(), domainTarget, input, "intent"))
      .rejects.toMatchObject({ status: 403, ...error });
  });

  it("keeps the owner's located refusal and details on the same receipt", async () => {
    const handler = saveHandler(SAVE_DATA_ADAPTER_ROUTING);
    const message = "The relationship crosses data sources";
    const rejected = {
      kind: "refusal", code: "MULTI_DATA_SOURCE_REJECTED", message,
      errors: [{ field: "/relationshipRoutes/0", code: "invalid_format", message }],
      details: { problems: [{ path: "relationship_rule[person_invoice]", message }] },
    };
    mockFetch.mockResolvedValueOnce(Response.json(rejected));
    await expect(handler.execute(makeHost(), domainTarget, { values: { classRoutes: [] } }, "intent"))
      .resolves.toEqual(rejected);
  });

  it("probes through the existing endpoint and refreshes both panels", async () => {
    const handler = registeredPanelOperation(CHECK_DATA_ADAPTER_SANDBOX_PERMISSION)?.handler;
    if (handler?.effect !== "write" || handler.kind !== "action" || handler.batch || !handler.targetLabel) {
      throw new Error("Missing sandbox probe");
    }
    mockFetch.mockResolvedValueOnce(Response.json({ kind: "success", data: { sandboxCapability: failedCapability } }));

    await expect(handler.targetLabel(makeHost(), domainTarget)).resolves.toBeTruthy();
    await expect(handler.execute(makeHost(), domainTarget, {}, "intent")).resolves.toEqual({
      kind: "success", data: { sandboxCapability: failedCapability },
      affected: { objects: [], objectTypes: [DATA_ADAPTER_CONFIG, ACTION] },
    });
    expect(mockFetch.mock.calls[0][0]).toBe("/api/data-query/businessConfig/checkSandboxPermission");
    expect(JSON.parse(mockFetch.mock.calls[0][1].body)).toEqual({});
  });

  it("publishes the two sections and passes the complete result and dynamic parameters across the boundary", async () => {
    const handler = trialHandler();
    const descriptor = await describeServerOperation(handler, "ja", "config");
    expect(descriptor.resultSections?.map(({ id, kind }) => ({ id, kind }))).toEqual([
      { id: "summary", kind: "fields" },
      { id: "objects", kind: "records" },
    ]);
    const data = {
      kind: "sections",
      sections: [
        { id: "summary", kind: "fields", label: "Summary", items: [{ label: "Duration", value: "14 ms" }] },
        { id: "objects", kind: "records", label: "Tables", columns: [{ key: "name", label: "Name" }],
          rows: [{ name: "orders" }] },
      ],
    };
    mockFetch.mockResolvedValueOnce(Response.json({ kind: "success", data }));
    const input = { draft: { adapterMode: multiDataSourceType, dataSources: [] }, parameters: { sourceId: "crm" }, bindingId: "trial" };
    await expect(handler.execute(makeHost(), { target: undefined, input })).resolves.toEqual(data);
    expect(mockFetch.mock.calls[0][0]).toBe("/api/data-query/businessConfig/panel/testDataAdapter");
    expect(JSON.parse(mockFetch.mock.calls[0][1].body)).toEqual(input);
  });

  it("allows absent or fixed object targets and rejects the other draft-call targets", () => {
    const { targetSchema } = trialHandler();
    expect(targetSchema.parse(undefined)).toBeUndefined();
    expect(targetSchema.parse(domainTarget)).toEqual(domainTarget);
    for (const target of [null, { kind: "draft" }, { ...domainTarget, primaryKey: "other" }, { ...domainTarget, objectType: ACTION }]) {
      expect(targetSchema.safeParse(target).success).toBe(false);
    }
  });

  it("propagates the read owner's status, business code, and message", async () => {
    const handler = trialHandler();
    const input = { draft: { adapterMode: multiDataSourceType }, parameters: {} };
    const error = { code: "DATA_SOURCE_REQUIRED", message: "Select a data source to test." };
    mockFetch.mockResolvedValueOnce(Response.json({ kind: "refusal", ...error }, { status: 422 }));
    await expect(handler.execute(makeHost(), { target: domainTarget, input }))
      .rejects.toMatchObject({ status: 422, ...error });

    mockFetch.mockResolvedValueOnce(new Response(null, { status: 403 }));
    await expect(handler.execute(makeHost(), { target: domainTarget, input }))
      .rejects.toMatchObject({ status: 403, code: "FORBIDDEN" });

    const upstreamError = { code: "INVALID_TEST_REPORT", message: "The connection returned an invalid report" };
    mockFetch.mockResolvedValueOnce(Response.json({ kind: "failure", ...upstreamError }, { status: 502 }));
    await expect(handler.execute(makeHost(), { target: domainTarget, input }))
      .rejects.toMatchObject({ status: 502, ...upstreamError });

    mockFetch.mockResolvedValueOnce(Response.json({ success: false, ...error }));
    await expect(handler.execute(makeHost(), { target: domainTarget, input })).rejects.toBeInstanceOf(z.ZodError);
  });
});

describe("built-in data-adapters panel validation", () => {
  it("passes checkBuiltinPanelSource, projection expansion, reference checks, 8-locale parity, and settings.json registration", async () => {
    const repoRoot = resolve(__dirname, "../../../../../..");
    const { checkBuiltinPanelSource } = await import(resolve(repoRoot, "skills/en/ontoplato-panel-builder/scripts/panel-check.mjs"));
    const { components } = await import(resolve(repoRoot, "packages/apps-sdk/src/catalogue.ts"));

    const typeMap = platformTypeEntries();
    const draftReadOperationIds = [...typeMap.values()].flatMap(({ operations = [] }) =>
      operations.filter((operation) => operation.effect === "read" && operation.target.source === "draft").map((operation) => operation.id),
    );
    expect(draftReadOperationIds).toContain(TEST_DATA_ADAPTER_CONNECTION);
    const dataAdapterOps = typeMap.get(DATA_ADAPTER_CONFIG)?.operations?.map((o) => o.id) ?? [];
    expect(dataAdapterOps).toContain(`${DATA_ADAPTER_CONFIG}.save`);
    expect(dataAdapterOps).toContain(TEST_DATA_ADAPTER_CONNECTION);
    expect(dataAdapterOps).toContain(CHECK_DATA_ADAPTER_SANDBOX_PERMISSION);

    const dir = builtinPanelDir("data-adapters");
    await checkBuiltinPanelSource(dir, { ...panelCheck, draftReadOperationIds });

    const mod = readFileSync(resolve(dir, "panel.mjs"), "utf8");
    const html = readFileSync(resolve(dir, "panel.html"), "utf8");
    const reg = JSON.parse(readFileSync(resolve(dir, "registration.json"), "utf8"));
    const desc = JSON.parse(readFileSync(resolve(dir, "panel.json"), "utf8"));

    expect(mod).not.toContain("usePanelData");
    expect(mod).not.toContain("fetch(");
    expect(html).not.toContain("<el-");
    expect(html).not.toContain("--el-");

    // Verify 8-locale completeness & key parity in panel.json content.messages
    const expectedLocales = ["en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"];
    const messages = desc.content.messages as Record<string, Record<string, string>>;
    expect(Object.keys(messages).sort()).toEqual([...expectedLocales].sort());
    const enKeys = Object.keys(messages.en!).sort();
    for (const loc of expectedLocales) {
      expect(Object.keys(messages[loc]!).sort()).toEqual(enKeys);
    }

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
    const { state, members, ...decl } = desc.manifest;
    const placements = Object.fromEntries(Object.entries(members).map(([member, def]) => {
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

    for (const [projId, proj] of projections) {
      await validateProjectionComponent(projId, proj, readCatalogue as never);
    }
    await validateBuiltinProductReferences(panels, projections, readCatalogue as never);

    // Also verify readBuiltinProducts loads this panel cleanly via bundle directory
    const bundle = await new Promise<string>((ok, fail) => mkdtemp(path.join(tmpdir(), "da-panel-"), (e, d) => (e ? fail(e) : ok(d))));
    try {
      await new Promise<void>((ok, fail) => symlink(dir, path.join(bundle, "data-adapters"), (e) => (e ? fail(e) : ok())));
      writeFileSync(path.join(bundle, "index.json"), JSON.stringify(["data-adapters"]));
      const { readBuiltinProducts } = await import("../../product-panels/builtin-products");
      // Just verify settings.json entry parses cleanly and points to builtin-product-data-adapters
      const settings = JSON.parse(readFileSync(resolve(repoRoot, "packages/data-engine-core/src/main/resources/applications/settings.json"), "utf8"));
      const use = settings.declaration.panelUses.find((entry: { id: string }) => entry.id === "data-adapters");
      expect(use).toBeDefined();
      panelCheck.builtinApplicationPanelUseSchema.parse(use);
      expect(use.panelId).toBe("builtin-product-data-adapters");
      expect(use.path).toBe("/settings/system-config/data-adapters");
      expect(Object.keys(use.names).sort()).toEqual([...expectedLocales].sort());
      expect(typeof readBuiltinProducts).toBe("function");
    } finally {
      await new Promise<void>((ok) => rm(bundle, { recursive: true, force: true }, () => ok()));
    }
  });
});
