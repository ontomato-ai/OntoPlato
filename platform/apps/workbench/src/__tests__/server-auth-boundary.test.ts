import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import type { AddressInfo } from "node:net";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { PANEL_LIVE_READS_PATH, productPanelLiveReadFrameSchema, type ProductPanelLiveReadFrame } from "@ontomato/contracts/panel-host";
import { readSseData } from "@ontomato/contracts/sse";
import { installWorkbenchIdentity } from "@ontomato/workbench-server";
import { createWorkbenchApp } from "@ontomato/workbench-server/http/create-app";
import { DomainSkillRegistryManager, skillRegistryManager } from "@ontomato/workbench-server/core/skills/registry/manager";
import { skillManager } from "@ontomato/workbench-server/services/skills/skill-manager";
import * as observeQuery from "@ontomato/workbench-server/platform/diagnosis/observe/service-logs";
import { workbenchApplications } from "@ontomato/workbench-server/services/applications/builtins";
import { syncRuntimeDefaultResources } from "@ontomato/workbench-server/platform/runtime-defaults";
import { runtimeRoot } from "@ontomato/workbench-server/content/layout";
import { writeBundledAppSdkFixture } from "../../../../../ontomato/packages/workbench-server/src/__tests__/fixtures/bundled-app-sdk";
import { enterpriseIdentity } from "@enterprise/workbench-server/identity";

vi.mock("@ontomato/workbench-server/infrastructure/postgres", async () => {
  const [{ readFileSync }, { expandPanelAuthoringMember }, { panelAuthoringManifestSchema }, { appsSdkComponentCatalogEntrySchema },
    { SERVICE_LOG, platformObjectTypes }, { platformTypeTableEntrySchema }, { components }] = await Promise.all([
    import("node:fs"),
    import("@ontomato/contracts/panel-authoring-expansion"),
    import("@ontomato/contracts/panel-authoring"),
    import("@ontomato/contracts/apps-sdk"),
    import("@ontomato/contracts/platform-object-types"),
    import("@ontomato/contracts/platform-type-table"),
    import("../../../../../ontomato/packages/apps-sdk/src/catalogue"),
  ]);
  const resource = (name: string) => new URL(`../../../../../ontomato/packages/platform-admin/resources/builtin-panels/ops-live-logs/${name}`, import.meta.url);
  const registration = JSON.parse(readFileSync(resource("registration.json"), "utf8")) as {
    panels: [{ input: { name: string; description: string } }];
  };
  const source = JSON.parse(readFileSync(resource("panel.json"), "utf8"));
  const html = readFileSync(resource("panel.html"), "utf8");
  const moduleText = readFileSync(resource("panel.mjs"), "utf8");
  const { members: authored, ...manifest } = panelAuthoringManifestSchema.parse(source.manifest);
  const objectTypes = {
    [SERVICE_LOG]: platformTypeTableEntrySchema.parse(platformObjectTypes[SERVICE_LOG]),
  };
  const catalogue = components.filter(({ componentId }) => componentId === "ServiceLogColumn").map(component =>
    appsSdkComponentCatalogEntrySchema.parse({ ...component, ports: { props: [], events: [], slots: [] } }),
  );
  const createdAt = new Date("2026-11-29T00:00:00.000Z");
  const row = (id: string, definition: Record<string, unknown>) => ({
    id, domainId: null, ownerId: null, definition, revision: 1, createdAt, updatedAt: createdAt, storageVersion: "1",
  });
  const projections = new Map<string, Record<string, unknown>>();
  const members = Object.fromEntries(Object.entries(authored).map(([slot, definition]) => {
    if (!("component" in definition)) throw new Error(`Expected an authored projection for ${slot}`);
    const id = definition.id!;
    const { projection, placement } = expandPanelAuthoringMember(slot, definition, {
      state: manifest.state, typeTable: { objectTypes }, components: catalogue,
    });
    projections.set(id, {
      ...projection,
      visibility: "platform",
      name: slot,
      description: slot,
    });
    return [slot, { ...placement, target: { projectionId: id } }];
  }));
  const panelId = "builtin-product-ops-live-logs";
  const panel = row(panelId, {
    ...registration.panels[0].input,
    visibility: "platform",
    content: { html, module: moduleText, messages: source.content.messages },
    manifest: { ...manifest, members },
  });
  return {
    getPostgresPool: () => ({
      query: async (sql: string, params?: unknown[]) => {
        const ids = Array.isArray(params?.[0]) ? params[0] : [params?.[0]];
        if (sql.includes("builtin_product_projections")) {
          return { rows: [...projections.entries()].filter(([id]) => ids.includes(id)).map(([id, source]) => row(id, source)) };
        }
        if (sql.includes("builtin_product_panels")) {
          return { rows: ids.includes(panelId) ? [panel] : [] };
        }
        return { rows: [] };
      },
    }),
    qualifiedTable: (name: string) => name,
    getSchemaName: () => "test",
    initializePostgres: async () => {},
    closePostgres: async () => {},
  };
});

