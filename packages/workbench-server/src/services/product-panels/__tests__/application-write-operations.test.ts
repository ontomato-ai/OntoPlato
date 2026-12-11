import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthFailedError, BackendResponseError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import { applicationPanelWriteOperation } from "../application-write-operations";
import { declaredServerOperation } from "../declared-operation-executor";
import { operationTextFor, type DeclaredOperation, type OperationOwner } from "../owner-operation";
import { ownerOperationCatalog } from "../owner-operation-catalog";
import type { PanelOperationHost, PanelWriteServerOperation } from "../server-operations";

const mocks = vi.hoisted(() => ({
  request: vi.fn(),
  validateApplicationPanelReferences: vi.fn(),
  readInitialEntryCandidates: vi.fn(),
}));

vi.mock("../current", () => ({
  validateApplicationPanelReferences: mocks.validateApplicationPanelReferences,
}));

vi.mock("../../governance/policy-access", () => ({
  readInitialEntryCandidates: mocks.readInitialEntryCandidates,
}));

const specialWrites = new Map([["applicationPanelWrite", applicationPanelWriteOperation]]);
const catalogOwner: OperationOwner = {
  operations: ownerOperationCatalog.operations,
  text: operationTextFor(ownerOperationCatalog.locales),
};

function specialApplicationOperation(id: string): PanelWriteServerOperation {
  const base = ownerOperationCatalog.operations.find(item => item.id === id);
  if (!base) throw new Error(`Missing operation ${id} in catalog`);
  const { request: _request, ...rest } = base;
  const declaration: DeclaredOperation = {
    ...rest,
    special: { implementation: "applicationPanelWrite", reason: "Node validates panel references before Java commits." },
  };
  const operation = declaredServerOperation(declaration, catalogOwner, {}, specialWrites);
  if (operation.effect !== "write") throw new Error(`Expected write operation for ${id}`);
  return operation;
}

const saveOperation = specialApplicationOperation(`${APPLICATION}.save`);
const addEntryOperation = specialApplicationOperation("applications.addEntry");
const updateEntryOperation = specialApplicationOperation("applications.updateEntry");
const deleteEntryOperation = specialApplicationOperation("applications.deleteEntry");

const owner = { domainId: "dom-1", userId: "user-1" };
const credentials = { token: "tok-1", apiKey: "", locale: "en" };

function createHost(locale = "en"): PanelOperationHost {
  return {
    initiator: { owner, credentials },
    executor: { owner, credentials },
    locale,
    requestWorkbench: vi.fn(),
    request: mocks.request,
  };
}

