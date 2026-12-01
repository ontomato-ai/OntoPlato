import express from "express";
import { createServer, type Server } from "node:http";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { scheduleApplicationsRouter } from "@ontomato/workbench-server/api/routes/schedule-applications";
import { installWorkbenchIdentity } from "@ontomato/workbench-server/identity/installed";
import { readTriggerApplications } from "@ontomato/workbench-server/services/scheduling/applications";
import { platformScheduleErrorSchema, platformScheduleFormSchema } from "@ontomato/contracts/platform-schedules";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { enterpriseIdentity } from "../identity";

// 隔离智能体服务、数据库与用例集存储，保留实际调度路由和授权调用。
vi.mock("@ontomato/workbench-server/services/assistant/scheduling", () => ({ assistantScheduleApplication: { id: "agents" } }));
vi.mock("@ontomato/workbench-server/services/assistant/service", () => ({ assistantService: {} }));
vi.mock("@ontomato/workbench-server/services/assistant/store", () => ({ assistantStore: { opsDiagnosis: async () => undefined } }));
vi.mock("@ontomato/workbench-server/platform/diagnosis/autotest/cases/repository", () => ({
  listCaseSets: () => [{ id: "case-set", name: "用例集", caseCount: 1 }],
}));

const requestFetch = globalThis.fetch;
const serviceToken = "synthetic-platform-token";
const loginToken = "synthetic-limited-login";
const domainId = "domain-a";
const formInput = { values: { operation: "autotest" }, changedField: null, taskId: null, timeZone: "UTC" };
const readCaseSets = workbenchManagement.opsCaseSetsRead.id;
const startRuns = workbenchManagement.opsRunsStart.id;
const readInspection = workbenchManagement.opsInspectionRead.id;
const startInspection = workbenchManagement.opsInspectionStart.id;
let server: Server;
let base: string;

beforeEach(async () => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", serviceToken);
  installWorkbenchIdentity(enterpriseIdentity);
  const app = express();
  app.use(express.json());
  app.use((req, _res, next) => {
    Object.assign(req, { userId: "limited", domainId, token: loginToken, apiKey: "", locale: "zh-CN" });
    next();
  });
  app.use("/api/platform/schedule-applications", scheduleApplicationsRouter);
  server = createServer(app);
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("No address");
  base = `http://127.0.0.1:${address.port}/api/platform/schedule-applications/operations`;
});

