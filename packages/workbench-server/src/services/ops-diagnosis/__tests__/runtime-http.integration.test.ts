import { agentObjectDecisions } from "../../../__tests__/fixtures/agent-object-decisions";
import { openBrowserEventConnection } from "../../../__tests__/fixtures/browser-events";
import { createFakeJavaProductStorage } from "../../../__tests__/fixtures/java-product-storage";
import { removeWorkerFiles } from "../../../../../agent-runtime/src/worker";
import { beforeAll, afterAll, describe, expect, it, vi } from "vitest";
import { createServer, type Server } from "node:http";
import { spawn, type ChildProcess } from "node:child_process";
import { createRequire } from "node:module";
import { randomUUID } from "node:crypto";
import { mkdtemp } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import express from "express";
import pg from "pg";
import { JAVA_PRODUCT_STORAGE_PATHS, productStorageInitializePresetAgentsRequestSchema } from "@ontomato/contracts/java-product-storage";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { agentCallerAdmissionSchema, agentCallerResolveSchema } from "@ontomato/contracts/agent-channel";
import { agentHostSessionRunFrameSchema, agentHostRunSnapshotSchema } from "@ontomato/contracts/agent-host";
import { Client } from "@modelcontextprotocol/sdk/client/index.js";
import { StreamableHTTPClientTransport } from "@modelcontextprotocol/sdk/client/streamableHttp.js";
import { OPS_DIAGNOSIS } from "../definition";
const database = process.env.RUNTIME_TEST_DATABASE_URL;
const repo = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../../../..");
const tsx = createRequire(path.join(repo, "packages/contracts/package.json")).resolve("tsx");
const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));
const queryServiceToken = "ops-query-fixture";
const evidenceOperations = new Set<string>([
  workbenchManagement.opsEvidenceRead.id,
  workbenchManagement.opsEvidenceRuntimeRead.id,
  workbenchManagement.opsEvidenceLogsRead.id,
  workbenchManagement.opsKnowledgeRead.id,
  workbenchManagement.opsDslExecute.id,
]);

// Needs PostgreSQL and spawns the real host and runtime processes.
if (!database)
  throw new Error("Set RUNTIME_TEST_DATABASE_URL to a disposable PostgreSQL database");