installWorkbenchIdentity(enterpriseIdentity);
const app = createWorkbenchApp();

const realFetch = globalThis.fetch;
// A standard package: the type and category in the resource address are the historical shape of saved HTML, not
// something the package declares.
let server: http.Server;
let baseUrl: string;
let skillsRoot: string;
let fetchMock = vi.fn(async (..._args: unknown[]) => verifiedUser());

function verifiedUser() {
  return Response.json({
    success: true,
    data: { id: "trusted-user", userName: "Trusted User", roles: ["admin"], domainId: "domain-a" },
  });
}

beforeEach(() => {
  fetchMock = vi.fn(async (..._args: unknown[]) => verifiedUser());
  vi.stubGlobal("fetch", fetchMock);
});

function mockResourceRegistry() {
  const fixture = new DomainSkillRegistryManager(path.join(skillsRoot, "public"), path.join(skillsRoot, "domains"));
  return vi.spyOn(skillRegistryManager, "forDomain").mockImplementation((...args: Parameters<typeof fixture.forDomain>) => fixture.forDomain(...args));
}

function getResource(pathAndQuery: string) {
  return realFetch(`${baseUrl}/api/skills/resources/executable/visualization/custom-runtime/${pathAndQuery}`);
}

const operationsApplication = workbenchApplications.find(application => application.id === "operations");
const liveLogUse = operationsApplication?.declaration.panelUses?.find(use => use.id === "ops-live-logs");
if (!operationsApplication || !liveLogUse) throw new Error("The operations live-log entry is not registered");

