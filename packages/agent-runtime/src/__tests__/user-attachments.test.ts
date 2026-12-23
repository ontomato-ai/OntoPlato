import { Semaphore } from "../semaphore";
import { chmod, mkdir, mkdtemp, readFile, readdir, rm, stat, symlink, writeFile } from "node:fs/promises";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { runtimeStartRunRequestSchema } from "@ontomato/contracts/agent-runtime";
import type { RuntimeMessage } from "@ontomato/contracts/agent-runtime-messages";
import { USER_ATTACHMENT_MAX_BYTES, userAttachmentSchema } from "@ontomato/contracts/user-attachments";
import type { HarnessTurnInput, HarnessTurnRequest } from "../adapters/contract";
import { RuntimeError } from "../errors";
import { ArtifactFiles } from "../files";
import { createRuntimeHttp } from "../http";
import { AgentRuntime } from "../runtime";
import { sessionSandboxDirectory } from "../sandbox";
import { attachmentModelMessage, writeUserAttachment } from "../user-attachments";

const scope = { hostId: "test-host", domainId: "test-domain" };
const sessionId = "00000000-0000-4000-8000-000000000001";
const hosts = [{ id: scope.hostId, token: "test-secret" }];
const headers = { Authorization: "Bearer test-secret", "X-Domain-Id": scope.domainId, "X-Correlation-Id": "user-attachment-test" };

let root: string;
let workspace: string;
let close: () => Promise<void>;
let origin: string;
const session = vi.fn();

async function serve(runtime: AgentRuntime) {
  const server = createRuntimeHttp(runtime).listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  close = () => new Promise<void>(resolve => server.close(() => resolve()));
}
const upload = (name: string, bytes: string) => fetch(`${origin}/v1/sessions/${sessionId}/inputs`, {
  method: "POST", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify({ name, bytes }),
});
const read = (relative: string) =>
  fetch(`${origin}/v1/sessions/${sessionId}/inputs/content?path=${encodeURIComponent(relative)}`, { headers });

beforeEach(async () => {
  root = await mkdtemp(path.join(tmpdir(), "user-attachments-"));
  workspace = path.join(sessionSandboxDirectory(root, scope, sessionId), "workspace");
  session.mockReset();
  await serve(Object.assign(Object.create(AgentRuntime.prototype), {
    options: { root, hosts }, store: { session }, locks: new Map(),
  }) as AgentRuntime);
});
afterEach(async () => {
  await close();
  await rm(root, { recursive: true, force: true });
});

it("writes uploads read-only into inputs/ under their last name segment, numbering repeats instead of overwriting", async () => {
  session.mockRejectedValueOnce(new RuntimeError(404, "NOT_FOUND", "Session not found"));
  expect((await upload("report.xlsx", "Zg==")).status).toBe(404);
  expect(await readdir(root)).toEqual([]);

  const stored = [];
  for (const [name, text] of [["report.xlsx", "one"], ["a/b/report.xlsx", "two"], ["dir\\report.xlsx", "three"], ["shot.PNG", "png"]]) {
    const response = await upload(name!, Buffer.from(text!).toString("base64"));
    expect(response.status).toBe(201);
    stored.push(userAttachmentSchema.parse(await response.json()));
  }
  expect(stored).toEqual([
    { path: "inputs/report.xlsx", name: "report.xlsx", size: 3, mediaType: "application/octet-stream" },
    { path: "inputs/report (1).xlsx", name: "report.xlsx", size: 3, mediaType: "application/octet-stream" },
    { path: "inputs/report (2).xlsx", name: "report.xlsx", size: 5, mediaType: "application/octet-stream" },
    { path: "inputs/shot.PNG", name: "shot.PNG", size: 3, mediaType: "image/png" },
  ]);
  expect((await readdir(workspace)).sort()).toEqual(["inputs"]);
  expect(await readFile(path.join(workspace, "inputs/report (1).xlsx"), "utf8")).toBe("two");
  expect((await stat(path.join(workspace, "inputs/report.xlsx"))).mode & 0o777).toBe(0o444);
  expect((await stat(path.join(workspace, "inputs"))).mode & 0o777).toBe(0o755);
});

