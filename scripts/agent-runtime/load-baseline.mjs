import { randomUUID } from "node:crypto";
import { readFile, writeFile } from "node:fs/promises";
import { parseArgs } from "node:util";
import { setTimeout as delay } from "node:timers/promises";

const { values } = parseArgs({ options: {
  "base-url": { type: "string" },
  scenario: { type: "string" },
  output: { type: "string" },
  concurrency: { type: "string", default: "1,5,15" },
  "timeout-seconds": { type: "string", default: "1800" },
  "api-key-env": { type: "string", default: "ONTOMATO_API_KEY" },
  "token-env": { type: "string" },
  "read-retries": { type: "string", default: "3" },
  help: { type: "boolean" },
} });

if (values.help) {
  console.log("node scripts/agent-runtime/load-baseline.mjs --base-url http://127.0.0.1:8080 --scenario /path/to/scenario.json --output /path/to/results.json [--concurrency 1,5,15] [--timeout-seconds 1800] [--api-key-env ONTOMATO_API_KEY | --token-env ONTOMATO_TK]");
  console.log('Scenario JSON requires {"agentId":"<UUID>","message":"<read-only task>","label":"simple-query"}. Each sample creates and deletes its own conversation.');
  process.exit(0);
}
if (!values["base-url"] || !values.scenario || !values.output) throw new Error("base-url, scenario and output are required");
const base = new URL(values["base-url"]);
if (!["http:", "https:"].includes(base.protocol) || base.username || base.password || base.search || base.hash)
  throw new Error("Use an HTTP(S) base URL without credentials, query or fragment");
const credential = process.env[values["token-env"] ?? values["api-key-env"]];
if (!credential) throw new Error("The selected authentication environment variable is empty");
const authentication = values["token-env"] ? { tk: credential } : { "X-API-Key": credential };
const scenario = JSON.parse(await readFile(values.scenario, "utf8"));
if (typeof scenario.agentId !== "string" || !/^[0-9a-f-]{36}$/i.test(scenario.agentId)
  || typeof scenario.message !== "string" || !scenario.message.trim()
  || typeof scenario.label !== "string" || !scenario.label.trim()) throw new Error("Invalid scenario");
const levels = values.concurrency.split(",").map(Number);
if (levels.some(n => !Number.isInteger(n) || n < 1 || n > 15)) throw new Error("Concurrency must be between 1 and 15");
const timeoutMs = Number(values["timeout-seconds"]) * 1000;
if (!Number.isFinite(timeoutMs) || timeoutMs < 1000) throw new Error("Invalid timeout-seconds");
const readRetries = Number(values["read-retries"]);
if (!Number.isInteger(readRetries) || readRetries < 0 || readRetries > 10) throw new Error("Invalid read-retries");