beforeAll(async () => {
  // 与 startWorkbench 相同：服务前先把默认资源同步到运行目录（/api/echart 从这里读）。
  await syncRuntimeDefaultResources();
  await writeBundledAppSdkFixture(runtimeRoot());
  skillsRoot = fs.mkdtempSync(path.join(os.tmpdir(), "data-agent-skills-"));
  const packageRoot = path.join(skillsRoot, "public", "custom-runtime");
  fs.mkdirSync(packageRoot, { recursive: true });
  fs.writeFileSync(path.join(packageRoot, "SKILL.md"), "---\nname: custom-runtime\ndescription: Custom runtime\n---\n");
  fs.writeFileSync(path.join(packageRoot, "custom-runtime.js"), "loaded");
  server = await new Promise((resolve) => {
    const started = app.listen(0, "127.0.0.1", () => resolve(started));
  });
  baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterEach(() => void vi.restoreAllMocks());
afterEach(() => void vi.unstubAllGlobals());
afterEach(() => void vi.unstubAllEnvs());

afterAll(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
  fs.rmSync(skillsRoot, { recursive: true, force: true });
});

describe("server authentication boundary", () => {
  it("does not expose the unified Praxis route without product authentication", async () => {
    const response = await realFetch(`${baseUrl}/api/praxis/runs`);
    expect(response.status).toBe(401);
  });

  it("separates operations reads and changes, including diagnostic evidence", async () => {
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "operations-workbench-fixture");
    const page = { service: "workbench", window: { from: "2026-10-28T00:00:00.000Z", to: "2026-10-29T00:00:00.000Z" }, records: [], nextCursor: null, storage: { mode: "best-effort" as const, retentionDays: 7 } };
    vi.spyOn(observeQuery, "queryWorkbenchServiceLogs").mockResolvedValue(page);
    const permissions = new Set<string>();
    const requested: string[] = [];
    fetchMock.mockImplementation(async (url, init) => {
      const endpoint = new URL(String(url)).pathname;
      if (endpoint === "/maintenance/getserviceinfo") return Response.json({ backend: { service: { status: "ok" } } });
      if (endpoint === "/sso/verify") return verifiedUser();
      const request = init as NonNullable<Parameters<typeof fetch>[1]>;
      if (endpoint === "/internal/workbench-panel-reads") {
        const payload = JSON.parse(String(request.body)) as { kind?: string; entries?: unknown[]; reads?: unknown[] };
        const viewer = { userId: "trusted-user", domainId: "domain-a", userName: "Trusted User" };
        if (payload.kind === "locate") {
          return Response.json({
            viewer,
            entries: (payload.entries ?? []).map(() => ({
              kind: "ready",
              entry: {
                applicationId: "operations",
                framePanelId: operationsApplication.framePanelId,
                use: liveLogUse,
              },
            })),
          });
        }
        if (payload.kind === "read") {
          return Response.json({ viewer, results: (payload.reads ?? []).map(() => ({ status: "ready" })) });
        }
      }
      expect(endpoint).toBe("/internal/workbench-management/require");
      const headers = new Headers(request.headers);
      expect(headers.get("X-Ontomato-Query-Service-Token")).toBe("operations-workbench-fixture");
      expect(headers.get("tk")).toBe("valid-token");
      const { operationId, domainId } = JSON.parse(String(request.body));
      expect(domainId).toBe("domain-a");
      requested.push(operationId);
      return permissions.has(operationId) ? new Response(null, { status: 204 })
        : Response.json({ message: "Operation denied" }, { status: 403 });
    });
    function observe(endpoint: string, method = "GET", body?: object) {
      return realFetch(`${baseUrl}/api/observe${endpoint}`, {
        method, headers: { tk: "valid-token", "Content-Type": "application/json" },
        ...(body && { body: JSON.stringify(body) }),
      });
    }

    for (const endpoint of ["/logs", "/runtime-logs", "/turns", "/autotest/runs", "/agent/knowledge"]) {
      expect((await observe(endpoint)).status).toBe(403);
    }

    expect((await observe("/evidence/health")).status).toBe(403);
    expect(requested.at(-1)).toBe(workbenchManagement.opsEvidenceRead.id);
    expect((await observe("/evidence/runtime/workbench/sessions/00000000-0000-4000-8000-000000000001")).status).toBe(403);
    expect(requested.at(-1)).toBe(workbenchManagement.opsEvidenceRuntimeRead.id);
    expect((await observe("/evidence/knowledge")).status).toBe(403);
    expect(requested.at(-1)).toBe(workbenchManagement.opsKnowledgeRead.id);

    permissions.add(workbenchManagement.opsEvidenceRead.id);
    const health = await observe("/evidence/health");
    expect(health.status).toBe(200);
    expect(await health.json()).toEqual({ backend: { service: { status: "ok" } } });

    permissions.add(workbenchManagement.opsEvidenceLogsRead.id);
    const logQuery = new URLSearchParams(page.window);
    expect((await observe(`/evidence/logs/workbench?${logQuery}`)).status).toBe(200);
    expect(requested.at(-1)).toBe(workbenchManagement.opsEvidenceLogsRead.id);
    // The retired private live-log SSE stays absent; the registered panel read is the live entry now.
    expect((await observe("/live-logs")).status).toBe(404);
    const beforeLiveRead = requested.length;
    const liveController = new AbortController();
    const live = await realFetch(`${baseUrl}/api${PANEL_LIVE_READS_PATH}`, {
      method: "POST",
      headers: { tk: "valid-token", "Content-Type": "application/json", accept: "text/event-stream" },
      body: JSON.stringify({ reads: [{
        source: { kind: "registered", applicationId: "operations", useId: liveLogUse.id },
        memberPath: [{ member: "workbenchLogs" }],
        dataName: "lines",
        inputs: {},
        runtimeParams: { source: "workbench" },
      }] }),
      signal: liveController.signal,
    });
    expect(live.status).toBe(200);
    let liveFrame: ProductPanelLiveReadFrame | undefined;
    const liveStreamDone = readSseData(live, data => {
      if (data && typeof data === "object" && (data as { ok?: unknown }).ok === true) return false;
      const frame = productPanelLiveReadFrameSchema.parse(data);
      if (frame.kind === "heartbeat") return false;
      liveFrame = frame;
      return true;
    }, () => !liveController.signal.aborted);
    expect(await liveStreamDone).toBe(true);
    liveController.abort();
    expect(liveFrame).toMatchObject({
      kind: "status",
      index: 0,
      response: { status: "forbidden", reason: "Operation denied" },
    });
    expect(requested.slice(beforeLiveRead)).toEqual([workbenchManagement.opsLogsRead.id]);
    permissions.add(workbenchManagement.opsEvidenceRuntimeRead.id);
    expect((await observe("/turns")).status).toBe(403);
    expect(requested.at(-1)).toBe(workbenchManagement.opsTurnEvidenceRead.id);

    permissions.add(workbenchManagement.opsLogsRead.id);
    expect((await observe("/logs")).status).toBe(200);
    expect((await observe("/parse", "POST", {})).status).toBe(400);
    expect((await observe("/log-source-config", "PUT", {})).status).toBe(403);

    const writes = [
      ["/diagnoses", "POST", {}, workbenchManagement.opsDiagnosisCreate],
      ["/evidence/query", "POST", {}, workbenchManagement.opsDslExecute],
      ["/turns", "POST", { force: true }, workbenchManagement.opsTurnEvidenceRefresh],
      ["/autotest/case-sets", "POST", { name: "empty" }, workbenchManagement.opsCaseSetsCreate],
      ["/autotest/case-sets", "POST", { name: "import", cases: [19] }, workbenchManagement.opsCaseSetsImport],
      ["/autotest/runs/nonexistent/stop", "POST", {}, workbenchManagement.opsRunsStop],
      ["/retention/autotest-run/nonexistent", "PUT", { kept: true }, workbenchManagement.opsRunsRetention],
    ] as const;
    for (const [endpoint, method, body, operation] of writes) {
      expect((await observe(endpoint, method, body)).status).toBe(403);
      expect(requested.at(-1)).toBe(operation.id);
    }

    const beforeInvalid = requested.length;
    expect((await observe("/turns", "POST", { force: 19 })).status).toBe(400);
    expect((await observe("/retention/19/nonexistent", "PUT", { kept: true })).status).toBe(400);
    expect((await observe("/evidence/unknown")).status).toBe(404);
    expect(requested).toHaveLength(beforeInvalid);
  });

  it.each([401, 503])(
    "preserves HTTP auth responses after DataRAG %s with policy retries",
    async (status) => {
      const detail = JSON.stringify({ message: "上游认证错误正文".repeat(40) });
      fetchMock.mockImplementation(
        async () =>
          new Response(detail, {
            status,
            headers: { "Content-Type": "application/problem+json; charset=utf-8" },
          })
      );
      const response = await realFetch(`${baseUrl}/api/skills`, {
        headers: { tk: "rejected-credential" },
      });
      expect(response.status).toBe(status === 401 ? 401 : 502);
      expect(await response.json()).toMatchObject({
        success: false,
        code: status === 401 ? "AUTH_INVALID" : "AUTH_UPSTREAM_UNAVAILABLE",
      });
      // 凭据无效不重试；上游暂时不可用按策略重试。
      if (status === 401) expect(fetchMock).toHaveBeenCalledTimes(1);
      else expect(fetchMock.mock.calls.length).toBeGreaterThan(1);
    },
    15_000
  );

  it("keeps public/auth routes independent and scopes protected routes by trusted identity", async () => {
    expect((await realFetch(`${baseUrl}/api/health`)).status).toBe(200);
    expect(fetchMock).not.toHaveBeenCalled();

    const echart = await realFetch(`${baseUrl}/api/echart/echarts.min.js`, { method: "HEAD" });
    expect(echart.status).toBe(200);
    expect(fetchMock).not.toHaveBeenCalled();

    vi.spyOn(skillManager, "getAllSkills").mockImplementation(async (domainId) => ({ skills: [{
      id: `skill-${domainId}`,
      skill: { namespace: { kind: "domain", domainId }, name: `skill-${domainId}` },
      title: `skill-${domainId}`,
      description: "Fixture skill",
      isPublic: false,
      path: `/fixture/${domainId}/skill`,
      writeRestriction: null,
    }] }));
    const response = await realFetch(`${baseUrl}/api/skills?domainId=forged&userId=forged`, {
      headers: { tk: "valid-token", "x-domain-id": "forged", "x-user-id": "forged" },
    });
    expect(response.status).toBe(200);
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(await response.json()).toMatchObject({ skills: [{ id: "skill-domain-a" }] });
  });

  it.each([
    ["tk", "tk=valid-token&domainId=forged", /\/sso\/verify$/, "valid-token"],
    ["API key", "apiKey=valid-api-key", /\/sso\/verifyByApiKey$/, "valid-api-key"],
  ])(
    "serves domain resources after query %s verification",
    async (kind, query, endpoint, key) => {
      const forDomain = mockResourceRegistry();
      const response = await getResource(`custom-runtime.js?${query}`);

      expect(response.status).toBe(200);
      expect(await response.text()).toBe("loaded");
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringMatching(endpoint),
        expect.objectContaining({ body: JSON.stringify({ tk: key }) })
      );
      expect(forDomain).toHaveBeenCalledWith("domain-a", expect.any(Array));
    }
  );

  it("returns a missing resource once and rejects a request without credentials", async () => {
    mockResourceRegistry();
    const response = await getResource("missing.js?tk=valid-token");
    expect(response.status).toBe(404);

    const unauthorized = await getResource("custom-runtime.js?domainId=forged");
    expect(unauthorized.status).toBe(401);
  });
});