describe("applicationPanelWrite special panel operations", () => {
  beforeAll(() => {
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "service-token-1");
  });

  afterAll(() => {
    vi.unstubAllEnvs();
  });

  beforeEach(() => {
    vi.resetAllMocks();
    mocks.validateApplicationPanelReferences.mockResolvedValue(undefined);
    mocks.readInitialEntryCandidates.mockResolvedValue([]);
  });

  it("completes an identity-only save directly from /prepare without local validation or /commit", async () => {
    mocks.request.mockResolvedValueOnce(Response.json({
      kind: "completed",
      receipt: { kind: "success", data: { id: "app-orders" } },
    }));

    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    const input = { values: { icon: "pages" }, submittedFields: ["/icon"] };
    const outcome = await saveOperation.execute(createHost(), target as never, input, "intent-1");

    expect(outcome).toEqual({
      kind: "success",
      data: { id: "app-orders" },
      affected: {
        objects: [{ objectType: APPLICATION, primaryKey: "app-orders" }],
        objectTypes: [APPLICATION],
      },
    });
    expect(mocks.request).toHaveBeenCalledTimes(1);
    expect(mocks.request).toHaveBeenCalledWith(
      `${DATA_QUERY_GATEWAY}/internal/platform/applications/panel-operation/save/prepare`,
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ target, input }),
        headers: expect.objectContaining({
          "Content-Type": "application/json",
          "X-Ontomato-Query-Service-Token": "service-token-1",
        }),
      }),
    );
    expect(mocks.validateApplicationPanelReferences).not.toHaveBeenCalled();
    expect(mocks.readInitialEntryCandidates).not.toHaveBeenCalled();
  });

  it("validates panelUses locally, computes initial entry candidates, commits, and strips createdId on draft create", async () => {
    const registration = {
      entry: { path: "/applications/app-orders", renderer: "panels" },
      panelUses: [{
        id: "use-main", pageKey: "main", panelId: "panel-main",
        path: "/applications/app-orders/main", names: { en: "Orders" },
      }],
      declaration: { names: { en: "Orders" }, descriptions: {}, icon: "folder", groups: [] },
      initialOpenEntryIds: ["use-main"],
    };
    const initialOpenEntries = [{ entryId: "app-orders/use-main", roots: { panelIds: ["panel-main"], agentIds: [] } }];
    const references = {
      domainId: "dom-1",
      applicationId: "app-orders",
      icon: "folder",
      uses: [{ id: "use-main", panelId: "panel-main" }],
      delivery: { panels: [], projections: [] },
      initialOpenEntries,
    };
    const candidates = [{
      entryId: "app-orders/use-main",
      objects: [{ kind: "PANEL", id: "panel-main", verb: "USE", fixed: false, scope: null, ownerId: "user-1", label: "Orders" }],
    }];

    mocks.request
      .mockResolvedValueOnce(Response.json({
        kind: "needsValidation",
        applicationId: "app-orders",
        createOnly: true,
        registration,
        references,
      }))
      .mockResolvedValueOnce(Response.json({
        kind: "success",
        data: { id: "app-orders", createdId: "app-orders" },
        message: "Opened Orders.",
      }));
    mocks.readInitialEntryCandidates.mockResolvedValueOnce(candidates);

    const target = { kind: "draft" as const };
    const input = { values: registration };
    const outcome = await saveOperation.execute(createHost("zh-CN"), target as never, input, "intent-create");

    expect(outcome).toEqual({
      kind: "success",
      data: { id: "app-orders" },
      created: { objectType: APPLICATION, primaryKey: "app-orders" },
      affected: {
        objects: [{ objectType: APPLICATION, primaryKey: "app-orders" }],
        objectTypes: [APPLICATION],
      },
      message: "Opened Orders.",
    });
    expect(mocks.validateApplicationPanelReferences).toHaveBeenCalledWith(
      expect.objectContaining({
        domainId: "dom-1",
        applicationId: "app-orders",
        registrant: expect.objectContaining({ token: "tok-1", locale: "zh-CN" }),
      }),
      "zh-CN",
    );
    expect(mocks.readInitialEntryCandidates).toHaveBeenCalledWith("dom-1", initialOpenEntries, "zh-CN");
    expect(mocks.request).toHaveBeenNthCalledWith(
      2,
      `${DATA_QUERY_GATEWAY}/internal/platform/applications/panel-operation/save/commit`,
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          applicationId: "app-orders",
          createOnly: true,
          registration,
          validation: { references, candidates },
        }),
        headers: expect.objectContaining({
          "Content-Type": "application/json",
          "X-Ontomato-Query-Service-Token": "service-token-1",
        }),
      }),
    );
  });

  it.each([
    ["addEntry", addEntryOperation, { entry: { id: "use-2", pageKey: "p2", panelId: "panel-2", path: "/applications/app-orders/p2", names: { en: "Two" } } }],
    ["updateEntry", updateEntryOperation, { entryId: "use-2", entry: { id: "use-2", pageKey: "p2", panelId: "panel-2", path: "/applications/app-orders/p2", names: { en: "Two" } } }],
    ["deleteEntry", deleteEntryOperation, { entryId: "use-2" }],
  ] as const)("executes %s through prepare, local validation, and commit", async (opName, operation, input) => {
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    const registration = {
      entry: { path: "/applications/app-orders", renderer: "panels" },
      panelUses: [],
    };
    const references = {
      domainId: "dom-1",
      applicationId: "app-orders",
      uses: [],
      delivery: { panels: [], projections: [] },
    };
    mocks.request
      .mockResolvedValueOnce(Response.json({
        kind: "needsValidation",
        applicationId: "app-orders",
        createOnly: false,
        registration,
        references,
      }))
      .mockResolvedValueOnce(Response.json({ kind: "success", data: {} }));

    const outcome = await operation.execute(createHost(), target as never, input, `intent-${opName}`);

    expect(outcome).toEqual({
      kind: "success",
      data: {},
      affected: {
        objects: [{ objectType: APPLICATION, primaryKey: "app-orders" }],
        objectTypes: [APPLICATION],
      },
    });
    expect(mocks.request).toHaveBeenNthCalledWith(
      1,
      `${DATA_QUERY_GATEWAY}/internal/platform/applications/panel-operation/${opName}/prepare`,
      expect.objectContaining({ body: JSON.stringify({ target, input }) }),
    );
    expect(mocks.request).toHaveBeenNthCalledWith(
      2,
      `${DATA_QUERY_GATEWAY}/internal/platform/applications/panel-operation/${opName}/commit`,
      expect.objectContaining({
        body: JSON.stringify({
          applicationId: "app-orders",
          createOnly: false,
          registration,
          validation: { references, candidates: [] },
        }),
      }),
    );
    expect(mocks.readInitialEntryCandidates).not.toHaveBeenCalled();
  });

  it("maps PAGE_DEFAULT_AGENT_UNAVAILABLE useId to /panelUses/<index>/defaultAgent field refusal", async () => {
    const registration = {
      entry: { path: "/applications/app-orders", renderer: "panels" },
      panelUses: [
        { id: "entry-chat", kind: "frame-conversation", pageKey: "chat", path: "/applications/app-orders/chat", names: { en: "Chat" }, defaultAgent: { kind: "preset", agentKind: "analysis" } },
        { id: "entry-two", pageKey: "two", panelId: "panel-two", path: "/applications/app-orders/two", names: { en: "Two" }, defaultAgent: { kind: "id", id: "agent-disabled" } },
      ],
    };
    const references = {
      domainId: "dom-1",
      applicationId: "app-orders",
      frameConversationEntryIds: ["entry-chat"],
      uses: [{ id: "entry-two", panelId: "panel-two", defaultAgent: { kind: "id", id: "agent-disabled" } }],
      delivery: { panels: [], projections: [] },
    };
    mocks.request.mockResolvedValueOnce(Response.json({
      kind: "needsValidation",
      applicationId: "app-orders",
      createOnly: false,
      registration,
      references,
    }));
    const reason = "The selected default agent is disabled.";
    mocks.validateApplicationPanelReferences.mockRejectedValueOnce(
      new HttpError(409, reason, "PAGE_DEFAULT_AGENT_UNAVAILABLE", { useId: "entry-two" }),
    );

    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    const outcome = await saveOperation.execute(createHost(), target as never, { values: registration }, "intent-agent");

    expect(outcome).toEqual({
      kind: "refusal",
      code: "PAGE_DEFAULT_AGENT_UNAVAILABLE",
      message: reason,
      errors: [{ field: "/panelUses/1/defaultAgent", code: "target_unavailable", message: reason }],
    });
    expect(mocks.request).toHaveBeenCalledTimes(1);
  });

  it("converts other 4xx validation errors into refusals without calling /commit", async () => {
    const registration = {
      entry: { path: "/applications/app-orders", renderer: "panels" },
      panelUses: [{ id: "entry-one", pageKey: "one", panelId: "panel-secret", path: "/applications/app-orders/one", names: { en: "One" } }],
    };
    const references = {
      domainId: "dom-1",
      applicationId: "app-orders",
      uses: [{ id: "entry-one", panelId: "panel-secret" }],
      delivery: { panels: [], projections: [] },
    };
    mocks.request.mockResolvedValueOnce(Response.json({
      kind: "needsValidation",
      applicationId: "app-orders",
      createOnly: false,
      registration,
      references,
    }));
    mocks.validateApplicationPanelReferences.mockRejectedValueOnce(
      new HttpError(403, "Panel 'panel-secret': Forbidden", "OBJECT_FORBIDDEN", { panelId: "panel-secret" }),
    );

    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    const outcome = await saveOperation.execute(createHost(), target as never, { values: registration }, "intent-403");

    expect(outcome).toEqual({
      kind: "refusal",
      code: "OBJECT_FORBIDDEN",
      message: "Panel 'panel-secret': Forbidden",
    });
    expect(mocks.request).toHaveBeenCalledTimes(1);
  });

  it("preserves structured 4xx refusal receipts and reports unreadable 4xx bodies on /commit", async () => {
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    const refusal = {
      kind: "refusal" as const,
      code: "APPLICATION_ENTRY_INVALID",
      message: "Invalid entry",
      errors: [{ field: "/panelUses/0/path", code: "invalid_format", message: "Invalid path" }],
    };
    mocks.request.mockResolvedValueOnce(Response.json({ kind: "completed", receipt: refusal }));
    expect(await saveOperation.execute(createHost(), target as never, { values: {} }, "intent-refusal")).toEqual(refusal);

    const registration = { entry: { path: "/applications/app-orders", renderer: "panels" }, panelUses: [] };
    const references = { domainId: "dom-1", applicationId: "app-orders", uses: [], delivery: { panels: [], projections: [] } };
    mocks.request
      .mockResolvedValueOnce(Response.json({
        kind: "needsValidation",
        applicationId: "app-orders",
        createOnly: false,
        registration,
        references,
      }))
      .mockResolvedValueOnce(new Response("<html>Bad gateway</html>", { status: 409 }));

    expect(await saveOperation.execute(createHost(), target as never, { values: registration }, "intent-unreadable")).toEqual({
      kind: "refusal",
      code: "OWNER_REFUSAL_UNREADABLE",
      message: "The owner refused this, but the reason it gave could not be read.",
    });
  });

  it("rethrows 401 and 5xx backend errors instead of swallowing them into refusals", async () => {
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    mocks.request.mockResolvedValueOnce(Response.json({ message: "Expired" }, { status: 401 }));
    await expect(saveOperation.execute(createHost(), target as never, { values: {} }, "intent-401"))
      .rejects.toBeInstanceOf(AuthFailedError);

    mocks.request.mockResolvedValueOnce(Response.json({ message: "Down" }, { status: 503 }));
    await expect(saveOperation.execute(createHost(), target as never, { values: {} }, "intent-503"))
      .rejects.toBeInstanceOf(BackendResponseError);
  });
});