async function request(path, { method = "GET", body, idempotencyKey, signal } = {}) {
  const response = await fetch(`${base.href.replace(/\/$/, "")}/api/assistant${path}`, {
    method, redirect: "error", signal: signal ?? AbortSignal.timeout(30000),
    headers: { ...authentication, "Content-Type": "application/json", ...(idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {}) },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  if (!response.ok) {
    await response.body?.cancel();
    throw new Error(`HTTP_${response.status}`);
  }
  return response.status === 204 ? null : response.json();
}

async function readSnapshot(path, signal, diagnostics) {
  const started = performance.now();
  for (let attempt = 0; ; attempt++) {
    try {
      const snapshot = await request(path, { signal });
      if (attempt) {
        diagnostics.recoveredReadFailures += attempt;
        diagnostics.readRecoveryMs += Math.round(performance.now() - started);
      }
      return snapshot;
    } catch (failure) {
      const code = /^HTTP_\d+$/.test(failure.message) ? failure.message : "TRANSPORT_ERROR";
      diagnostics.apiErrors[code] = (diagnostics.apiErrors[code] ?? 0) + 1;
      const transient = failure instanceof TypeError || /^HTTP_(429|502|503|504)$/.test(failure.message);
      if (!transient || attempt >= readRetries || signal.aborted) throw failure;
      await delay(250 * 2 ** attempt, undefined, { signal });
    }
  }
}

const shutdown = new AbortController();
process.once("SIGINT", () => shutdown.abort());
process.once("SIGTERM", () => shutdown.abort());

async function sample(index) {
  const started = performance.now();
  const signal = AbortSignal.any([shutdown.signal, AbortSignal.timeout(timeoutMs)]);
  const runId = randomUUID();
  let sessionId;
  let admittedMs = null;
  let snapshot;
  let error;
  let cleanupError = null;
  const diagnostics = { apiErrors: {}, recoveredReadFailures: 0, readRecoveryMs: 0 };
  try {
    const created = await request("/sessions", { method: "POST", body: { agentId: scenario.agentId }, idempotencyKey: randomUUID(), signal });
    sessionId = created.session.id;
    await request(`/sessions/${sessionId}/runs`, { method: "POST", body: { message: scenario.message }, idempotencyKey: runId, signal });
    admittedMs = Math.round(performance.now() - started);
    do {
      snapshot = await readSnapshot(`/sessions/${sessionId}/runs/${runId}`, signal, diagnostics);
      if (snapshot.run.status === "stopped") break;
      await delay(2000, undefined, { signal });
    } while (!signal.aborted);
  } catch (failure) {
    if (admittedMs === null && /^HTTP_\d+$/.test(failure.message))
      diagnostics.apiErrors[failure.message] = (diagnostics.apiErrors[failure.message] ?? 0) + 1;
    error = shutdown.signal.aborted ? "CANCELLED" : signal.aborted ? "TIMEOUT" : /^HTTP_\d+$/.test(failure.message) ? failure.message : "REQUEST_FAILED";
  }
  const elapsedMs = Math.round(performance.now() - started);
  if (sessionId) {
    try {
      if (snapshot?.run.status !== "stopped") {
        await request(`/sessions/${sessionId}/runs/${runId}/cancel`, { method: "POST" }).catch(failure => {
          if (failure.message !== "HTTP_404") throw failure;
        });
      }
      await request(`/sessions/${sessionId}`, { method: "DELETE" });
    } catch {
      cleanupError = "CLEANUP_FAILED";
    }
  }
  return {
    index, sessionId: sessionId ?? null, runId, elapsedMs, admittedMs,
    outcome: error ?? (snapshot?.run.stopReason === "stop" ? "completed" : "failed"),
    stopReason: snapshot?.run.stopReason ?? null,
    runError: snapshot?.run.errorMessage ?? null,
    timings: snapshot?.details?.find(entry => entry.detail.category === "performance")?.detail.timings ?? null,
    usage: snapshot?.usageUpdate ?? null,
    answer: (snapshot?.messages ?? []).filter(entry => entry.message.role === "assistant")
      .flatMap(entry => entry.message.content.filter(part => part.type === "text").map(part => part.text)).join("\n"),
    ...diagnostics, cleanupError,
  };
}

function percentile(samples, field, quantile) {
  const numbers = samples.map(row => row[field]).filter(value => typeof value === "number").sort((a, b) => a - b);
  return numbers.length ? numbers[Math.ceil(quantile * numbers.length) - 1] : null;
}
const report = { recordedAt: new Date().toISOString(), label: scenario.label, batches: [] };
for (const concurrency of levels) {
  if (shutdown.signal.aborted) break;
  const samples = await Promise.all(Array.from({ length: concurrency }, (_, index) => sample(index)));
  const completed = samples.filter(row => row.outcome === "completed");
  const batch = {
    concurrency, completed: completed.length, failed: samples.length - completed.length,
    completedP50Ms: percentile(completed, "elapsedMs", 0.5),
    completedP95Ms: percentile(completed, "elapsedMs", 0.95),
    admissionP95Ms: percentile(samples, "admittedMs", 0.95),
    apiErrorCount: samples.reduce((sum, row) => sum + Object.values(row.apiErrors).reduce((total, count) => total + count, 0), 0),
    recoveredReadFailures: samples.reduce((sum, row) => sum + row.recoveredReadFailures, 0), samples,
  };
  report.batches.push(batch);
  await writeFile(values.output, JSON.stringify(report, null, 2) + "\n", { mode: 0o600 });
  console.log(JSON.stringify({ concurrency, completed: batch.completed, failed: batch.failed, completedP95Ms: batch.completedP95Ms }));
}
if (report.batches.some(batch => batch.failed || batch.samples.some(row => row.cleanupError))) process.exitCode = 1;
