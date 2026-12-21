import fs from "node:fs/promises";
import http from "node:http";
import type { AddressInfo } from "node:net";
import os from "node:os";
import path from "node:path";
import express from "express";
import { afterAll, afterEach, beforeAll, expect, it, vi } from "vitest";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import skillsRouter from "@ontomato/workbench-server/api/routes/skills";
import { DomainSkillRegistryManager, skillRegistryManager } from "@ontomato/workbench-server/services/skills/registry-manager";

const realFetch = globalThis.fetch;
let server: http.Server;
let baseUrl: string;
let root: string;
let registry: DomainSkillRegistryManager;
const domainSkills = new Map<string, StoredProductRecord>();

beforeAll(async () => {
  root = await fs.mkdtemp(path.join(os.tmpdir(), "skills-auth-"));
  const exampleRecord: StoredProductRecord = {
    domainId: "domain-a",
    kind: "SKILL",
    id: "example",
    scope: "domain",
    ownerId: "user-a",
    name: "example",
    status: "ACTIVE",
    revision: 1,
    storageVersion: "1",
    definition: {
      files: [{ path: "SKILL.md", content: Buffer.from("---\nname: example\ndescription: Example\nmetadata:\n  author: user-a\n---\n", "utf8").toString("base64") }],
    },
    createdAt: "2026-12-11T00:00:00.000Z",
    updatedAt: "2026-12-11T00:00:00.000Z",
  };
  domainSkills.set(exampleRecord.id, exampleRecord);
  registry = new DomainSkillRegistryManager(path.join(root, "public"), {
    listDomainSkillIds: async (domainId) => domainId === "domain-a" ? [...domainSkills.keys()] : [],
    getDomainSkills: async (domainId, ids) => domainId === "domain-a"
      ? new Map(ids.flatMap(id => {
          const record = domainSkills.get(id);
          return record ? [[id, record] as const] : [];
        }))
      : new Map(),
    getRegisteredDomainSkillIds: async (domainId, ids) => domainId === "domain-a"
      ? ids.filter(id => domainSkills.has(id))
      : [],
  });
  const builtinPkg = path.join(root, "public", "zh", "ontoplato-analyst", "SKILL.md");
  await fs.mkdir(path.dirname(builtinPkg), { recursive: true });
  await fs.writeFile(builtinPkg, "---\nname: ontoplato-analyst\ndescription: Analyst\n---\n# OntoPlato 分析师\n");
  const app = express();
  app.use((req, _res, next) => {
    const useApiKey = req.header("x-test-credential") === "api-key";
    Object.assign(req, {
      userId: "user-a",
      domainId: "domain-a",
      token: useApiKey ? "" : "caller-token",
      apiKey: useApiKey ? "caller-api-key" : "",
      locale: "zh-CN",
    });
    next();
  });
  app.use("/api/skills", skillsRouter);
  server = await new Promise((resolve) => {
    const started = app.listen(0, "127.0.0.1", () => resolve(started));
  });
  baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

afterAll(async () => {
  await new Promise<void>((resolve) => server.close(() => resolve()));
  await fs.rm(root, { recursive: true, force: true });
});

it.each(["token", "api-key"])("uses the verified %s and domain for skill library read and change", async (kind) => {
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
  vi.spyOn(skillRegistryManager, "forDomain").mockImplementation(registry.forDomain.bind(registry));
  const requests: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: NonNullable<Parameters<typeof fetch>[1]>) => {
    expect(url).toMatch(/\/internal\/workbench-management\/require$/);
    const headers = new Headers(init.headers);
    expect(headers.get(kind === "token" ? "tk" : "x-api-key")).toBe(`caller-${kind}`);
    expect(headers.get("X-Ontomato-Query-Service-Token")).toBe("test-service-token");
    const decision = JSON.parse(String(init.body));
    requests.push(decision);
    return decision.operationId === workbenchManagement.skillLibraryRead.id
      ? new Response(null, { status: 204 })
      : Response.json({ code: "MANAGEMENT_FORBIDDEN", message: "Skill library change denied" }, { status: 403 });
  }));
  const headers = { "x-test-credential": kind };
  const list = await realFetch(`${baseUrl}/api/skills`, { headers });
  expect(list.status).toBe(200);
  const payload = await list.json();
  expect(payload.success).toBe(true);
  expect(payload.skills).toEqual(expect.arrayContaining([
    expect.objectContaining({ id: "example" }),
    expect.objectContaining({ id: "ontoplato-analyst" }),
  ]));
  const deletion = await realFetch(`${baseUrl}/api/skills/example`, { method: "DELETE", headers });
  expect(deletion.status).toBe(403);
  expect(await deletion.json()).toMatchObject({ success: false, error: { code: "MANAGEMENT_FORBIDDEN" } });
  expect(domainSkills.has("example")).toBe(true);
  expect(requests).toEqual([
    { domainId: "domain-a", operationId: workbenchManagement.skillLibraryRead.id },
    { domainId: "domain-a", operationId: workbenchManagement.skillLibraryChange.id },
  ]);
});
