#!/usr/bin/env node
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { randomUUID } from "node:crypto";
import { ontologyQueryCommand, readJson } from "../shared/client.mjs";
import { resolveConnection } from "../shared/connection.mjs";

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

async function request(url, headers, body, extra = {}, signal) {
  const response = await fetch(url, {
    method: body === undefined ? "GET" : "POST",
    headers: { "content-type": "application/json", ...headers, ...extra },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
    signal,
  });
  if (response.status === 204) return null;
  const result = await response.json();
  if (!response.ok || result?.error) {
    const message = typeof result?.error === "string" ? result.error
      : (result?.error?.message ?? result?.message ?? `HTTP ${response.status}`);
    const error = new Error(message);
    error.status = response.status;
    const code = result?.error?.code ?? (typeof result?.code === "string" ? result.code : undefined);
    if (code) error.code = code;
    throw error;
  }
  return result;
}
async function originalBytes(url, headers, extra = {}) {
  const response = await fetch(url, { headers: { ...headers, ...extra }, redirect: "error" });
  const text = await response.text();
  if (!response.ok) throw new Error(`HTTP ${response.status}: ${text}`);
  return text;
}
function option(args, name) {
  const at = args.indexOf(name);
  if (at < 0) return undefined;
  const value = args[at + 1];
  if (value === undefined) throw new Error(`${name} requires a value`);
  args.splice(at, 2);
  return value;
}

async function recallMetrics(question) {
  const conn = await resolveConnection("ontology", {
    cwd: process.cwd(),
    skillDir,
    defaultLanguage: "en",
    requireAuth: false,
  });
  const signal = AbortSignal.timeout(3000);
  try {
    return await request(`${conn.baseUrl}/ontology/query/metrics/recall`, conn.headers, { question }, {}, signal);
  } catch (error) {
    if (signal.aborted) throw Object.assign(new Error("Published metric recall timed out"), { code: "RECALL_TIMEOUT" });
    throw error;
  }
}

async function runMetric(selector, question) {
  const conn = await resolveConnection("retrieval", {
    cwd: process.cwd(),
    skillDir,
    defaultLanguage: "en",
    requireAuth: false,
  });
  const isCallback = conn.mode === "callback";
  const key = randomUUID();
  const run = await request(
    isCallback ? conn.baseUrl : `${conn.baseUrl}/skill-runs`,
    conn.headers,
    isCallback ? { operation: "begin", key, input: { question } } : { question },
    isCallback ? {} : { "Idempotency-Key": key },
  );
  const retrieval = encodeURIComponent(run.id), retrievalRun = encodeURIComponent(run.runId);
  const runHeaders = { "X-Ontomato-Run-Id": run.runId };
  const named = (operation, extra) => ({ operation, retrievalId: run.id, retrievalRunId: run.runId, ...extra });
  await request(
    isCallback ? conn.baseUrl : `${conn.baseUrl}/${retrieval}/runs/${retrievalRun}/submit-metric`,
    conn.headers,
    isCallback ? named("submit-metric", { key, input: selector }) : selector,
    isCallback ? {} : { ...runHeaders, "Idempotency-Key": key },
  );
  const route = `${conn.baseUrl}/${retrieval}/runs/${retrievalRun}/outputs/${encodeURIComponent(key)}`;
  let state;
  do {
    state = await request(
      isCallback ? conn.baseUrl : route,
      conn.headers,
      isCallback ? named("status", { key }) : undefined,
      isCallback ? {} : runHeaders,
    );
    if (state.running) await new Promise((resolve) => setTimeout(resolve, 250));
  } while (state.running);
  if (state.error) throw new Error(JSON.stringify(state.error));
  const bytes = isCallback
    ? JSON.stringify(await request(conn.baseUrl, conn.headers, named("content", { key })))
    : await originalBytes(`${route}/content`, conn.headers, runHeaders);
  await request(
    isCallback ? conn.baseUrl : `${conn.baseUrl}/${retrieval}/skill-runs/${retrievalRun}/close`,
    conn.headers,
    isCallback ? named("close") : {},
  );
  return { key, dataset: state.dataset, bytes };
}

async function runMetricCommand(args) {
  const revision = option(args, "--revision"), question = option(args, "--question"),
    bindingId = option(args, "--binding"), params = option(args, "--params");
  if (args.length !== 1) throw new Error("run-metric requires one metric id");
  if (!revision || !question) throw new Error("run-metric requires --revision and --question");
  if (bindingId && params) throw new Error("--binding and --params are mutually exclusive");
  const { key, dataset, bytes } = await runMetric({ id: args[0], revision, ...(bindingId ? { bindingId } : {}),
    ...(params ? { parameters: readJson(params) } : {}) }, question);
  const target = `outputs/metrics/${key}.dataset.json`;
  const output = path.resolve(target), root = path.resolve(process.env.ONTOMATO_OUTPUT_DIR ?? "outputs");
  if (!output.startsWith(root + path.sep)) throw new Error("Write dataset files under outputs/");
  fs.mkdirSync(path.dirname(output), { recursive: true });
  fs.writeFileSync(output, bytes);
  console.log(JSON.stringify({ path: target, title: dataset.title, rowCount: dataset.rows.length,
    columns: dataset.columns, truncation: dataset.truncation ?? null,
    receiptId: dataset.execution.receiptId }));
}

function printSchema(schema) {
  const omitEmpty = (key, value) => {
    if (key === "classes" || key === "relationships") return value;
    if (value === null || value === "" || (typeof value === "object" && Object.keys(value).length === 0))
      return undefined;
    return value;
  };
  console.log(JSON.stringify(schema, omitEmpty));
}

const [command, ...args] = process.argv.slice(2);
const queryCommands = new Set(["dataset-desc", "classes", "schema", "relationships", "distinct-values", "execute-dsl", "metrics", "execute-metric", "knowledge"]);
const unknown = command !== "recall-metrics" && command !== "run-metric" && !queryCommands.has(command);
const usage = "Commands: dataset-desc, classes, schema, relationships, distinct-values, execute-dsl, metrics, execute-metric, knowledge, recall-metrics, run-metric";
const run = unknown ? async () => { throw new Error(usage); } : command === "recall-metrics" ? async () => {
  const question = args.join(" ");
  if (!question.trim()) throw new Error("recall-metrics requires a question");
  console.log(JSON.stringify(await recallMetrics(question)));
} : command === "run-metric" ? () => runMetricCommand(args)
  : async () => {
    const conn = await resolveConnection("ontology", {
      cwd: process.cwd(),
      skillDir,
      defaultLanguage: "en",
      requireAuth: false,
    });
    return ontologyQueryCommand(
      { ontologyUrl: conn.baseUrl },
      process.argv.slice(2),
      conn.headers,
      command === "schema" ? printSchema : undefined,
    );
  };
Promise.resolve().then(run).catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
