import { APPLICATION, APPLICATION_PANEL_USE, OBJECT_TYPE, PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { panelOperationImpactSchema } from "@ontomato/contracts/panel-operations";
import type { PanelFormField } from "@ontomato/contracts/panel-projection";
import { productProjectionSchema } from "@ontomato/contracts/product-panels";
import { beforeEach, expect, it, vi } from "vitest";
import type { applicationCatalogueClient } from "../application-catalogue";

type CreateApplication = ReturnType<typeof applicationCatalogueClient>["create"];

const applicationRecord = vi.hoisted(() => vi.fn());
const applicationCreate = vi.hoisted(() => vi.fn<Parameters<CreateApplication>, ReturnType<CreateApplication>>(
  async () => ({ granted: ["Orders panel"], pending: ["Borrowed metric"] }),
));
const applicationForm = vi.hoisted(() => vi.fn());
const applicationSaveEntries = vi.hoisted(() => vi.fn());
const javaReads = vi.hoisted(() => ({ answer: (() => ({})) as () => object, items: [] as unknown[] }));
vi.mock("../java-panel-reads", async importOriginal => ({
  ...await importOriginal<typeof import("../java-panel-reads")>(),
  readViaJava: async (viewer: unknown, reads: unknown[]) => {
    javaReads.items.push(reads);
    return { viewer, results: reads.map(() => javaReads.answer()) };
  },
}));
vi.mock("../application-catalogue", async importOriginal => {
  const actual = await importOriginal<typeof import("../application-catalogue")>();
  return {
    ...actual,
    applicationCatalogueClient: (viewer: never) => ({
      ...actual.applicationCatalogueClient(viewer),
      record: applicationRecord,
      create: applicationCreate,
      form: applicationForm,
      saveEntries: applicationSaveEntries,
    }),
  };
});

const applicationProducts = vi.hoisted(() => ({ only: vi.fn(), delete: vi.fn() }));
vi.mock("../application-products", async importOriginal => ({
  ...await importOriginal<typeof import("../application-products")>(),
  applicationOnlyProducts: applicationProducts.only,
  deleteApplicationProducts: applicationProducts.delete,
}));
const deletePublishedApplication = vi.hoisted(() => vi.fn());
vi.mock("../../app-builder/project-service", () => ({ deletePublishedApplication }));
vi.mock("../../app-builder/project-store", () => ({ appBuilderProjectStore: { findByAppId: async () => undefined } }));

vi.mock("../component-catalogue", async importOriginal => ({
  ...await importOriginal<typeof import("../component-catalogue")>(),
  readAuthorComponentCatalogue: async () => new Map(),
}));
vi.mock("../catalog", async importOriginal => ({
  ...await importOriginal<typeof import("../catalog")>(),
  currentProductUsedBy: vi.fn(),
}));
vi.mock("../current", async importOriginal => ({
  ...await importOriginal<typeof import("../current")>(),
  readCurrentPanel: vi.fn(),
  readCurrentPanelLabel: vi.fn(),
  readCurrentProjection: vi.fn(),
  saveCurrentPanel: vi.fn(),
  saveCurrentProjection: vi.fn(),
}));

import { productCatalogServerOperations } from "../catalog-operations";
import { fieldPatterns } from "../catalog-form-input";
import { currentProductUsedBy } from "../catalog";
import { readCurrentPanel, readCurrentPanelLabel, readCurrentProjection, saveCurrentPanel } from "../current";
import type { PanelOperationHost } from "../server-operations";
import { en } from "../../../i18n/locales/en";
import { HttpError } from "../../../utils/errors";


const { readRegisteredProjectionOperations } = await import("./registered-operations-fixture");

beforeEach(() => {
  applicationRecord.mockReset();
  applicationCreate.mockClear();
  applicationForm.mockReset();
  applicationSaveEntries.mockReset();
});

const impactReader = { owner: { domainId: "domain", userId: "reader" }, credentials: { locale: "en" } };
const unusedRequest = async () => { throw new Error("Unexpected operation request"); };
const impactHost: PanelOperationHost = {
  initiator: impactReader, executor: impactReader, request: unusedRequest, requestWorkbench: unusedRequest,
};
const targetInfo = (objectType: string, primaryKey: string, label: string) => ({ target: { objectType, primaryKey }, label });

async function inspectDelete(collection: string, objectType: string, primaryKey: string) {
  const handler = productCatalogServerOperations.find(op => op.handlerRef === `${collection}.delete`)!;
  const result = await handler.inspectImpact!.inspect(impactHost, [{
    target: { kind: "object", objectType, primaryKey }, input: { revision: 2 },
  }]);
  return panelOperationImpactSchema.parse(result);
}

it("names all visible panel users and counts hidden references in the delete impact", async () => {
  vi.mocked(readCurrentPanelLabel).mockResolvedValue("Orders dashboard");
  vi.mocked(currentProductUsedBy).mockResolvedValueOnce({
    panels: [{ id: "home", name: "Operations Home" }],
    applicationEntries: [{ entryId: "orders-entry", applicationId: "app-orders", applicationName: "Orders", path: "/applications/app-orders/list" }],
    applicationFrames: [{ applicationId: "app-framed", applicationName: "Framed" }],
    classNames: ["Order"], hiddenCount: 2,
  });

  const impact = await inspectDelete("productPanels", PRODUCT_PANEL, "orders");
  expect(impact.total).toBe(6);
  expect(impact.objects).toEqual(expect.arrayContaining([
    targetInfo(PRODUCT_PANEL, "home", "Operations Home"),
    targetInfo(APPLICATION_PANEL_USE, "orders-entry", "Orders (/applications/app-orders/list)"),
    targetInfo(APPLICATION, "app-framed", "the frame of application “Framed”"),
    targetInfo(OBJECT_TYPE, "Order", "Order"),
  ]));
  expect(impact.objects).toHaveLength(4);
  expect(impact.summary).toContain("Orders dashboard");
  expect(impact.summary).toContain("2");
});

it("always supplies a confirmation for an unreferenced healthy panel", async () => {
  vi.mocked(readCurrentPanelLabel).mockResolvedValue("Orders dashboard");
  vi.mocked(currentProductUsedBy).mockResolvedValueOnce({ panels: [], applicationEntries: [], applicationFrames: [], classNames: [], hiddenCount: 0 });
  expect(await inspectDelete("productPanels", PRODUCT_PANEL, "orders")).toMatchObject({
    total: 1, objects: [targetInfo(PRODUCT_PANEL, "orders", "Orders dashboard")],
  });
});

it.each([
  { panels: [{ id: "orders", name: "Orders dashboard" }], hiddenCount: 2, total: 3, objects: [targetInfo(PRODUCT_PANEL, "orders", "Orders dashboard")] },
  { panels: [], hiddenCount: 1, total: 1, objects: [] },
  { panels: [], hiddenCount: 0, total: 1, objects: [targetInfo(PRODUCT_PROJECTION, "table", "Order table")] },
])("previews projection deletion with $hiddenCount hidden users", async ({ panels, hiddenCount, total, objects }) => {
  vi.mocked(readCurrentProjection).mockResolvedValueOnce(productProjectionSchema.parse({
    id: "table", domainId: "domain", ownerId: "reader", editable: true, revision: 2,
    createdAt: "2026-11-21T00:00:00.000Z", updatedAt: "2026-11-21T00:00:00.000Z",
    name: "Order table", description: "", visibility: "private", componentId: "@ontomato/sdk:ObjectList",
    inputs: {}, outputs: {}, config: {}, data: {},
  }));
  vi.mocked(currentProductUsedBy).mockResolvedValueOnce({ panels, hiddenCount });
  const impact = await inspectDelete("productProjections", PRODUCT_PROJECTION, "table");
  expect(impact).toMatchObject({ total, objects });
  expect(impact.summary).toContain("Order table");
  if (hiddenCount) expect(impact.summary).toContain(String(hiddenCount));
});

const definition = { name: "Orders", description: "", visibility: "private" };
it.each([
  [PRODUCT_PANEL, { ...definition, content: { html: "<main></main>" }, manifest: { state: {}, members: {} } }],
  [PRODUCT_PROJECTION, { ...definition, componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {}, data: {} }],
  [APPLICATION, {
    entry: { path: "/applications/app-orders", renderer: "panels" }, panelUses: [], initialOpenEntryIds: [],
    declaration: { names: { en: "Orders" }, descriptions: {}, icon: "app", groups: [] },
  }],
] as const)("reports the created identity when saving a draft %s", async (objectType, values) => {
  const save = productCatalogServerOperations.find(op => op.handlerRef === `${objectType}.save`)!;
  if (save.kind !== "form.save") throw new Error("Expected a form save");
  const primaryKey = objectType === APPLICATION ? "app-orders" : "orders";
  const outcome = await save.execute(impactHost, { kind: "draft", id: primaryKey }, { values }, "intent-1");

  expect(outcome).toMatchObject({ kind: "success", created: { objectType, primaryKey } });
  if (objectType === APPLICATION) {
    expect(outcome).toMatchObject({ message: expect.stringContaining("Orders panel") });
    expect(outcome).toMatchObject({ message: expect.stringContaining("Borrowed metric") });
  }
});

it.each([PRODUCT_PROJECTION, PRODUCT_PANEL, APPLICATION])("describes %s save in the reader's language", async type => {
  const owner = { domainId: "domain", userId: "reader" };
  const projection = productProjectionSchema.parse({
    id: "editor", domainId: owner.domainId, ownerId: owner.userId, editable: true,
    revision: 1, createdAt: "2026-11-21T00:00:00.000Z", updatedAt: "2026-11-21T00:00:00.000Z",
    name: "Catalogue editor", description: "", visibility: "private", componentId: "@ontomato/sdk:ObjectForm",
    inputs: {}, outputs: {}, config: {},
    data: { createForm: { source: { type: { kind: "PlatformObjectType", id: type } }, read: "createForm", params: {} } },
    operations: { save: { operation: { kind: "PlatformOperation", id: `${type}.save` } } },
  });
  const member = { target: { projectionId: projection.id } };
  const placement = { projection, member, slot: "form", panel: { manifest: { members: { form: member }, state: {} } } };

  const describe = (locale: string) => readRegisteredProjectionOperations({ owner, credentials: { locale } }, placement, {});
  expect(await describe("en")).toMatchObject({ save: { label: "Save" } });
  expect(await describe("fr")).toMatchObject({ save: { label: "Enregistrer" } });
});

it("includes object-variant fields and nested array-row variant fields in fieldPatterns", () => {
  const text = (path: string, label: string): PanelFormField => ({
    path, label, valueSchema: { type: "string" }, required: false, readOnly: false, control: { kind: "text" },
  });
  const option = (value: string, label: string) => ({
    value, label, description: null, disabled: false, disabledReason: null,
  });
  const fields: PanelFormField[] = [{
    path: "/steps",
    label: "Steps",
    valueSchema: { type: "array" },
    required: false,
    readOnly: false,
    control: {
      kind: "object-array",
      itemFields: [{
        path: "/executor",
        label: "Executor",
        valueSchema: { type: "object" },
        required: false,
        readOnly: false,
        control: {
          kind: "object",
          fields: [{
            path: "/mode",
            label: "Mode",
            valueSchema: { type: "string" },
            required: true,
            readOnly: false,
            control: { kind: "select", options: [option("none", "None"), option("rule", "Rule"), option("agent", "Agent")] },
          }],
          variantBy: "/mode",
          variants: {
            rule: [text("/ruleId", "Rule")],
            agent: [text("/agentId", "Agent"), text("/prompt/template", "Prompt")],
          },
        },
      }],
    },
  }];

  expect(fieldPatterns(fields)).toEqual([
    ["steps"],
    ["steps", "*", "executor"],
    ["steps", "*", "executor", "mode"],
    ["steps", "*", "executor", "ruleId"],
    ["steps", "*", "executor", "agentId"],
    ["steps", "*", "executor", "prompt", "template"],
  ]);
});

it.each([
  ["not found", { status: "error", code: "APPLICATION_NOT_FOUND", error: "Not found" }, undefined],
  ["forbidden", { status: "forbidden", error: "Forbidden" }, { status: "forbidden", reason: "Forbidden" }],
  ["owner error", { status: "error", code: "PANEL_READ_FAILED", error: "ECONNREFUSED" },
    { status: "error", code: "PANEL_READ_FAILED", message: "ECONNREFUSED" }],
] as const)("refuses applications.delete for a missing application and fails on an owner refusal (%s)", async (_kind, result, failure) => {
  javaReads.answer = () => result;
  const owner = { domainId: "domain", userId: "reader" };
  const projection = productProjectionSchema.parse({
    id: "app-actions", domainId: owner.domainId, ownerId: owner.userId, editable: true,
    revision: 1, createdAt: "2026-11-23T00:00:00.000Z", updatedAt: "2026-11-23T00:00:00.000Z",
    name: "Application actions", description: "", visibility: "private", componentId: "@ontomato/sdk:ObjectHeader",
    inputs: { app: { kind: "object", objectType: APPLICATION } }, outputs: {}, config: {},
    data: {},
    operations: {
      delete: { operation: { kind: "PlatformOperation", id: "applications.delete" }, target: { input: "app" } },
      addEntry: { operation: { kind: "PlatformOperation", id: "applications.addEntry" }, target: { input: "app" } },
    },
  });
  const member = { target: { projectionId: projection.id }, inputs: { app: { state: "selected" } } };
  const placement = {
    projection,
    member,
    slot: "header",
    panel: {
      manifest: {
        members: { header: member },
        state: {
          selected: {
            type: { kind: "object" as const, objectType: APPLICATION },
            personal: false,
            deepLink: false,
            external: false,
          },
        },
      },
    },
  };

  const admitted = readRegisteredProjectionOperations(
    { owner, credentials: { locale: "en" } },
    placement,
    { app: { className: APPLICATION, primaryKey: "app-1" } },
  );
  if (failure) {
    await expect(admitted).rejects.toMatchObject({ response: failure });
    return;
  }
  const described = await admitted;
  expect(described.delete?.unavailable).toEqual({ reason: en["panels.productCatalog.application.availabilityUnavailable"] });
  expect(described.addEntry).toBeDefined();
  expect(described.addEntry?.unavailable).toBeUndefined();
});

it("marks applications.delete unavailable for read-only applications and available when maintainable", async () => {
  const owner = { domainId: "domain", userId: "reader" };
  const projection = productProjectionSchema.parse({
    id: "app-delete", domainId: owner.domainId, ownerId: owner.userId, editable: true,
    revision: 1, createdAt: "2026-11-23T00:00:00.000Z", updatedAt: "2026-11-23T00:00:00.000Z",
    name: "Delete application", description: "", visibility: "private", componentId: "@ontomato/sdk:OperationButton",
    inputs: { app: { kind: "object", objectType: APPLICATION } }, outputs: {}, config: { operation: "delete" },
    data: {},
    operations: {
      delete: { operation: { kind: "PlatformOperation", id: "applications.delete" }, target: { input: "app" } },
    },
  });
  const member = { target: { projectionId: projection.id }, inputs: { app: { state: "selected" } } };
  const placement = {
    projection,
    member,
    slot: "deleteApp",
    panel: {
      manifest: {
        members: { deleteApp: member },
        state: {
          selected: {
            type: { kind: "object" as const, objectType: APPLICATION },
            personal: false,
            deepLink: false,
            external: false,
          },
        },
      },
    },
  };
  const readOps = () => readRegisteredProjectionOperations(
    { owner, credentials: { locale: "en" } },
    placement,
    { app: { className: APPLICATION, primaryKey: "app-1" } },
  );

  javaReads.answer = () => ({ status: "ready", payload: { canMaintain: false } });
  expect((await readOps()).delete?.unavailable).toEqual({ reason: en["panels.productCatalog.application.readOnly"] });

  javaReads.answer = () => ({ status: "ready", payload: { canMaintain: true } });
  expect((await readOps()).delete?.unavailable).toBeUndefined();
  // The facts are read as the person, without a placement.
  expect(javaReads.items.at(-1)).toEqual([{ source: { kind: "direct" },
    call: { type: APPLICATION, name: "deleteAvailability", parameters: { primaryKey: "app-1" } } }]);
});

it("preserves existing entry icons when saving entries from a form that does not submit icon", async () => {
  const save = productCatalogServerOperations.find(op => op.handlerRef === `${APPLICATION}.save`)!;
  if (save.kind !== "form.save") throw new Error("Expected a form save");
  const existingEntry = {
    id: "entry-roles",
    pageKey: "roles",
    panelId: "panel-roles",
    path: "/applications/app-1/roles",
    names: { en: "Roles" },
    icon: "user-cog",
  };
  applicationForm.mockResolvedValue({
    values: {
      entry: { path: "/applications/app-1", renderer: "panels" },
      panelUses: [existingEntry],
    },
    fields: [],
  });
  applicationSaveEntries.mockResolvedValue(undefined);

  await save.execute(
    impactHost,
    { kind: "object", objectType: APPLICATION, primaryKey: "app-1" },
    {
      values: {
        id: "entry-roles",
        pageKey: "roles",
        panelId: "panel-roles",
        path: "/applications/app-1/roles",
        names: { en: "Roles updated" },
      },
    },
    "intent-icon-single",
  );
  expect(applicationSaveEntries).toHaveBeenCalledWith("app-1", expect.objectContaining({
    panelUses: [expect.objectContaining({ id: "entry-roles", icon: "user-cog", names: { en: "Roles updated" } })],
  }));

  applicationSaveEntries.mockClear();
  await save.execute(
    impactHost,
    { kind: "object", objectType: APPLICATION, primaryKey: "app-1" },
    {
      values: {
        entry: { path: "/applications/app-1", renderer: "panels" },
        panelUses: [{
          id: "entry-roles",
          pageKey: "roles",
          panelId: "panel-roles",
          path: "/applications/app-1/roles",
          names: { en: "Roles bulk" },
        }],
      },
      submittedFields: ["/entry", "/panelUses"],
    },
    "intent-icon-bulk",
  );
  expect(applicationSaveEntries).toHaveBeenCalledWith("app-1", expect.objectContaining({
    panelUses: [expect.objectContaining({ id: "entry-roles", icon: "user-cog", names: { en: "Roles bulk" } })],
  }));
});

it("saves a new entry from submitted fields using the registration DTO", async () => {
  const save = productCatalogServerOperations.find(op => op.handlerRef === `${APPLICATION}.save`)!;
  if (save.kind !== "form.save") throw new Error("Expected a form save");
  const entry = { path: "/applications/app-1", renderer: "panels" };
  const use = { id: "roles", names: { en: "roles" }, pageKey: "roles-view", panelId: "panel-roles", path: `${entry.path}/roles` };
  applicationForm.mockResolvedValue({ values: { entry, panelUses: [] }, fields: [] });
  applicationSaveEntries.mockResolvedValue(undefined);

  await save.execute(impactHost, { kind: "object", objectType: APPLICATION, primaryKey: "app-1" }, {
    values: use,
    submittedFields: ["/id", "/pageKey", "/panelId", "/path", "/names"],
  }, "intent-new-entry");

  expect(applicationSaveEntries).toHaveBeenCalledWith("app-1", { entry, panelUses: [use] });
});

it("returns localized constraint messages for overlong panel fields and missing projection componentId", async () => {
  const zhHost = { ...impactHost, locale: "zh-CN", executor: { ...impactHost.executor, credentials: { locale: "zh-CN" } } };

  const panelSave = productCatalogServerOperations.find(op => op.handlerRef === `${PRODUCT_PANEL}.save`)!;
  if (panelSave.kind !== "form.save") throw new Error("Expected a form save");
  const overlongPanel = await panelSave.execute(zhHost, { kind: "draft", id: "p-long" }, {
    values: {
      name: "a".repeat(201),
      description: "b".repeat(2001),
      visibility: "private",
      content: { html: "<div></div>" },
      manifest: { state: {}, members: {} },
    },
  }, "intent-long-panel");
  expect(overlongPanel).toMatchObject({
    kind: "refusal",
    code: "INVALID_REQUEST",
    errors: [
      { field: "/name", code: "value_too_long", message: "最多 200 个字符。" },
      { field: "/description", code: "value_too_long", message: "最多 2000 个字符。" },
    ],
  });

  const projSave = productCatalogServerOperations.find(op => op.handlerRef === `${PRODUCT_PROJECTION}.save`)!;
  if (projSave.kind !== "form.save") throw new Error("Expected a form save");
  const missingComponent = await projSave.execute(zhHost, { kind: "draft", id: "pr-no-comp" }, {
    values: {
      name: "Demo",
      description: "",
      visibility: "private",
      componentId: "",
      inputs: {},
      outputs: {},
      config: {},
      data: {},
    },
  }, "intent-no-comp");
  expect(missingComponent).toMatchObject({
    kind: "refusal",
    code: "INVALID_REQUEST",
    errors: [{ field: "/componentId", code: "required", message: "此项必填。" }],
  });
});

it("exposes a form field lookup failure while refusing invalid values without writing", async () => {
  const save = productCatalogServerOperations.find(op => op.handlerRef === `${PRODUCT_PANEL}.save`)!;
  if (save.kind !== "form.save") throw new Error("Expected a form save");
  const error = new HttpError(503, "Panel form facts are unavailable", "PRODUCT_GOVERNANCE_UNAVAILABLE");
  vi.mocked(readCurrentPanel).mockRejectedValueOnce(error);
  vi.mocked(saveCurrentPanel).mockClear();

  await expect(save.execute(impactHost, { kind: "object", objectType: PRODUCT_PANEL, primaryKey: "orders" }, {
    values: { ...definition, name: "x".repeat(201), content: { html: "<main></main>" }, manifest: { state: {}, members: {} } },
    revision: 7,
  }, "intent-invalid-edit")).rejects.toBe(error);
  expect(saveCurrentPanel).not.toHaveBeenCalled();
});

it("accepts private publicationAccess when creating a panel from the form", async () => {
  const save = productCatalogServerOperations.find(op => op.handlerRef === `${PRODUCT_PANEL}.save`)!;
  if (save.kind !== "form.save") throw new Error("Expected a form save");
  vi.mocked(saveCurrentPanel).mockResolvedValueOnce({} as never);

  const outcome = await save.execute(impactHost, { kind: "draft" }, {
    values: {
      id: "panel-private",
      name: "Private Panel",
      description: "",
      visibility: "private",
      publicationAccess: { kind: "private" },
      content: { html: '<div id="app"></div>', module: 'import { mountPanel } from "@ontomato/sdk/panel"; await mountPanel({});' },
      manifest: { state: {}, members: {} },
    },
  }, "intent-private-panel");

  expect(outcome).toMatchObject({ kind: "success", data: { id: "panel-private" } });
  expect(saveCurrentPanel).toHaveBeenCalledWith(
    impactHost.executor.owner,
    impactHost.executor.credentials,
    "panel-private",
    expect.objectContaining({ name: "Private Panel" }),
    0,
    { kind: "private" },
  );
});

const appDelete = () => productCatalogServerOperations.find(op => op.handlerRef === "applications.delete")!;
const appTarget = { kind: "object", objectType: APPLICATION, primaryKey: "app-orders" } as const;
const onlyThisApplication = [
  { kind: "panel", id: "orders-list", name: "Orders list" },
  { kind: "projection", id: "orders-table", name: "Orders table" },
] as const;

function deleteApplication(basis: unknown, option?: boolean) {
  const operation = appDelete();
  if (operation.kind !== "action" || operation.targetInput === undefined) throw new Error("Expected a targeted action");
  return option === undefined
    ? operation.execute(impactHost, appTarget, {}, "delete-app")
    : operation.execute(impactHost, appTarget, {}, "delete-app", basis as never, option);
}

it("lists the panels and projections only the application uses and offers to delete them, checked", async () => {
  applicationRecord.mockResolvedValue({ id: "app-orders", names: { en: "Orders" }, canMaintain: true, panelUses: [] });
  applicationProducts.only.mockResolvedValueOnce([...onlyThisApplication]);
  const impact = await appDelete().inspectImpact!.inspect(impactHost, [{ target: appTarget, input: {} }]);
  expect(impact).toEqual({
    summary: "Deleting “Orders” takes the published application offline. Only this application uses the panels and projections below (2).",
    total: 3,
    objects: [
      targetInfo(APPLICATION, "app-orders", "Orders"),
      targetInfo(PRODUCT_PANEL, "orders-list", "Panel: Orders list"),
      targetInfo(PRODUCT_PROJECTION, "orders-table", "Projection: Orders table"),
    ],
    option: { label: "Also delete these panels and projections", checked: true },
    basis: { products: onlyThisApplication },
  });
  const { basis: _basis, ...shown } = impact!;
  expect(panelOperationImpactSchema.parse(shown)).toEqual(shown);

  // With nothing only it uses, the confirmation names the application alone and offers no option.
  applicationProducts.only.mockResolvedValueOnce([]);
  expect(await appDelete().inspectImpact!.inspect(impactHost, [{ target: appTarget, input: {} }])).toEqual({
    summary: "Deleting “Orders” takes the published application offline.", total: 1,
    objects: [targetInfo(APPLICATION, "app-orders", "Orders")],
  });
});

it("deletes the application first, then the listed items when the option stays checked, naming what it kept", async () => {
  deletePublishedApplication.mockReset().mockResolvedValue(undefined);
  applicationProducts.delete.mockReset().mockResolvedValueOnce({
    deleted: [onlyThisApplication[1]],
    kept: [{ ...onlyThisApplication[0], reason: "you do not have edit permission" }],
  });
  await expect(deleteApplication({ products: onlyThisApplication }, true)).resolves.toEqual({
    kind: "success", data: {},
    message: "The application was deleted, but these were not: Panel: Orders list (you do not have edit permission).",
    affected: {
      objects: [{ objectType: APPLICATION, primaryKey: "app-orders" }, { objectType: PRODUCT_PROJECTION, primaryKey: "orders-table" }],
      objectTypes: [APPLICATION, PRODUCT_PROJECTION],
      removed: [{ objectType: PRODUCT_PROJECTION, primaryKey: "orders-table" }],
    },
  });
  expect(deletePublishedApplication.mock.invocationCallOrder[0])
    .toBeLessThan(applicationProducts.delete.mock.invocationCallOrder[0]!);
  expect(applicationProducts.delete).toHaveBeenCalledWith(impactHost.executor.owner, impactHost.executor.credentials, onlyThisApplication);
});

it("deletes only the application when the option is unchecked or none was offered", async () => {
  deletePublishedApplication.mockReset().mockResolvedValue(undefined);
  applicationProducts.delete.mockReset();
  const onlyTheApplication = {
    kind: "success", data: {},
    affected: { objects: [{ objectType: APPLICATION, primaryKey: "app-orders" }], objectTypes: [APPLICATION] },
  };
  await expect(deleteApplication({ products: onlyThisApplication }, false)).resolves.toEqual(onlyTheApplication);
  await expect(deleteApplication(undefined)).resolves.toEqual(onlyTheApplication);
  expect(deletePublishedApplication).toHaveBeenCalledTimes(2);
  expect(applicationProducts.delete).not.toHaveBeenCalled();
});

it("deletes nothing else when the application's delete is refused, as while a conversation runs", async () => {
  deletePublishedApplication.mockReset().mockRejectedValue(new HttpError(409, "A conversation is changing this application", "WORKSPACE_BUSY"));
  applicationProducts.delete.mockReset();
  await expect(deleteApplication({ products: onlyThisApplication }, true)).resolves.toMatchObject({ kind: "refusal", code: "WORKSPACE_BUSY" });
  expect(applicationProducts.delete).not.toHaveBeenCalled();
});