afterEach(async () => {
  await new Promise<void>(resolve => server.close(() => resolve()));
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

function request(path: string, body: object) {
  return requestFetch(base + path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": serviceToken },
    body: JSON.stringify(body),
  });
}

const readDirectory = () => readTriggerApplications({
  owner: { domainId, userId: "limited" }, credentials: { token: loginToken, locale: "zh-CN" },
});

const managementDenied = (message: string) => Response.json({ message }, { status: 403 });
const managementAllowed = () => new Response(null, { status: 204 });

function mockAuthorization(management: (operationId: string) => Response | Promise<Response>) {
  const managementRequests: unknown[] = [];
  const fetch = vi.fn(async (url: string, init: NonNullable<Parameters<typeof globalThis.fetch>[1]>) => {
    const { pathname, searchParams } = new URL(url);
    const headers = new Headers(init.headers);
    if (pathname === "/platform/applications") {
      expect(searchParams.get("purpose")).toBe("schedules");
      expect(headers.get("tk")).toBe(loginToken);
      return Response.json({ success: true, data: [{
        id: "operations", kind: "native", names: { en: "Operations" }, descriptions: {},
        rail: "apps", category: "business", sort: 0, icon: "apps", entryAvailable: true,
        entry: { path: "/ops", entryKey: "ops" }, scheduleAdapter: "workbench:operations", releaseId: null,
      }] });
    }
    expect(pathname).toBe("/internal/workbench-management/require");
    const body = JSON.parse(String(init.body));
    managementRequests.push({
      method: init.method,
      body,
      serviceToken: headers.get("X-Ontomato-Query-Service-Token"),
      loginToken: headers.get("tk"),
    });
    return management(body.operationId);
  });
  vi.stubGlobal("fetch", fetch);
  return managementRequests;
}

const decisionRequest = (operationId: string) => ({ method: "POST", body: { domainId, operationId }, serviceToken, loginToken });

it("reports a management denial when neither inspection nor autotest can be read", async () => {
  const denial = "没有读取自动测试用例集的权限";
  const decisions = mockAuthorization(operationId => managementDenied(
    operationId === readInspection ? "没有读取巡检的权限" : denial,
  ));

  await expect(readDirectory()).resolves.toMatchObject({ applications: [{ available: false, unavailableReason: denial }] });

  const form = await request("/form", formInput);
  expect(form.status).toBe(403);
  expect(platformScheduleErrorSchema.parse(await form.json()).error).toMatchObject({ code: "PERMISSION_DENIED", message: denial });
  expect(decisions.slice(0, -1)).toHaveLength(2);
  expect(decisions.slice(0, -1)).toEqual(expect.arrayContaining([
    decisionRequest(readInspection), decisionRequest(readCaseSets),
  ]));
  expect(decisions.at(-1)).toEqual(decisionRequest(readCaseSets));
});

it.each([
  ["network error", () => { throw new Error("connection refused"); }],
  ["service error", () => new Response(null, { status: 503 })],
  ["service credential refusal", () => Response.json({ error: { code: "WORKBENCH_SERVICE_REQUIRED", message: "未通过工作台服务校验" } }, { status: 403 })],
] as const)("propagates a management %s from the directory and direct form request", async (_name, management) => {
  const decisions = mockAuthorization(operationId => operationId === readInspection
    ? managementDenied("没有读取巡检的权限")
    : management());
  await expect(readDirectory()).rejects.toMatchObject({ status: 502 });

  const form = await request("/form", formInput);
  expect(form.status).toBe(503);
  expect(platformScheduleErrorSchema.parse(await form.json()).error.code).toBe("DEPENDENCY_UNAVAILABLE");
  expect(decisions).toContainEqual(decisionRequest(readCaseSets));
});

it("allows inspection discovery and form access with read permission while denying start", async () => {
  const denial = "没有启动巡检的权限";
  const decisions = mockAuthorization(operationId => operationId === readInspection
    ? managementAllowed()
    : managementDenied(operationId === startInspection ? denial : "没有自动测试权限"));
  await expect(readDirectory()).resolves.toMatchObject({ applications: [{ available: true, unavailableReason: null }] });

  decisions.length = 0;
  const values = { operation: "inspection", instruction: "检查服务状态" };
  const response = await request("/form", { ...formInput, values });
  expect(response.status).toBe(200);
  const form = platformScheduleFormSchema.parse(await response.json());
  expect(form.values).toEqual(values);
  expect(decisions).toEqual([decisionRequest(readInspection)]);

  const validation = await request("/validate", { content: form.values, formRevision: form.formRevision, timeZone: "UTC" });
  expect(validation.status).toBe(403);
  expect(platformScheduleErrorSchema.parse(await validation.json()).error).toMatchObject({ code: "PERMISSION_DENIED", message: denial });
  expect(decisions).toEqual([decisionRequest(readInspection), decisionRequest(startInspection)]);
});

it("keeps autotest usable without waiting for inspection authorization", async () => {
  const denial = "没有启动自动测试的权限";
  let finishInspection!: (response: Response) => void;
  const pendingInspection = new Promise<Response>(resolve => { finishInspection = resolve; });
  const decisions = mockAuthorization(operationId => {
    if (operationId === readInspection) return pendingInspection;
    return operationId === readCaseSets ? managementAllowed() : managementDenied(denial);
  });

  await expect(readDirectory().finally(() => finishInspection(managementDenied("没有读取巡检的权限"))))
    .resolves.toMatchObject({ applications: [{ available: true, unavailableReason: null }] });
  expect(decisions).toContainEqual(decisionRequest(readInspection));
  decisions.length = 0;
  const values = { operation: "autotest", caseSetId: "case-set" };
  const response = await request("/form", { ...formInput, values });
  expect(response.status).toBe(200);
  const form = platformScheduleFormSchema.parse(await response.json());
  expect(form).toMatchObject({ values, submittable: true });
  expect(form.fields.map(field => field.key)).toEqual(["operation", "caseSetId"]);

  const validation = await request("/validate", { content: form.values, formRevision: form.formRevision, timeZone: "UTC" });
  expect(validation.status).toBe(403);
  expect(platformScheduleErrorSchema.parse(await validation.json()).error).toMatchObject({ code: "PERMISSION_DENIED", message: denial });
  expect(decisions).toEqual([
    decisionRequest(readCaseSets),
    decisionRequest(startRuns),
  ]);
});
