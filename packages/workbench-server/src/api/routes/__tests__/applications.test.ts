import express from "express";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { parsePlatformErrorBody } from "@ontomato/contracts/error-body";
import { errorHandler } from "../../middleware";
import { HttpError } from "../../../utils/errors";

const mocks = vi.hoisted(() => ({
  backendPost: vi.fn(),
  backendPut: vi.fn(),
  validateApplicationPanelReferences: vi.fn(),
  readInitialEntryCandidates: vi.fn(),
}));

vi.mock("../../../utils/backend-client", async importOriginal => {
  const actual = await importOriginal<typeof import("../../../utils/backend-client")>();
  return {
    ...actual,
    backendPost: mocks.backendPost,
    backendPut: mocks.backendPut,
  };
});

vi.mock("../../../services/product-panels/current", () => ({
  validateApplicationPanelReferences: mocks.validateApplicationPanelReferences,
}));

vi.mock("../../../services/governance/policy-access", () => ({
  readInitialEntryCandidates: mocks.readInitialEntryCandidates,
}));

const entryUse = {
  id: "use-main",
  pageKey: "main",
  panelId: "panel-main",
  path: "/applications/app-orders/main",
  names: { en: "Orders" },
};

const updateBody = {
  entry: { path: "/applications/app-orders", renderer: "panels" as const },
  panelUses: [entryUse],
};

const createBody = {
  ...updateBody,
  declaration: {
    names: { en: "Orders App" },
    descriptions: { en: "Order tracking" },
    icon: "folder",
    groups: [],
  },
  initialOpenEntryIds: ["use-main"],
};

const baseReferences = {
  domainId: "dom-1",
  applicationId: "app-orders",
  uses: [{ id: "use-main", panelId: "panel-main" }],
  delivery: { panels: [], projections: [] },
};

const responseText = (payload: unknown) => ({
  text: JSON.stringify(payload),
  status: 200,
  statusText: "OK",
  headers: new Headers({ "content-type": "application/json" }),
});