it("refuses names that climb or are absolute, and an empty or dot name", async () => {
  for (const name of ["../escape.txt", "a/../../escape.txt", "..\\escape.txt", "/etc/passwd", "C:\\x.txt", "\\\\server\\x.txt", "", ".", "dir/", "a\0b"]) {
    const response = await upload(name, "Zg==");
    expect(response.status, name).toBe(400);
    expect(await response.json()).toMatchObject({ error: { code: "INVALID_ATTACHMENT_NAME" } });
  }
  expect(await readdir(root)).toEqual([]);
});

it("refuses a decoded file over 20 MB with 413", async () => {
  const oversized = await upload("big.bin", Buffer.alloc(USER_ATTACHMENT_MAX_BYTES + 1).toString("base64"));
  expect(oversized.status).toBe(413);
  expect(await oversized.json()).toMatchObject({ error: { code: "USER_ATTACHMENT_TOO_LARGE" } });
  expect((await upload("full.bin", Buffer.alloc(USER_ATTACHMENT_MAX_BYTES).toString("base64"))).status).toBe(201);
}, 20_000);

it("refuses an inputs/ the sandbox placed first as a link or as a directory it can change", async () => {
  const elsewhere = path.join(root, "elsewhere");
  await mkdir(elsewhere);
  await mkdir(workspace, { recursive: true });
  await symlink(elsewhere, path.join(workspace, "inputs"));
  const linked = await upload("x.txt", "Zg==");
  expect(linked.status).toBe(409);
  expect(await linked.json()).toMatchObject({ error: { code: "USER_ATTACHMENT_DIRECTORY_UNAVAILABLE" } });
  expect(await readdir(elsewhere)).toEqual([]);
  await rm(path.join(workspace, "inputs"));
  await mkdir(path.join(workspace, "inputs"));
  await chmod(path.join(workspace, "inputs"), 0o777);
  expect((await upload("x.txt", "Zg==")).status).toBe(409);
});

it("reads only regular files directly under inputs/, without following links", async () => {
  await upload("data.csv", Buffer.from("a,b\n").toString("base64"));
  const response = await read("inputs/data.csv");
  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toContain("text/csv");
  expect(await response.text()).toBe("a,b\n");

  await writeFile(path.join(workspace, "secret.txt"), "secret");
  for (const relative of ["../secret.txt", "inputs/../secret.txt", "secret.txt", "outputs/x", "inputs/a/b", "inputs/", "/etc/passwd"])
    expect((await read(relative)).status, relative).toBe(400);
  await symlink(path.join(workspace, "secret.txt"), path.join(workspace, "inputs", "link.txt"));
  expect((await read("inputs/link.txt")).status).toBe(404);
  expect((await read("inputs/missing.txt")).status).toBe(404);
});

it("admits a channel message only with attachments uploaded to this conversation", async () => {
  await close();
  const request = vi.fn(async () => ({ accepted: true }));
  await serve(Object.assign(Object.create(AgentRuntime.prototype), {
    options: { root, hosts }, store: { session }, locks: new Map(), channel: { request },
  }) as AgentRuntime);
  const uploaded = userAttachmentSchema.parse(await (await upload("notes.txt", Buffer.from("hi").toString("base64"))).json());
  const ref = { providerId: "workbench", sessionId };
  const actor = { id: "00000000-0000-4000-8000-000000000003", domainId: scope.domainId };
  const send = (attachments: unknown) => fetch(`${origin}/v1/channel/sessions/${sessionId}/runs`, {
    method: "POST", headers: { ...headers, "Content-Type": "application/json", "Idempotency-Key": "00000000-0000-4000-8000-000000000002" },
    body: JSON.stringify({
      channel: { agent: { providerId: "workbench", agentId: "assistant" }, actor, authority: { classNames: [], executionKind: "live" },
        requestedBy: null, root: { session: ref, runId: "00000000-0000-4000-8000-000000000002" }, userRecipient: { session: ref, actor } },
      language: "en", credential: { token: "t", apiKey: null },
      input: { role: "user", content: "Summarize", attachments, timestamp: 1 },
    }),
  });
  for (const attachment of [{ ...uploaded, path: "inputs/never.txt" }, { ...uploaded, size: 3 }, { ...uploaded, mediaType: "image/png" }]) {
    const refused = await send([attachment]);
    expect(refused.status).toBe(400);
    expect(await refused.json()).toMatchObject({ error: { code: "ATTACHMENT_NOT_FOUND" } });
  }
  expect(request).not.toHaveBeenCalled();
  expect((await send([uploaded])).status).toBe(202);
  expect(request.mock.calls[0]).toContainEqual({ role: "user", content: "Summarize", attachments: [uploaded], timestamp: 1 });
});

