#!/usr/bin/env node
import { randomUUID } from "node:crypto";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { resolveConnection } from "../shared/connection.mjs";

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const definitionsPath = "/api/assistant/agent-definitions";
const connections = new Map();

function required(value, what) {
  if (!value) throw new Error(`${what} is required`);
  return value;
}

function getConnection(channel) {
  if (!connections.has(channel)) {
    connections.set(
      channel,
      resolveConnection(channel, {
        cwd: process.cwd(),
        skillDir,
        requireAuth: false,
      }),
    );
  }
  return connections.get(channel);
}

function reason(text) {
  try {
    const body = JSON.parse(text);
    return body.error?.message ?? body.message ?? text;
  } catch {
    return text;
  }
}

async function request(channel, method, route, body, extra = {}) {
  const conn = await getConnection(channel);
  const response = await fetch(`${conn.baseUrl}${route}`, {
    method,
    headers: { "Content-Type": "application/json", ...conn.headers, ...extra },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
  });
  const text = await response.text();
  if (!response.ok) throw new Error(`${response.status}: ${reason(text)}`);
  return text ? JSON.parse(text) : null;
}

const print = (value) => console.log(JSON.stringify(value, null, 2));

async function input(argument) {
  required(argument, "A JSON argument or @file");
  return argument.startsWith("@") ? readFile(argument.slice(1), "utf8") : argument;
}

async function form(argument) {
  const value = JSON.parse(await input(argument));
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("The form must be a JSON object");
  return value;
}

async function directWrite(command, args) {
  if (command === "create") return print(await request("workbench", "POST", definitionsPath, await form(args[0]), { "Idempotency-Key": randomUUID() }));
  const agentId = encodeURIComponent(required(args[0], "An agent id"));
  if (command === "update") {
    const changes = await form(args[1]);
    const route = `${definitionsPath}/${agentId}`;
    // PUT requires or defaults these fields. Let the owner preserve all other omitted fields,
    // especially skills: GET exposes only the caller's visible selection.
    const { name, description, icon, enabled, systemPrompt, modelSelection, classNames, enabledMcpServiceIds } =
      await request("workbench", "GET", route);
    return print(await request("workbench", "PUT", route, {
      name, description, icon, enabled, systemPrompt, modelSelection, classNames, enabledMcpServiceIds,
      ...changes,
    }));
  }
  await request("workbench", "DELETE", `${definitionsPath}/${agentId}`);
  console.log("ok");
}

async function listDefinitions() {
  const agents = [];
  let cursor = null;
  do {
    const route = cursor === null ? definitionsPath : `${definitionsPath}?${new URLSearchParams({ cursor })}`;
    const page = await request("workbench", "GET", route);
    agents.push(...page.agents);
    cursor = page.nextCursor;
    if (cursor !== null && typeof cursor !== "string") throw new Error("Invalid agent definition list cursor");
  } while (cursor !== null);
  return { agents };
}

async function main() {
  const [command, ...args] = process.argv.slice(2);
  if (command === "list") return print(await listDefinitions());
  if (command === "get") return print(await request("workbench", "GET", `${definitionsPath}/${encodeURIComponent(required(args[0], "An agent id"))}`));
  if (command === "skills") {
    const query = new URLSearchParams({ agentTarget: required(args[0], "An agent id or draft") });
    return print(await request("workbench", "GET", `/api/assistant/agent-skills?${query}`));
  }
  if (command === "models") return print((await request("ontology", "GET", "/model-options")).data);
  if (command === "execution-users")
    return print(await request("ontology", "GET", `/platform/agent-execution/options?${new URLSearchParams({ keyword: args[0] ?? "", pageNum: "1", pageSize: "100" })}`));
  if (["create", "update", "delete"].includes(command)) return directWrite(command, args);
  throw new Error("Use list, get, skills, models, execution-users, create, update or delete");
}

main().catch((error) => {
  console.error(error instanceof Error ? error.message : String(error));
  process.exitCode = 1;
});
