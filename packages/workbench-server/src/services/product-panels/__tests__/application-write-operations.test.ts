import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import { APPLICATION } from "@ontomato/contracts/platform-object-types";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthFailedError, BackendResponseError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import { applicationWriteOperations } from "../application-write-operations";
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

function applicationOperation(id: string): PanelWriteServerOperation {
  const operation = applicationWriteOperations.find(item => item.handlerRef === id);
  if (!operation) throw new Error(`Missing application operation ${id}`);
  return operation;
}

const saveOperation = applicationOperation(`${APPLICATION}.save`);
const addEntryOperation = applicationOperation("applications.addEntry");
const updateEntryOperation = applicationOperation("applications.updateEntry");
const deleteEntryOperation = applicationOperation("applications.deleteEntry");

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

  it.each(["MANAGEMENT_FORBIDDEN", "ENTRY_LABEL_FORBIDDEN"])("preserves the owner problem on a denied entry label (%s)", async code => {
    const params = { operation: "applications.changeEntries", operationLabel: "Change application entries" };
    const raw = "<html>Internal owner diagnostic</html>";
    mocks.request.mockResolvedValueOnce(Response.json({ code, params, message: raw }, {
      status: 403, headers: { "x-correlation-id": "corr-entry-label" },
    }));
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    if (addEntryOperation.kind !== "action" || !addEntryOperation.targetInput) throw new Error("Expected an entry action");
    const refusal = await addEntryOperation.targetLabel(createHost(), target).catch(error => error);
    expect(refusal).toMatchObject({
      status: 403, code: code === "MANAGEMENT_FORBIDDEN" ? code : "APPLICATION_NOT_FOUND", source: "java", params,
      problem: { code, params, correlationId: "corr-entry-label" },
    });
    expect(refusal.problem).not.toHaveProperty("detail");
    expect(refusal.message).not.toContain(raw);
  });

  it("completes an identity-only save directly from /prepare without local validation or /commit", async () => {
    expect(saveOperation.managementPermissions).toEqual(["applications.save"]);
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

  it("preserves structured 4xx refusal receipts and throws BackendResponseError for unreadable 4xx bodies on /commit", async () => {
    const target = { kind: "object" as const, objectType: APPLICATION, primaryKey: "app-orders" };
    const refusal = {
      kind: "refusal" as const,
      code: "APPLICATION_FORBIDDEN",
      message: "Edit denied",
      error: {
        code: "APPLICATION_FORBIDDEN", message: "Edit denied",
        params: { objectKind: "APPLICATION", objectKindLabel: "Application", verb: "EDIT", verbLabel: "Edit" },
        correlationId: "corr-edit",
      },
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
      .mockResolvedValueOnce(Response.json(refusal));

    await expect(saveOperation.execute(createHost(), target as never, { values: registration }, "intent-commit-refused"))
      .resolves.toEqual(refusal);

    mocks.request
      .mockResolvedValueOnce(Response.json({
        kind: "needsValidation", applicationId: "app-orders", createOnly: false, registration, references,
      }))
      .mockResolvedValueOnce(new Response("<html>Bad gateway</html>", { status: 409 }));

    await expect(saveOperation.execute(createHost(), target as never, { values: registration }, "intent-unreadable"))
      .rejects.toBeInstanceOf(BackendResponseError);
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
