import { createHash, randomUUID } from "node:crypto";
import { mkdtemp, readdir, rm } from "node:fs/promises";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import { expect, it } from "vitest";
import type { CodeExecution } from "@ontomato/contracts/agent-runtime-code";
import { CodeExecutor } from "../code";
import { RuntimeError } from "../errors";
import { createRuntimeHttp } from "../http";
import type { AgentRuntime } from "../runtime";
import { ArtifactFiles } from "../files";
import { SkillRegistry } from "../skills";

const scope = { hostId: "test-host", domainId: "test-domain" };
const hosts = [{ id: scope.hostId, token: "test-secret" }];

function createInMemoryCodeStore() {
  const rows = new Map<string, { fingerprint: string; execution: CodeExecution; outputs: Record<string, string>; log_context: unknown }>();
  const admissions = new Map<string, { kind: string; fingerprint: string; targetId: string }>();

  const query = async (sql: string, params: unknown[] = []) => {
    if (sql.includes("SELECT * FROM code_executions")) {
      const key = `${params[0]}:${params[1]}:${params[2]}`;
      const row = rows.get(key);
      return row ? { rowCount: 1, rows: [row] } : { rowCount: 0, rows: [] };
    }
    if (sql.includes("SELECT execution FROM code_executions")) {
      const key = `${params[0]}:${params[1]}:${params[2]}`;
      const row = rows.get(key);
      return row ? { rowCount: 1, rows: [{ execution: row.execution }] } : { rowCount: 0, rows: [] };
    }
    if (sql.includes("SELECT outputs FROM code_executions")) {
      const key = `${params[0]}:${params[1]}:${params[2]}`;
      const row = rows.get(key);
      return row ? { rowCount: 1, rows: [{ outputs: row.outputs }] } : { rowCount: 0, rows: [] };
    }
    if (sql.includes("INSERT INTO code_executions")) {
      const key = `${params[0]}:${params[1]}:${params[2]}`;
      rows.set(key, {
        fingerprint: String(params[3]),
        execution: params[4] as CodeExecution,
        outputs: {},
        log_context: params[5],
      });
      return { rowCount: 1, rows: [] };
    }
    if (sql.includes("UPDATE code_executions SET execution=$4,outputs=$5")) {
      const key = `${params[0]}:${params[1]}:${params[2]}`;
      const row = rows.get(key);
      if (row) {
        row.execution = params[3] as CodeExecution;
        row.outputs = params[4] as Record<string, string>;
      }
      return { rowCount: row ? 1 : 0, rows: [] };
    }
    return { rowCount: 0, rows: [] };
  };

  return {
    pool: { query },
    table: (name: string) => name,
    transaction: async <T>(fn: (client: { query: typeof query }) => Promise<T>) => fn({ query }),
    admission: async (_client: unknown, s: typeof scope, key: string, kind: string, fingerprint: string, targetId: string) => {
      const k = `${s.hostId}:${s.domainId}:${key}`;
      const prev = admissions.get(k);
      if (prev) {
        if (prev.kind !== kind || prev.fingerprint !== fingerprint) {
          throw new RuntimeError(409, "IDEMPOTENCY_CONFLICT", "Execution input changed");
        }
        return;
      }
      admissions.set(k, { kind, fingerprint, targetId });
    },
  };
}

function buildMultipart(metadata: unknown, files: { field: string; filename: string; bytes: Buffer }[]) {
  const form = new FormData();
  form.append("metadata", JSON.stringify(metadata));
  for (const file of files) {
    form.append(file.field, new Blob([new Uint8Array(file.bytes)], { type: "application/octet-stream" }), file.filename);
  }
  return form;
}

async function startCodeServer(root: string) {
  const store = createInMemoryCodeStore();
  const files = new ArtifactFiles(path.join(root, "artifacts"));
  const registry = new SkillRegistry(store as never, path.join(root, "skills"));
  const code = new CodeExecutor(
    store as never,
    registry,
    path.join(root, "code"),
    { development: true, python: "python3" },
    files,
  );
  const runtime = {
    options: { root, hosts },
    code,
    startCodeExecution: (host: unknown, s: typeof scope, id: string, correlationId: string, body: unknown, staged?: unknown) =>
      code.start(host as never, s, id, correlationId, body, staged as never),
    codeExecution: (s: typeof scope, id: string) => code.get(s, id),
    codeOutput: (s: typeof scope, id: string, name: string) => code.output(s, id, name),
  } as unknown as AgentRuntime;
  const server = createRuntimeHttp(runtime).listen(0, "127.0.0.1");
  await new Promise<void>(resolve => server.once("listening", resolve));
  const origin = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
  return {
    origin,
    code,
    close: async () => {
      await code.close();
      await new Promise<void>(resolve => server.close(() => resolve()));
    },
  };
}

function baseHeaders(idempotencyKey: string): Record<string, string> {
  return {
    Authorization: "Bearer test-secret",
    "X-Domain-Id": scope.domainId,
    "X-Correlation-Id": "multipart-code-test",
    "Idempotency-Key": idempotencyKey,
  };
}

