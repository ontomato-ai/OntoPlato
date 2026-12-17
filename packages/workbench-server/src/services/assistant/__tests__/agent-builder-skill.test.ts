import { spawn } from "node:child_process";
import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { mkdtemp, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, expect, it } from "vitest";
import { workbenchServerResourceRoot } from "../../../content/resources";

const script = path.resolve(workbenchServerResourceRoot, "../../skills/en/ontoplato-agent-builder/scripts/page.mjs");
const agentId = "11111111-1111-4111-8111-111111111111";
const servers: Server[] = [];
afterEach(async () => {
  for (const server of servers.splice(0)) await new Promise<void>((resolve) => server.close(() => resolve()));
});

function run(args: string[], env: Record<string, string>, cwd: string) {
  return new Promise<{ code: number | null; stdout: string; stderr: string }>((resolve, reject) => {
    const child = spawn(process.execPath, [script, ...args], { cwd, env: { ONTOMATO_LANGUAGE: "en", ...env } });
    let stdout = "", stderr = "";
    child.stdout.on("data", (chunk) => { stdout += chunk; });
    child.stderr.on("data", (chunk) => { stderr += chunk; });
    child.on("error", reject);
    child.on("close", (code) => resolve({ code, stdout, stderr }));
  });
}

async function serve(handler: (url: string, body: unknown, response: ServerResponse, request: IncomingMessage) => void) {
  const server = createServer((request, response) => {
    let text = "";
    request.on("data", (chunk) => { text += chunk; });
    request.on("end", () => handler(request.url ?? "", text ? JSON.parse(text) : null, response, request));
  });
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("No listener");
  return `http://127.0.0.1:${address.port}`;
}

const form = { name: "Agent", description: "", icon: null, enabled: true, systemPrompt: "Prompt",
  modelSelection: { modelId: null }, skills: [], classNames: [], enabledMcpServiceIds: [], sortOrder: 0,
  executionUserId: "22222222-2222-4222-8222-222222222222" };

it("uses the run callback for requested platform writes without requiring live page tools", async () => {
  const seen: { method?: string; url: string; credential?: string | string[] }[] = [];
  const base = await serve((url, body, response, request) => {
    seen.push({ method: request.method, url, credential: request.headers["x-ontomato-callback-credential"] });
    response.end(JSON.stringify(body ?? form));
  });
  const cwd = await mkdtemp(path.join(os.tmpdir(), "agent-builder-skill-"));
  const env = { ONTOMATO_SKILL_SCENARIO: "platform", ONTOMATO_WORKBENCH_URL: base + "/business/workbench",
    ONTOMATO_EXECUTION_CALLBACK: "run-credential", ONTOMATO_RUN_ID: "run-id" };
  for (const args of [["create", JSON.stringify(form)], ["update", agentId, '{"starterPrompts":["Where do I start?"]}'], ["delete", agentId]]) {
    const result = await run(args, env, cwd);
    expect(result.code, result.stderr).toBe(0);
  }
  const url = "/business/workbench/api/assistant/agent-definitions";
  expect(seen).toEqual([
    { method: "POST", url, credential: "run-credential" },
    ...["GET", "PUT", "DELETE"].map(method => ({ method, url: `${url}/${agentId}`, credential: "run-credential" })),
  ]);
});

it("preserves omitted fields on a prompt edit without sending the visible subset of skills", async () => {
  const current = { ...form, id: agentId, classNames: ["Order"], modelSelection: { modelId: "provider/model" },
    skills: [{ namespace: { kind: "provider", provider: "platform" }, name: "ontoplato-query" }] };
  const seen: unknown[] = [];
  const base = await serve((_url, body, response, request) => {
    if (request.method === "PUT") seen.push(body);
    response.end(JSON.stringify(current));
  });
  const cwd = await mkdtemp(path.join(os.tmpdir(), "agent-builder-update-"));
  await writeFile(path.join(cwd, "form.json"), JSON.stringify({ systemPrompt: "A new prompt" }));
  const result = await run(["update", agentId, "@form.json"], { ONTOMATO_WORKBENCH_URL: base, ONTOMATO_TK: "session-token" }, cwd);
  expect(result.code, result.stderr).toBe(0);
  expect(seen).toEqual([{
    name: current.name, description: current.description, icon: current.icon, enabled: current.enabled,
    systemPrompt: "A new prompt", modelSelection: current.modelSelection, classNames: current.classNames, enabledMcpServiceIds: [],
  }]);
});