it("turns attachments into model content: images for a vision model, a no-vision warning otherwise", async () => {
  const file = await writeUserAttachment(workspace, "table.xlsx", Buffer.from("xlsx"));
  const image = await writeUserAttachment(workspace, "shot.png", Buffer.from("png-bytes"));
  const message: RuntimeMessage = { role: "user", content: "What is in these?", attachments: [file, image], timestamp: 1 };

  const seen = await attachmentModelMessage(workspace, message, true);
  expect(seen).not.toHaveProperty("attachments");
  expect(seen.content).toEqual([
    { type: "text", text: "What is in these?" },
    { type: "text", text: expect.stringMatching(/inputs\/table\.xlsx: "table\.xlsx", 4 bytes\n- inputs\/shot\.png: "shot\.png", 9 bytes, image shown below$/) },
    { type: "image", data: Buffer.from("png-bytes").toString("base64"), mimeType: "image/png" },
  ]);

  const blind = await attachmentModelMessage(workspace, message, false);
  expect(blind).not.toHaveProperty("attachments");
  expect(blind.content).toHaveLength(2);
  expect((blind.content as { text: string }[])[1]!.text).toMatch(/inputs\/shot\.png: "shot\.png", 9 bytes, an image you cannot see because the current model has no vision\. .*never describe its content as if you had seen it/);

  const plain: RuntimeMessage = { role: "user", content: "hi", timestamp: 1 };
  expect(await attachmentModelMessage(workspace, plain, true)).toBe(plain);
});

it("hands the engine the converted opening message while the run keeps the stored one", async () => {
  const image = await writeUserAttachment(workspace, "shot.png", Buffer.from("png-bytes"));
  const request = runtimeStartRunRequestSchema.parse({
    language: "en",
    definition: { systemPrompt: "", modelId: null, skills: [], externalMcp: [], sandbox: { limits: {} } },
    input: { role: "user", content: "What does it say?", attachments: [image], timestamp: 1 },
  });
  const engineInputs: HarnessTurnInput[] = [];
  const active = {
    scope, run: { id: sessionId, sessionId, language: "en", definition: request.definition }, controller: new AbortController(),
    frames: [], pending: new Map(), messageIds: new Map(), sentInputs: new Map(), steering: new AbortController(),
    skillCommands: new Set(), subscribers: new Set(), outputBaseline: new Map(), toolShapes: new Map(), toolArgs: new Map(), nextSeq: 1,
  };
  const runtime = Object.assign(Object.create(AgentRuntime.prototype), {
    startups: new Semaphore(), rootExecutions: new Semaphore(),
    emit: async () => {},
    options: { root, hosts }, locks: new Map(), active: new Map(), waiters: new Map(), sessionRunSubscribers: new Map(),
    files: new ArtifactFiles(path.join(root, "artifacts")),
    mcp: { resolve: async () => [] },
    store: { session: async () => ({ workspaceId: null }), run: async () => ({ run: active.run, seq: 0 }), finish: async () => {}, events: async () => [] },
    channel: { facts: { findIntent: async () => undefined }, modelMessage: async (_domainId: string, message: RuntimeMessage) => message,
      nextLocked: async () => undefined, stopped: async () => {} },
    sessionEngines: {
      open: async () => ({ sandbox: { hostWorkspace: workspace }, handle: {
        startTurn: async (turn: HarnessTurnRequest) => {
          engineInputs.push(turn.input);
          return { stopReason: "stop", errorMessage: null };
        },
      } }),
      beginRun: () => {}, endRun: () => {}, settled: async () => {},
    },
  });
  type Execute = (active: unknown, plugin: unknown, config: { supportsVision: boolean }, inputId: string, request: unknown, skills: unknown[]) => Promise<void>;
  await (AgentRuntime.prototype as unknown as { execute: Execute }).execute.call(runtime, active, { id: "pi", nativeTools: [], describeTool: () => ({ kind: "other" }) }, { supportsVision: true }, "input-1", request, []);

  expect(engineInputs).toEqual([{ id: "input-1", context: null, message: {
    role: "user", timestamp: 1, content: [
      { type: "text", text: "What does it say?" },
      { type: "text", text: expect.stringContaining("inputs/shot.png") },
      { type: "image", data: Buffer.from("png-bytes").toString("base64"), mimeType: "image/png" },
    ],
  } }]);
  expect(request.input).toMatchObject({ attachments: [image] });
});