it("streams multipart uploaded files to _uploads, isolates replay/409 conflicts, and cleans incoming temps", async () => {
  const root = await mkdtemp(path.join(tmpdir(), "code-multipart-"));
  const srv = await startCodeServer(root);
  try {
    const payload = Buffer.from([0x00, 0x01, 0x7f, 0x80, 0xfe, 0xff, ...Buffer.from("action-binary-payload")]);
    const expectedSha = createHash("sha256").update(payload).digest("hex");
    const executionId = randomUUID();
    const metadata = {
      language: "python" as const,
      locale: "en",
      files: [{
        path: "main.py",
        content: [
          "import hashlib, json, time",
          "time.sleep(0.35)",
          "with open('_uploads/doc/sample.bin', 'rb') as fh:",
          "    data = fh.read()",
          "print(json.dumps({'len': len(data), 'sha256': hashlib.sha256(data).hexdigest()}))",
        ].join("\n"),
      }],
      uploadedFiles: [{ path: "_uploads/doc/sample.bin", size: payload.length }],
      entry: "main.py",
      arguments: [],
      outputPaths: [],
      environment: { values: {}, secrets: {} },
      libraries: [],
      limits: {},
    };

    // 1. First admission via multipart streams file into exclusive incoming dir and starts execution.
    const first = await fetch(`${srv.origin}/v1/code-executions`, {
      method: "POST",
      headers: baseHeaders(executionId),
      body: buildMultipart(metadata, [{ field: "file", filename: "_uploads/doc/sample.bin", bytes: payload }]),
    });
    expect(first.status).toBe(202);
    const firstJson = await first.json();
    expect(firstJson.replayed).toBe(false);
    expect(firstJson.execution.id).toBe(executionId);

    // 2. Concurrent replay with same Idempotency-Key and identical file returns replayed=true without disrupting execution.
    const replay = await fetch(`${srv.origin}/v1/code-executions`, {
      method: "POST",
      headers: baseHeaders(executionId),
      body: buildMultipart(metadata, [{ field: "file", filename: "_uploads/doc/sample.bin", bytes: payload }]),
    });
    expect(replay.status).toBe(202);
    expect((await replay.json()).replayed).toBe(true);

    // 3. Concurrent conflict with same Idempotency-Key and mutated file content returns 409 and cleans only its incoming dir.
    const mutated = Buffer.from(payload);
    mutated[0] = 0x55;
    const conflict = await fetch(`${srv.origin}/v1/code-executions`, {
      method: "POST",
      headers: baseHeaders(executionId),
      body: buildMultipart(metadata, [{ field: "file", filename: "_uploads/doc/sample.bin", bytes: mutated }]),
    });
    expect(conflict.status).toBe(409);
    expect(await conflict.json()).toMatchObject({ error: { code: "IDEMPOTENCY_CONFLICT" } });

    // Wait for first execution to complete and verify it read the original unmutated bytes.
    let finalExec: CodeExecution | undefined;
    for (let attempt = 0; attempt < 50; attempt++) {
      const polled = await fetch(`${srv.origin}/v1/code-executions/${executionId}`, { headers: baseHeaders(executionId) });
      finalExec = await polled.json();
      if (finalExec && finalExec.status !== "running") break;
      await new Promise(resolve => setTimeout(resolve, 50));
    }
    expect(finalExec?.status).toBe("stopped");
    expect(finalExec?.errorMessage).toBeNull();
    expect(finalExec?.exitCode).toBe(0);
    const stdoutRes = await fetch(`${srv.origin}/v1/code-executions/${executionId}/outputs/stdout`, {
      headers: baseHeaders(executionId),
    });
    expect(JSON.parse((await stdoutRes.text()).trim())).toEqual({
      len: payload.length,
      sha256: expectedSha,
    });

    // Incoming temp root must be empty after admission, replay, and conflict.
    const incomingDir = srv.code.incomingRoot();
    const remainingIncoming = await readdir(incomingDir).catch(() => []);
    expect(remainingIncoming).toEqual([]);

    // 4. Ordinary JSON /v1/code-executions still succeeds unchanged, while JSON with uploadedFiles is refused.
    const jsonExecId = randomUUID();
    const jsonOk = await fetch(`${srv.origin}/v1/code-executions`, {
      method: "POST",
      headers: { ...baseHeaders(jsonExecId), "Content-Type": "application/json" },
      body: JSON.stringify({
        language: "python",
        locale: "en",
        files: [{ path: "main.py", content: "print('json-ok')" }],
        entry: "main.py",
        arguments: [],
        outputPaths: [],
        environment: { values: {}, secrets: {} },
        libraries: [],
        limits: {},
      }),
    });
    expect(jsonOk.status).toBe(202);

    const jsonWithUploads = await fetch(`${srv.origin}/v1/code-executions`, {
      method: "POST",
      headers: { ...baseHeaders(randomUUID()), "Content-Type": "application/json" },
      body: JSON.stringify(metadata),
    });
    expect(jsonWithUploads.status).toBe(400);
    expect(await jsonWithUploads.json()).toMatchObject({ error: { code: "INVALID_CODE_FILE" } });

    // Confirm workspace directory for finished execution was cleaned up.
    const domainDirs = (await readdir(path.join(root, "code"))).filter(name => name !== ".incoming" && name !== "libraries");
    for (const dir of domainDirs) {
      const entries = await readdir(path.join(root, "code", dir));
      expect(entries).not.toContain(executionId);
    }
  } finally {
    await srv.close();
    await rm(root, { recursive: true, force: true });
  }
}, 20_000);