describe("PUT /api/platform/applications/:id/panel-uses", () => {
  let server: Server;
  let baseUrl: string;

  beforeAll(async () => {
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "service-token-1");
    const { applicationsRouter } = await import("../applications");
    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, { domainId: "dom-1", userId: "user-1", token: "tok-1", apiKey: "", locale: "en" });
      next();
    });
    app.use("/api/platform/applications", applicationsRouter);
    app.use(errorHandler);
    server = app.listen(0, "127.0.0.1");
    await new Promise<void>(resolve => server.once("listening", resolve));
    baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  });

  afterAll(async () => {
    vi.unstubAllEnvs();
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(() => resolve()));
  });

  beforeEach(() => {
    vi.resetAllMocks();
    mocks.validateApplicationPanelReferences.mockResolvedValue(undefined);
    mocks.readInitialEntryCandidates.mockResolvedValue([]);
  });

  async function putPanelUses(id: string, body: unknown, query = "", headers: Record<string, string> = {}) {
    const res = await fetch(`${baseUrl}/api/platform/applications/${encodeURIComponent(id)}/panel-uses${query}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
    });
    return { status: res.status, body: await res.json() };
  }

  it("prepares, validates locally, collects initial entry candidates, and publishes on create=true", async () => {
    const initialOpenEntries = [{ entryId: "app-orders/use-main", roots: { panelIds: ["panel-main"], agentIds: [] } }];
    const references = { ...baseReferences, icon: "folder", initialOpenEntries };
    const candidates = [{
      entryId: "app-orders/use-main",
      objects: [{ kind: "PANEL", id: "panel-main", verb: "USE", fixed: false, scope: null, ownerId: "user-1", label: "Main panel" }],
    }];
    const publishedData = {
      applicationId: "app-orders",
      entry: updateBody.entry,
      panelUses: [entryUse],
      openingAccess: { granted: ["Main panel"], notGranted: [] },
    };

    mocks.backendPost.mockResolvedValueOnce(responseText({ success: true, data: { references } }));
    mocks.readInitialEntryCandidates.mockResolvedValueOnce(candidates);
    mocks.backendPut.mockResolvedValueOnce(responseText({ success: true, data: publishedData }));

    const res = await putPanelUses("app-orders", createBody, "?create=true", { "Accept-Language": "zh-CN" });

    expect(res.status).toBe(200);
    expect(res.body).toEqual({ success: true, data: publishedData });
    expect(mocks.backendPost).toHaveBeenCalledWith(
      "application-catalogue-prepare-source",
      expect.stringContaining("/internal/platform/applications/app-orders/source-publication?create=true"),
      createBody,
      expect.objectContaining({
        headers: expect.objectContaining({
          "X-Ontomato-Query-Service-Token": "service-token-1",
          tk: "tok-1",
          "Accept-Language": "zh-CN",
        }),
      }),
    );
    expect(mocks.validateApplicationPanelReferences).toHaveBeenCalledWith(
      expect.objectContaining({
        domainId: "dom-1",
        applicationId: "app-orders",
        registrant: expect.objectContaining({ token: "tok-1", locale: "zh-CN" }),
      }),
      "zh-CN",
    );
    expect(mocks.readInitialEntryCandidates).toHaveBeenCalledWith("dom-1", initialOpenEntries, "zh-CN");
    expect(mocks.backendPut).toHaveBeenCalledWith(
      "application-catalogue-publish-source",
      expect.stringContaining("/internal/platform/applications/app-orders/source-publication?create=true"),
      { registration: createBody, validation: { references, candidates } },
      expect.objectContaining({
        headers: expect.objectContaining({
          "X-Ontomato-Query-Service-Token": "service-token-1",
          tk: "tok-1",
        }),
      }),
    );
  });

  it("updates an existing application with create=false by default and skips candidate reads without initialOpenEntries", async () => {
    const publishedData = {
      applicationId: "app-orders",
      entry: updateBody.entry,
      panelUses: [entryUse],
      openingAccess: { granted: [], notGranted: [] },
    };
    mocks.backendPost.mockResolvedValueOnce(responseText({ success: true, data: { references: baseReferences } }));
    mocks.backendPut.mockResolvedValueOnce(responseText({ success: true, data: publishedData }));

    const res = await putPanelUses("app-orders", updateBody);

    expect(res.status).toBe(200);
    expect(res.body).toEqual({ success: true, data: publishedData });
    expect(mocks.readInitialEntryCandidates).not.toHaveBeenCalled();
    expect(mocks.backendPut).toHaveBeenCalledWith(
      "application-catalogue-publish-source",
      expect.stringContaining("/internal/platform/applications/app-orders/source-publication?create=false"),
      { registration: updateBody, validation: { references: baseReferences, candidates: [] } },
      expect.anything(),
    );
  });

  it("returns 409 with useId details when defaultAgent validation fails", async () => {
    mocks.backendPost.mockResolvedValueOnce(responseText({ success: true, data: { references: baseReferences } }));
    mocks.validateApplicationPanelReferences.mockRejectedValueOnce(
      new HttpError(409, "Default agent is disabled", "PAGE_DEFAULT_AGENT_UNAVAILABLE", { useId: "use-main" }),
    );

    const res = await putPanelUses("app-orders", updateBody);

    expect(res.status).toBe(409);
    expect(res.body).toMatchObject({
      error: { code: "PAGE_DEFAULT_AGENT_UNAVAILABLE", message: "Default agent is disabled" },
      details: { useId: "use-main" },
    });
    expect(mocks.backendPut).not.toHaveBeenCalled();
  });

  it("returns 403 when panel permission validation refuses the write", async () => {
    mocks.backendPost.mockResolvedValueOnce(responseText({ success: true, data: { references: baseReferences } }));
    mocks.validateApplicationPanelReferences.mockRejectedValueOnce(
      new HttpError(403, "Panel 'panel-main': You do not have permission", "OBJECT_FORBIDDEN", { panelId: "panel-main" }),
    );

    const res = await putPanelUses("app-orders", updateBody);

    expect(res.status).toBe(403);
    expect(res.body).toMatchObject({
      error: { code: "OBJECT_FORBIDDEN", message: "Panel 'panel-main': You do not have permission" },
      details: { panelId: "panel-main" },
    });
    expect(mocks.backendPut).not.toHaveBeenCalled();
  });

  it("rejects create=true payloads missing declaration or initialOpenEntryIds before calling Java", async () => {
    const res = await putPanelUses("app-orders", updateBody, "?create=true");

    expect(res.status).toBe(400);
    expect(res.body).toMatchObject({ error: { code: "INVALID_REQUEST" } });
    expect(mocks.backendPost).not.toHaveBeenCalled();
    expect(mocks.backendPut).not.toHaveBeenCalled();
  });

  it("rejects prepared references that target a different domain or application", async () => {
    mocks.backendPost.mockResolvedValueOnce(responseText({
      success: true,
      data: { references: { ...baseReferences, applicationId: "app-other" } },
    }));

    const res = await putPanelUses("app-orders", updateBody);

    expect(res.status).toBe(502);
    expect(res.body).toMatchObject({ error: { code: "APPLICATION_REGISTRATION_MISMATCH" } });
    expect(mocks.validateApplicationPanelReferences).not.toHaveBeenCalled();
    expect(mocks.backendPut).not.toHaveBeenCalled();
  });

  it("returns a PlatformErrorBody-aligned localized refusal with params when a referenced panel is missing", async () => {
    mocks.backendPost.mockResolvedValueOnce(responseText({ success: true, data: { references: baseReferences } }));
    mocks.validateApplicationPanelReferences.mockRejectedValueOnce(
      new HttpError(
        400,
        "面板「panel-missing」不存在或不是当前定义。",
        "INVALID_PANEL_REFERENCE",
        { panelId: "panel-missing" },
        { params: { panelId: "panel-missing" } },
      ),
    );

    const res = await putPanelUses("app-orders", updateBody, "", { "Accept-Language": "zh-CN" });

    expect(res.status).toBe(400);
    expect(parsePlatformErrorBody(res.body.error)).toMatchObject({
      code: "INVALID_PANEL_REFERENCE",
      message: "面板「panel-missing」不存在或不是当前定义。",
      params: { panelId: "panel-missing" },
    });
    expect(res.body.details).toEqual({ panelId: "panel-missing" });
    expect(mocks.backendPut).not.toHaveBeenCalled();
  });
});
