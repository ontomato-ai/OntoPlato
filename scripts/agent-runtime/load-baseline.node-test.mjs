import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

for (const [failSend, tokenAuth, transientRead] of [[false, false, false], [true, false, false], [false, true, false], [false, false, true]]) {
  test(`baseline records outcomes and cleans only its created sessions, send failure=${failSend}, token auth=${tokenAuth}, transient read=${transientRead}`, async () => {
    const directory = await mkdtemp(join(tmpdir(), "agent-baseline-"));
    const sessions = new Set();
    let created = 0;
    let deleted = 0;
    let failedReads = 0;
    const server = createServer(async (req, res) => {
      assert.equal(req.headers[tokenAuth ? "tk" : "x-api-key"], "test-only-key");
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const body = chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) : null;
      res.setHeader("Content-Type", "application/json");
      if (req.method === "POST" && req.url === "/api/assistant/sessions") {
        const id = `sample-${++created}`;
        sessions.add(id);
        res.end(JSON.stringify({ session: { id } }));
      } else if (req.method === "POST" && req.url.endsWith("/cancel")) {
        res.statusCode = 404;
        res.end("{}");
      } else if (req.method === "POST" && req.url.endsWith("/runs")) {
        assert.equal(typeof body.message, "string");
        res.statusCode = failSend ? 500 : 202;
        res.end("{}");
      } else if (req.method === "GET" && transientRead && failedReads++ === 0) {
        res.statusCode = 503;
        res.end('{"error":{"code":"UNAVAILABLE"}}');
      } else if (req.method === "GET") {
        res.end(JSON.stringify({ run: { status: "stopped", stopReason: "stop" }, details: [], usageUpdate: null }));
      } else if (req.method === "DELETE") {
        assert.equal(sessions.delete(req.url.split("/").at(-1)), true);
        deleted++;
        res.statusCode = 204;
        res.end();
      } else {
        res.statusCode = 404;
        res.end("{}");
      }
    });
    try {
      await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
      const scenario = join(directory, "scenario.json");
      const output = join(directory, "results.json");
      await writeFile(scenario, JSON.stringify({ agentId: "11111111-1111-4111-8111-111111111111", message: "Read-only task", label: "test" }));
      const child = spawn(process.execPath, ["scripts/agent-runtime/load-baseline.mjs", "--base-url",
        `http://127.0.0.1:${server.address().port}`, "--scenario", scenario, "--output", output,
        tokenAuth ? "--token-env" : "--api-key-env", "BASELINE_TEST_KEY", "--concurrency", failSend ? "1" : "1,5,15"], {
        env: { ...process.env, BASELINE_TEST_KEY: "test-only-key" }, stdio: ["ignore", "pipe", "pipe"],
      });
      let diagnostics = "";
      child.stderr.on("data", bytes => { diagnostics += bytes; });
      const code = await new Promise((resolve, reject) => {
        child.once("error", reject);
        child.once("close", resolve);
      });
      assert.equal(code, failSend ? 1 : 0, diagnostics);
      const text = await readFile(output, "utf8");
      assert.equal(text.includes("test-only-key"), false);
      const report = JSON.parse(text);
      assert.equal(report.batches.every(batch => failSend ? batch.failed === batch.concurrency : batch.completed === batch.concurrency), true);
      assert.equal(report.batches.every(batch => batch.samples.every(row => row.cleanupError === null)), true);
      assert.equal(created, failSend ? 1 : 21);
      assert.equal(deleted, created);
      assert.equal(sessions.size, 0);
      if (transientRead) {
        assert.equal(report.batches[0].samples[0].apiErrors.HTTP_503, 1);
        assert.equal(report.batches[0].samples[0].recoveredReadFailures, 1);
        assert.equal(report.batches[0].completed, 1);
      }
    } finally {
      await new Promise(resolve => server.close(resolve));
      await rm(directory, { recursive: true, force: true });
    }
  });
}