describe("diagnosis through real host/runtime/PG/skill processes", () => {
  let model: Server, host: ChildProcess, root: string, hostUrl = "", runtimeUrl = "", modelUrl = "";
  let diagnosisAgentA = "", regularAgentA = "";
  const schema = `ops_${randomUUID().replaceAll("-", "")}`, children: ChildProcess[] = [];
  const callers = new Map<string, { userId: string; domainId: string }>();
  const approvedManagement = new Set<string>();
  const pool = new pg.Pool({ connectionString: database });
  let logs = "", modelCalls = 0;
  let revokeDiagnosisUse = false;
  let blockNextReadOnlyRestore: (() => void) | undefined;
  async function freePort() { const s = createServer(); await new Promise<void>((r) => s.listen(0, "127.0.0.1", r)); const port = (s.address() as { port: number }).port; await new Promise<void>((r) => s.close(() => r())); return port; }
  async function launch(kind: "host" | "runtime") {
    const port = Number(new URL(kind === "host" ? hostUrl : runtimeUrl).port);
    const child = spawn(process.execPath, ["--import", tsx, kind === "runtime" ? path.join(repo, "apps/agent-runtime/src/__tests__/fixtures/runtime-process.ts") : path.join(repo, "packages/workbench-server/src/services/ops-diagnosis/__tests__/host-process.ts")], {
      cwd: repo, env: { ...process.env, NODE_ENV: "test", HTTP_PROXY: "", HTTPS_PROXY: "", ALL_PROXY: "", NO_PROXY: "127.0.0.1,localhost",
        DATABASE_URL: database, PG_SCHEMA: schema, OPS_TEST_ROOT: path.join(root, "host"), PORT: String(port), DATA_QUERY_BASE_URL: modelUrl, DATA_QUERY_API_KEY: "",
        OBSERVE_TRACE_WORKSPACE_ROOT: path.join(root, "traces"), AGENT_RUNTIME_DATABASE_URL: database, AGENT_RUNTIME_SCHEMA: schema + "_runtime", AGENT_RUNTIME_ROOT: path.join(root, "runtime"),
        ONTOMATO_MODEL_RUNTIME_TOKEN: "fixture-runtime-token", AGENT_RUNTIME_PORT: String(port),
        // The runtime owns conversation model settings: a complete LLM_* seed is the first
        // model library and assigns every role, which is what this fixture needs.
        LLM_BASE_URL: modelUrl + "/v1", LLM_API_KEY: "fixture-key", LLM_MODEL: "deepseek-chat",
        AGENT_RUNTIME_HOSTS: JSON.stringify([{ id: "workbench", token: "ops-runtime-fixture", providers: ["platform"], publishProviders: ["platform"] }]),
        ONTOMATO_QUERY_SERVICE_TOKEN: queryServiceToken,
        AGENT_CHANNEL_PROVIDERS: JSON.stringify([{ id: "workbench", hostId: "workbench", url: hostUrl + "/internal/agent-channel", token: queryServiceToken }]),
        AGENT_RUNTIME_URL: runtimeUrl, AGENT_RUNTIME_SERVICE_TOKEN: "ops-runtime-fixture", AGENT_RUNTIME_CALLBACK_URL: hostUrl,
      }, stdio: ["ignore", "pipe", "pipe"],
    });
    children.push(child);
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error(logs.slice(-8000))), 20000);
      child.stderr!.on("data", (x) => logs += x);
      child.stdout!.on("data", (x) => { logs += x; if (String(x).includes(kind === "host" ? "OPS_TEST_READY" : "Agent runtime listening on")) { clearTimeout(timer); resolve(); } });
      child.once("exit", (code) => { clearTimeout(timer); reject(new Error(`Exited ${code}: ${logs.slice(-8000)}`)); });
    });
    return child;
  }
  async function stop(child: ChildProcess, signal: "SIGTERM" | "SIGKILL" = "SIGTERM") {
    if (child.exitCode !== null || child.signalCode !== null) return;
    await new Promise<void>((resolve) => { child.once("exit", () => resolve()); child.kill(signal); });
  }
  async function api(route: string, body?: unknown, token = "alice:a", key?: string, method = body === undefined ? "GET" : "POST") {
    const response = await fetch(hostUrl + route, { method, headers: { tk: token, "Content-Type": "application/json", ...(key ? { "Idempotency-Key": key } : {}) }, body: body === undefined ? undefined : JSON.stringify(body) });
    const text = await response.text(); let value: any; try { value = text ? JSON.parse(text) : null; } catch { value = text; }
    return { status: response.status, body: value };
  }
  async function stopped(session: string, run: string) {
    for (let i = 0; i < 150; i++) { const value = await api(`/api/assistant/sessions/${session}/runs/${run}`); if (value.body.run?.status === "stopped") return agentHostRunSnapshotSchema.parse(value.body); await pause(100); }
    throw new Error(logs.slice(-6000));
  }
  /** The real host stream: the first two frames arrive before any test work, later ones on demand. */
  async function lifecycleStream(token: string) {
    const connection = await openBrowserEventConnection(hostUrl, { tk: token });
    const { registration, reader } = await connection.subscribe(hostUrl + "/api/assistant/sessions/run-events");
    if (!registration.ok) throw new Error(`run-events ${registration.status}: ${await registration.text()}`);
    const frames: any[] = [], waiters: Array<(frame: any) => void> = [];
    const ended = (async () => {
      for (let part = await reader.read(); !part.done; part = await reader.read()) {
        const frame = agentHostSessionRunFrameSchema.parse(part.value);
        const waiter = waiters.shift();
        if (waiter) waiter(frame); else frames.push(frame);
      }
    })();
    return {
      next: () => {
        const frame = frames.shift();
        if (frame) return Promise.resolve(frame);
        return new Promise<any>((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error("run-events frame timeout")), 5000);
          waiters.push((value) => { clearTimeout(timer); resolve(value); });
        });
      },
      close: () => { connection.close(); void reader.cancel(); void ended; },
    };
  }
  beforeAll(async () => {
    root = await mkdtemp(path.join(os.tmpdir(), "ops-diagnosis-test-"));
    const publishedAgents = new Map<string, string[]>();
    const fakeStorage = createFakeJavaProductStorage();
    const seedDomainPresets = (domainId: string) => {
      const existing = fakeStorage.list({ domainId, kind: "AGENT" });
      const presets = [
        {
          kind: "regular",
          name: "Assistant",
          description: "Ask questions about your data",
          icon: null,
          skills: [],
          sortOrder: 0,
          applicationId: "agents",
        },
        {
          kind: OPS_DIAGNOSIS.kind,
          name: OPS_DIAGNOSIS.name,
          description: OPS_DIAGNOSIS.description,
          icon: OPS_DIAGNOSIS.icon,
          skills: OPS_DIAGNOSIS.skills,
          sortOrder: 4,
          applicationId: OPS_DIAGNOSIS.applicationId,
        },
      ];
      let insertedCount = 0;
      const ids = new Set(publishedAgents.get(domainId) ?? []);
      for (const preset of presets) {
        const current = existing.find(record => record.definition?.kind === preset.kind);
        if (current) {
          ids.add(current.id);
          continue;
        }
        const id = randomUUID();
        fakeStorage.seed({
          domainId,
          kind: "AGENT",
          id,
          ownerId: null,
          name: preset.name,
          status: "ACTIVE",
          definition: {
            kind: preset.kind,
            name: preset.name,
            description: preset.description,
            icon: preset.icon,
            enabled: true,
            systemPrompt: null,
            engine: "pi",
            modelSelection: { modelId: null },
            skills: preset.skills,
            classNames: [],
            enabledMcpServiceIds: [],
            delegationTargets: [],
            sortOrder: preset.sortOrder,
            applicationId: preset.applicationId,
            executionUserId: null,
            modelReferenceMigrated: true,
          },
        });
        ids.add(id);
        insertedCount += 1;
      }
      publishedAgents.set(domainId, [...ids]);
      return insertedCount;
    };

    const modelApp = express();
    modelApp.use(express.json());
    modelApp.post(JAVA_PRODUCT_STORAGE_PATHS.initializePresetAgents, (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      const parsed = productStorageInitializePresetAgentsRequestSchema.safeParse(req.body ?? {});
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const requestedDomains = parsed.data.domainIds ?? ["a", "b"];
      let insertedCount = 0;
      for (const domainId of requestedDomains) insertedCount += seedDomainPresets(domainId);
      res.json({ domainsProcessed: requestedDomains.length, insertedCount, updatedCount: 0 });
    });
    fakeStorage.mount(modelApp, { token: queryServiceToken });

    modelApp.post("/sso/verify", (req, res) => {
      const { tk } = req.body as { tk?: string };
      const [userId, domainId] = String(tk || "").split(":");
      if (!["alice", "bob", "denied"].includes(userId) || !["a", "b"].includes(domainId)) {
        res.status(401).json({ success: false, error: "Authentication required" });
        return;
      }
      res.json({ success: true, data: { id: userId, userName: userId, domainId, roles: [] } });
    });
    modelApp.post("/internal/workbench-management/require", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "WORKBENCH_SERVICE_REQUIRED", message: "Platform service authorization required" } });
        return;
      }
      const token = req.headers.tk;
      if (typeof token !== "string" || !/^(alice|bob|denied):[ab]$/.test(token)) {
        res.status(401).json({ error: { code: "UNAUTHENTICATED", message: "A current domain member is required" } });
        return;
      }
      const [userId, domainId] = token.split(":");
      const grant = req.body;
      if (grant.domainId !== domainId || userId === "denied" || !evidenceOperations.has(grant.operationId)) {
        res.status(403).json({ error: { code: "PERMISSION_DENIED", message: "Evidence management permission required" } });
        return;
      }
      approvedManagement.add(`${token}/${grant.operationId}`);
      res.sendStatus(204);
    });
    modelApp.post("/platform/agent-channel/callers", (req, res) => {
      const token = req.headers.tk;
      if (typeof token !== "string" || !/^(alice|bob|denied):[ab]$/.test(token)) {
        res.status(401).json({ error: { code: "UNAUTHENTICATED", message: "A current domain member is required" } });
        return;
      }
      const { id } = agentCallerAdmissionSchema.parse(req.body);
      const [userId, domainId] = token.split(":");
      callers.set(id, { userId, domainId });
      res.json({ id, domainId });
    });
    modelApp.post("/platform/agent-channel/restore", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      const { actor, readOnly } = agentCallerResolveSchema.parse(req.body);
      const caller = callers.get(actor.id);
      if (!caller || caller.domainId !== actor.domainId || caller.domainId !== req.headers["x-domain-id"]) {
        res.status(404).json({ error: { code: "NOT_FOUND", message: "Caller not found" } });
        return;
      }
      if (!readOnly && req.headers.tk !== `${caller.userId}:${caller.domainId}`) {
        res.status(401).json({ error: { code: "CALLER_CREDENTIAL_INVALID", message: "Initiating credential is missing or expired" } });
        return;
      }
      if (readOnly && blockNextReadOnlyRestore) {
        const onBlocked = blockNextReadOnlyRestore;
        blockNextReadOnlyRestore = undefined;
        onBlocked();
        return;
      }
      res.json(caller);
    });
    modelApp.post("/product-governance/register", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      res.json({ success: true });
    });
    modelApp.post("/authorization/objects/published-agent-presets", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      const { domainId, ids } = req.body as { domainId: string; ids: string[] };
      publishedAgents.set(domainId, ids);
      res.sendStatus(204);
    });
    modelApp.post("/authorization/objects/decide-batch", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      const [userId, domainId] = String(req.headers.tk).split(":");
      const diagnosis = fakeStorage.list({ domainId, kind: "AGENT" })
        .find(record => record.definition?.kind === OPS_DIAGNOSIS.kind);
      res.json(agentObjectDecisions(req.body, request =>
        "target" in request && ["alice", "bob", "denied"].includes(userId) &&
        request.target.domainId === domainId && request.target.kind === "AGENT" &&
        request.ownerFacts.ownerId === null && request.ownerFacts.state === "PUBLISHED" &&
        (publishedAgents.get(domainId)?.includes(request.target.id) ?? false) &&
        !(revokeDiagnosisUse && request.verb === "USE" && request.target.id === diagnosis?.id)));
    });
    modelApp.post("/product-governance/service-resources", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      res.json({ ids: [] });
    });
    modelApp.post("/ontology/ai/generation/platform/:run/close", (req, res) => {
      if (req.header("X-Ontomato-Query-Service-Token") !== queryServiceToken) {
        res.status(403).json({ error: { code: "FORBIDDEN", message: "Platform service authorization required" } });
        return;
      }
      res.sendStatus(204);
    });
    modelApp.post("/v1/chat/completions", (req, res) => {
      modelCalls++; const input = req.body, last = input.messages.at(-1);
      res.writeHead(200, { "Content-Type": "text/event-stream" });
      const frame = (delta: unknown, finish_reason: unknown = null) => res.write(`data: ${JSON.stringify({ id: "fixture", object: "chat.completion.chunk", model: "deepseek-chat", choices: [{ index: 0, delta, finish_reason }] })}\n\n`);
      if (last.role === "tool") { frame({ role: "assistant", content: "Read service evidence; no remediation was executed." }); frame({}, "stop"); }
      else {
        const user = [...input.messages].reverse().find((m: any) => m.role === "user");
        const userText = typeof user.content === "string" ? user.content
          : user.content.map((part: { text?: string }) => part.text ?? "").join("");
        const command = userText.includes("hold") ? "sleep 30" : `node skills/ontoplato-ops-diagnosis/scripts/ops.mjs logs '{"service":"workbench","limit":2}'`;
        frame({ role: "assistant", tool_calls: [{ index: 0, id: "call-" + modelCalls, type: "function", function: { name: "bash", arguments: JSON.stringify({ command }) } }] }); frame({}, "tool_calls");
      }
      res.end("data: [DONE]\n\n");
    });
    modelApp.use((_req, res) => {
      res.status(404).json({ error: { code: "NOT_FOUND", message: "Fixture evidence unavailable" } });
    });
    model = createServer(modelApp);
    await new Promise<void>((r) => model.listen(0, "127.0.0.1", r)); modelUrl = `http://127.0.0.1:${(model.address() as { port: number }).port}`;
    runtimeUrl = `http://127.0.0.1:${await freePort()}`; hostUrl = `http://127.0.0.1:${await freePort()}`;
    await launch("runtime"); host = await launch("host");
    const opsAgents = await api("/api/assistant/agents?applicationId=operations");
    expect(opsAgents.status, JSON.stringify(opsAgents.body)).toBe(200);
    diagnosisAgentA = opsAgents.body.agents.find((candidate: { kind?: string }) => candidate.kind === "ops-diagnosis").id;
    regularAgentA = opsAgents.body.agents.find((candidate: { kind?: string }) => candidate.kind === "regular").id;
  });
  afterAll(async () => {
    for (const child of children.reverse()) await stop(child);
    if (model) { model.closeAllConnections(); await new Promise<void>((r) => model.close(() => r())); }
    await pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE; DROP SCHEMA IF EXISTS "${schema}_runtime" CASCADE`); await pool.end();
    if (root) await removeWorkerFiles(root);
  });
  it("removes legacy /api/observe/agent/* and /api/observe/diagnoses endpoints", async () => {
    expect((await api("/api/observe/agent/agents")).status).toBe(404);
    expect((await api("/api/observe/agent/sessions")).status).toBe(404);
    expect((await api("/api/observe/agent/knowledge")).status).toBe(404);
    expect((await api("/api/observe/diagnoses", { target: { kind: "turn", turnId: "t-1" } }, "alice:a", randomUUID())).status).toBe(404);
  });
  it("keeps diagnosis sessions on the unified assistant host, recovers admissions, runs the portable skill, and enforces evidence access", async () => {
    const session = randomUUID(), run = randomUUID();
    expect((await api("/api/assistant/sessions", { agentId: diagnosisAgentA }, "alice:a", session)).status).toBe(201);
    expect((await api(`/api/assistant/sessions/${session}`, undefined, "bob:a")).status).toBe(404);
    expect((await api(`/api/assistant/sessions/${session}`, undefined, "alice:b")).status).toBe(404);
    expect(await api("/api/assistant/agents?applicationId=operations", undefined, "denied:a")).toMatchObject({
      status: 200, body: { agents: expect.arrayContaining([expect.objectContaining({ id: diagnosisAgentA, kind: "ops-diagnosis" })]) },
    });
    // Block the first read-only caller restore, inside the host's settle callback.
    const settling = new Promise<void>((resolve) => { blockNextReadOnlyRestore = resolve; });
    const started = await api(`/api/assistant/sessions/${session}/runs`, { message: "inspect logs" }, "alice:a", run); expect(started.status, JSON.stringify(started.body) + logs.split("\n").filter((line) => line.includes("ERROR")).join("\n").slice(-6000)).toBe(202);
    const final = await stopped(session, run); expect(final.run.stopReason, final.run.errorMessage ?? "").toBe("stop");
    const toolText = final.messages.filter((m) => m.message.role === "toolResult").map((m) => JSON.stringify(m.message.content)).join("\n");
    expect(toolText).toContain("workbench");
    expect(toolText).not.toContain("UNAUTHENTICATED");
    expect(toolText).not.toContain("PERMISSION_DENIED");
    expect(approvedManagement.has(`alice:a/${workbenchManagement.opsEvidenceLogsRead.id}`)).toBe(true);
    expect(final.messages.some((m) => m.message.role === "system")).toBe(false);
    expect(JSON.stringify(final)).not.toContain("ops-runtime-fixture"); expect(final.run.resolvedSkills.map((s) => s.skill.name)).toContain("ontoplato-ops-diagnosis");
    expect((await api(`/api/assistant/sessions/${session}/runs`, { message: "changed" }, "alice:a", run)).status).toBe(409);
    const count = modelCalls;
    await settling;
    await stop(host, "SIGKILL");
    // Exercise replay after the interrupted callback has failed and the failure is persisted.
    await vi.waitFor(async () => {
      const { rows } = await pool.query(`SELECT intent->>'status' AS status FROM "${schema}_runtime".admissions WHERE key=$1`, [run]);
      expect(rows[0]?.status).toBe("failed");
    });
    host = await launch("host");
    const replay = await api(`/api/assistant/sessions/${session}/runs`, { message: "inspect logs" }, "alice:a", run);
    expect(replay.status, JSON.stringify(replay.body)).toBe(202);
    expect(replay.body.replayed).toBe(true);
    expect(replay.body.snapshot.run).toMatchObject({ id: run, status: "stopped", stopReason: "stop" });
    expect(modelCalls).toBe(count);
    const other = randomUUID(); await api("/api/assistant/sessions", { agentId: diagnosisAgentA }, "alice:a", other);
    expect((await api(`/api/assistant/sessions/${other}/runs/${run}/cancel`, {}, "alice:a")).status).toBe(404);
    expect((await api("/api/assistant/sessions", { agentId: regularAgentA }, "bob:a", session)).status).toBe(404);
    expect((await api("/api/assistant/sessions", { agentId: regularAgentA }, "alice:a", session)).status).toBe(409);
    // Same-domain authorized observer can read the unified session through the evidence route; cross-domain or denied cannot.
    const evidence = await api(`/api/observe/evidence/runtime/workbench/sessions/${session}`, undefined, "bob:a");
    expect(evidence.status, JSON.stringify(evidence.body)).toBe(200);
    expect(evidence.body).toMatchObject({ session: { id: session }, pendingQuestions: [] });
    expect((await api(`/api/observe/evidence/runtime/workbench/sessions/${session}`, undefined, "alice:b")).status).toBe(404);
    expect((await api(`/api/observe/evidence/runtime/workbench/sessions/${session}`, undefined, "denied:a")).status).toBe(403);
  });
  it("closes pending admissions and cancels running work without a host loop", async () => {
    const session = randomUUID(), run = randomUUID(); await api("/api/assistant/sessions", { agentId: diagnosisAgentA }, "alice:a", session);
    expect((await api(`/api/assistant/sessions/${session}/runs/${run}/cancel`, {})).status).toBe(200);
    const refused = await api(`/api/assistant/sessions/${session}/runs`, { message: "cancelled intent" }, "alice:a", run);
    expect(refused.status, JSON.stringify(refused.body) + logs.split("\n").filter((line) => line.includes("ERROR")).join("\n").slice(-6000)).toBe(410);
    const active = randomUUID(); expect((await api(`/api/assistant/sessions/${session}/runs`, { message: "hold" }, "alice:a", active)).status).toBe(202);
    expect((await api(`/api/assistant/sessions/${session}`, undefined, "alice:a", undefined, "DELETE")).status).toBe(409);
    const cancelled = await api(`/api/assistant/sessions/${session}/runs/${active}/cancel`, {}); expect(cancelled.body.run.status).toBe("stopped"); expect(cancelled.body.run.stopReason).toBe("aborted");
  });
  it("requires diagnosis USE to write and preserves history after revocation", async () => {
    const sessions = "/api/assistant/sessions";
    const session = randomUUID(), run = randomUUID();
    const input = { agentId: diagnosisAgentA };
    // The diagnosis agent remains usable without a management grant for evidence.
    expect((await api(sessions, input, "denied:a", randomUUID())).status).toBe(201);
    expect((await api(sessions, input, "alice:a", session)).status).toBe(201);
    expect((await api(`${sessions}/${session}/runs`, { message: "inspect logs" }, "alice:a", run)).status).toBe(202);
    await stopped(session, run);
    revokeDiagnosisUse = true;
    try {
      const listed = await api("/api/assistant/agents?applicationId=operations");
      expect(listed.status).toBe(200);
      expect(listed.body.agents.some((candidate: { id: string }) => candidate.id === diagnosisAgentA)).toBe(false);
      expect((await api(sessions, input, "alice:a", randomUUID())).status).toBe(403);
      expect((await api(`${sessions}/${session}/runs`, { message: "continue" }, "alice:a", randomUUID())).status).toBe(403);
      expect((await api(`${sessions}/${session}`)).status).toBe(200);
      expect((await api(`${sessions}/${session}/runs/${run}`)).status).toBe(200);
    } finally {
      revokeDiagnosisUse = false;
    }
  });

  it("forwards lifecycle notices and light status for the caller's diagnosis sessions", async () => {
    const session = randomUUID(), run = randomUUID();
    expect((await api("/api/assistant/sessions", { agentId: diagnosisAgentA }, "alice:a", session)).status).toBe(201);
    const stream = await lifecycleStream("alice:a");
    try {
      expect(await stream.next()).toEqual({ type: "ready" });
      expect((await api(`/api/assistant/sessions/${session}/runs`, { message: "hold" }, "alice:a", run)).status).toBe(202);
      expect(await stream.next()).toEqual({ type: "run_started", sessionId: session, runId: run });
      const running = await api("/api/assistant/sessions/status", { sessionIds: [session] }, "alice:a");
      expect(running.status).toBe(200);
      expect(running.body).toEqual({ sessions: [{ sessionId: session, latestRun: { id: run, status: "running", stopReason: null, delegatedRunning: false } }] });
      expect((await api(`/api/assistant/sessions/${session}/runs/${run}/cancel`, {}, "alice:a")).body.run.stopReason).toBe("aborted");
      expect(await stream.next()).toEqual({ type: "run_stopped", sessionId: session, runId: run });
      const stoppedStatus = await api("/api/assistant/sessions/status", { sessionIds: [session] }, "alice:a");
      expect(stoppedStatus.body.sessions[0].latestRun).toEqual({ id: run, status: "stopped", stopReason: "aborted", delegatedRunning: false });
      const foreignStatus = await api("/api/assistant/sessions/status", { sessionIds: [session] }, "bob:a");
      expect(foreignStatus.status).toBe(200);
      expect(foreignStatus.body).toEqual({ sessions: [] });
    } finally {
      stream.close();
    }
  });
  it("stores MCP sessions in unified assistant_sessions, keeps send/poll shapes, and refuses non-diagnosis sessions", async () => {
    const regularSession = randomUUID();
    expect((await api("/api/assistant/sessions", { agentId: regularAgentA }, "alice:a", regularSession)).status).toBe(201);

    const client = new Client({ name: "ops-contract", version: "1" });
    try {
      await client.connect(new StreamableHTTPClientTransport(new URL(hostUrl + "/mcp/ops-agent"), { requestInit: { headers: { tk: "alice:a" } } }));
      const reply = await client.callTool({ name: "send", arguments: { message: "inspect MCP" } });
      const data = JSON.parse((reply.content as any[])[0].text);
      expect(data).toMatchObject({ status: "completed", answer: "Read service evidence; no remediation was executed." });
      const poll = await client.callTool({ name: "send", arguments: { sessionId: data.sessionId } });
      expect(JSON.parse((poll.content as any[])[0].text)).toEqual(data);

      // The MCP-created session is stored in unified assistant_sessions and visible under the diagnosis agent.
      const uiSession = await api(`/api/assistant/sessions/${data.sessionId}`, undefined, "alice:a");
      expect(uiSession.status).toBe(200);
      expect(uiSession.body.session).toMatchObject({ id: data.sessionId, agentId: diagnosisAgentA, applicationId: "operations" });
      const recent = await api(`/api/assistant/sessions?agentId=${diagnosisAgentA}`, undefined, "alice:a");
      expect(recent.status, JSON.stringify(recent.body)).toBe(200);
      expect(recent.body.sessions.some((s: { id: string }) => s.id === data.sessionId)).toBe(true);

      // Continuing a non-diagnosis agent's session through /mcp/ops-agent is rejected as SESSION_NOT_FOUND.
      const hijacked = await client.callTool({ name: "send", arguments: { sessionId: regularSession } });
      expect(JSON.parse((hijacked.content as any[])[0].text)).toMatchObject({ success: false, code: "SESSION_NOT_FOUND" });
    } finally { await client.close(); }
  });
});
