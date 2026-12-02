#!/usr/bin/env node
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { resolveConnection } from "../shared/connection.mjs";

const enc = encodeURIComponent;
const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const [command, raw = "{}"] = process.argv.slice(2);
try {
  const input = JSON.parse(raw);
  if (!input || typeof input !== "object" || Array.isArray(input)) throw new Error("Expected a JSON object");
  const required = (key) => { if (typeof input[key] !== "string" || !input[key]) throw new Error(`${key} is required`); return enc(input[key]); };
  let endpoint, method = "GET", body;
  if (command === "resolve") { endpoint = "/resolve"; method = "POST"; body = { target: input }; }
  else if (command === "query") { endpoint = "/query"; method = "POST"; body = input; }
  else if (command === "logs") {
    const { service, ...query } = input;
    if (!["workbench", "ontology", "agent-runtime"].includes(service)) throw new Error("Unknown service");
    endpoint = `/logs/${service}?${new URLSearchParams({ limit: 20, ...query })}`;
  } else if (["session", "run", "artifact"].includes(command)) {
    if (!["workbench", "ontology"].includes(input.owner)) throw new Error("Unknown owner");
    endpoint = `/runtime/${input.owner}/sessions/${required("sessionId")}`;
    if (command === "run") endpoint += `/runs/${required("runId")}`;
    if (command === "artifact") endpoint += `/artifacts/${required("artifactId")}${input.content ? "/content" : ""}`;
  } else if (["config", "health", "metadata"].includes(command)) endpoint = `/${command}?${new URLSearchParams(input)}`;
  else if (command === "knowledge") endpoint = input.path ? `/knowledge/content?path=${enc(input.path)}` : "/knowledge";
  else throw new Error("Use resolve, logs, session, run, artifact, config, health, metadata, query or knowledge");
  const conn = await resolveConnection("diagnosis-evidence", {
    cwd: process.cwd(),
    skillDir,
    defaultLanguage: null,
    requireAuth: false,
  });
  const response = await fetch(conn.baseUrl + endpoint, {
    method,
    headers: { "Content-Type": "application/json", ...conn.headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) { const error = await response.json().catch(() => null); throw new Error(`${response.status} ${error?.error?.code ?? "EVIDENCE_UNAVAILABLE"}: ${error?.error?.message ?? "Evidence unavailable"}`); }
  if (command === "artifact" && input.content && input.out) {
    const out = input.out;
    if (typeof out !== "string" || !out.startsWith("work/") || out.includes("\\") || out.split("/").includes("..")) throw new Error("Artifact output must be a relative work/ file");
    await mkdir(path.dirname(out), { recursive: true });
    const bytes = new Uint8Array(await response.arrayBuffer());
    await writeFile(out, bytes);
    console.log(JSON.stringify({ artifactId: input.artifactId, path: out, size: bytes.length }));
  } else {
    const text = await response.text();
    if (text.length <= 30000) console.log(text);
    else console.log(JSON.stringify({ source: { command, input }, abbreviated: true, totalCharacters: text.length, shownCharacters: 30000, preview: text.slice(0, 30000), note: "Output abbreviated. Narrow the query; this preview does not cover all evidence." }));
  }
} catch (error) { console.error(error.message); process.exitCode = 1; }