it("sends an explicit empty skills array as the whole selection", async () => {
  const seen: unknown[] = [];
  const base = await serve((_url, body, response, request) => {
    if (request.method === "PUT") seen.push(body);
    response.end(JSON.stringify(form));
  });
  const cwd = await mkdtemp(path.join(os.tmpdir(), "agent-builder-clear-"));
  await writeFile(path.join(cwd, "form.json"), JSON.stringify({ skills: [] }));
  const env = { ONTOMATO_WORKBENCH_URL: base, ONTOMATO_TK: "session-token" };
  expect((await run(["update", agentId, "@form.json"], env, cwd)).code).toBe(0);
  expect(seen).toEqual([expect.objectContaining({ skills: [] })]);
});

it("lists the users a governance administrator may choose, and reports when none may be set", async () => {
  const seen: string[] = [];
  const base = await serve((url, _body, response) => {
    seen.push(url);
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify({ canSetExecutionUser: false, users: [] }));
  });
  const cwd = await mkdtemp(path.join(os.tmpdir(), "agent-builder-execution-"));
  const env = { ONTOMATO_SKILL_SCENARIO: "platform", ONTOMATO_WORKBENCH_URL: base, ONTOMATO_ONTOLOGY_URL: base, ONTOMATO_TK: "session-token" };
  const result = await run(["execution-users", "ali"], env, cwd);
  expect(result.code).toBe(0);
  expect(JSON.parse(result.stdout)).toEqual({ canSetExecutionUser: false, users: [] });
  expect(seen).toEqual(["/platform/agent-execution/options?keyword=ali&pageNum=1&pageSize=100"]);
});

it.each([false, true])("lists both pages with the same credential for a callback base: %s", async (callback) => {
  const seen: { method?: string; url: string; headers: IncomingMessage["headers"] }[] = [];
  const agents = [
    { id: agentId, name: "First agent", description: "", icon: null, enabled: true },
    { id: "22222222-2222-4222-8222-222222222222", name: "Second agent", description: "", icon: null, enabled: false },
  ];
  const cursor = "opaque+next/&2";
  const base = await serve((url, _body, response, request) => {
    seen.push({ method: request.method, url, headers: request.headers });
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(seen.length === 1
      ? { agents: agents.slice(0, 1), nextCursor: cursor }
      : { agents: agents.slice(1), nextCursor: null }));
  });
  const cwd = await mkdtemp(path.join(os.tmpdir(), "agent-builder-callback-"));
  const prefix = callback ? "/api/assistant/executions/run-id/workbench" : "";
  const env = { ONTOMATO_SKILL_SCENARIO: "platform", ONTOMATO_EXECUTION_CALLBACK: "wbc1-run", ONTOMATO_RUN_ID: "run-id",
    ONTOMATO_WORKBENCH_URL: base + prefix, ...(!callback && { ONTOMATO_TK: "session-token" }) };
  const result = await run(["list"], env, cwd);
  expect(result.code).toBe(0);
  expect(JSON.parse(result.stdout)).toEqual({ agents });
  const listPath = prefix + "/api/assistant/agent-definitions";
  expect(seen.map(({ method, url }) => ({ method, url }))).toEqual([
    { method: "GET", url: listPath },
    { method: "GET", url: `${listPath}?${new URLSearchParams({ cursor })}` },
  ]);
  for (const { headers } of seen) {
    expect(headers["x-ontomato-callback-credential"]).toBe(callback ? "wbc1-run" : undefined);
    expect(headers["x-ontomato-run-id"]).toBe("run-id");
    expect(headers.tk).toBe(callback ? undefined : "session-token");
    expect(headers["x-api-key"]).toBeUndefined();
  }
});
