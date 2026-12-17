#!/usr/bin/env node
// CLI for ontoplato-app-builder: application definition, entry registration, preview, workspace, and agent delegation.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  agentChannelCommand,
  inferDefaultLanguage,
  isPlatformCallbackMode,
  resolveConnection,
} from "../shared/client.mjs";
import { domainApplicationIconChoices, panelRegistrationClient } from "../app-builder/panel-registration.mjs";
import { currentSdkClient } from "../app-builder/current-sdk.mjs";
import { registerPanelWorkspace } from "../app-builder/panel-check.mjs";

const SKILL_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function die(message) {
  console.error(message);
  process.exit(1);
}

function readInput(arg) {
  if (arg.startsWith("@")) return fs.readFileSync(arg.slice(1), "utf8");
  return arg;
}

function takeOption(argv, name) {
  const i = argv.indexOf(name);
  if (i < 0) return null;
  if (argv[i + 1] == null) die(`${name} requires a value`);
  const value = argv[i + 1];
  argv.splice(i, 2);
  return value;
}

function headers(api) {
  return { ...(api.workbenchHeaders ?? api.ontologyHeaders ?? {}) };
}

function ontologyHeaders(api) {
  return { ...(api.ontologyHeaders ?? api.workbenchHeaders ?? {}) };
}

function send(api, method, backendPath, body) {
  const h = ontologyHeaders(api);
  let payload;
  if (body !== undefined) {
    h["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  return fetch(`${api.ontologyUrl}${backendPath}`, {
    method,
    headers: h,
    body: payload,
    redirect: "error",
  });
}

async function readJson(res) {
  const text = await res.text();
  if (!res.ok) throw new Error(`${res.status}\n${text}`);
  const json = JSON.parse(text);
  if (json?.success === false || json?.error) {
    const detail = json.message ?? json.error?.message ?? json.error;
    throw new Error(json.code ? `${json.code}: ${detail}` : detail);
  }
  return json;
}

async function requestJson(api, method, backendPath, body) {
  return readJson(await send(api, method, backendPath, body));
}

function printData(json) {
  if (typeof json.data === "string") console.log(json.data);
  else console.log(JSON.stringify(json.data, null, 2));
}

async function workbench(api, method, endpoint, body, decode = readJson) {
  return decode(await fetch(`${api.envUrl}/api${endpoint}`, {
    method,
    headers: { ...headers(api), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
  }));
}

const print = value => console.log(JSON.stringify(value, null, 2));

function isPlatformAuthoring() {
  return isPlatformCallbackMode("authoring") || Boolean(process.env.ONTOMATO_EXECUTION_CALLBACK);
}

async function readPlatformTypeTable(api, checks) {
  const table = checks.platformTypeTableResponseSchema.parse(await workbench(api, "GET", "/app-builder/type-table"));
  for (const { id, reason, objectType } of table.unavailableActions ?? []) {
    const record = objectType === undefined ? id : `${id} (${objectType})`;
    console.error(`Action ${record} is unavailable. ${reason}`);
  }
  if (table.customerTypesUnavailable) {
    console.error(`Customer type catalogue is unavailable. ${table.customerTypesUnavailable.reason}`);
  }
  return table;
}

async function loadDomainComponentDeclaration(api, id) {
  const result = await workbench(
    api,
    "GET",
    `/domain-components/${encodeURIComponent(id)}`,
    undefined,
    response => (response.status === 404 ? null : readJson(response)),
  );
  return result?.component.declaration;
}

async function sdkCommand(api, args) {
  if (args[0] !== "icons" || args.length !== 1) die("sdk requires icons (for other sdk commands use ontoplato-panel-builder)");
  const sdk = currentSdkClient({ workbenchUrl: api.envUrl, headers: headers(api) });
  return print(domainApplicationIconChoices(await sdk.check(await sdk.current())));
}

async function panelCommand(api, workspaceId, [command, ...args]) {
  if (command === "applications" && args.length === 0) {
    return printData(await requestJson(api, "GET", "/platform/applications?purpose=navigation"));
  }
  if (command === "preview" && args.length === 1) {
    if (!workspaceId) die("Panel preview requires --workspace <id>");
    const query = new URLSearchParams({ ref: args[0] });
    return print(await workbench(api, "GET", `/workspaces/${encodeURIComponent(workspaceId)}/panel-candidate?${query}`));
  }
  if (command === "register") {
    const materialPath = takeOption(args, "--material") ?? undefined;
    if (args.length !== 1) die("panel register requires one workspace directory or registration object");
    const connection = { workbenchUrl: api.envUrl, ontologyUrl: api.ontologyUrl, headers: headers(api) };
    const client = panelRegistrationClient(connection);
    const report = (kind, id, details) => {
      console.log(`${kind} ${id}`);
      if (details?.recoveredUpdate) console.log(`Updated projection ${id}`);
    };
    const [source] = args;
    if (source.startsWith("@") || source.trimStart().startsWith("{")) {
      if (materialPath !== undefined) die("--material applies to workspace registration");
      return client.register(JSON.parse(readInput(source)), report);
    }
    const sdk = currentSdkClient(connection);
    const release = await sdk.current();
    const checks = await sdk.check(release);
    return registerPanelWorkspace(
      source,
      materialPath,
      checks,
      client,
      report,
      async () => {
        const [catalogue, typeTable] = await Promise.all([sdk.components(release), readPlatformTypeTable(api, checks)]);
        return { catalogue, typeTable };
      },
      name => sdk.componentPackage(name, checks),
      id => loadDomainComponentDeclaration(api, id),
      undefined,
      ids => sdk.domainComponentPackages(ids, checks),
    );
  }
  if (command === "delete") {
    const [kind, id] = args;
    if (args.length !== 2 || kind !== "application") {
      die("panel delete application <id> (to delete a panel use ontoplato-panel-builder)");
    }
    const client = panelRegistrationClient({ workbenchUrl: api.envUrl, ontologyUrl: api.ontologyUrl, headers: headers(api) });
    const result = await client.deleteApplication(id);
    return print({ kind, id, ...result });
  }
  if (command === "uses" && args.length === 1) {
    return printData(await requestJson(api, "GET", `/platform/applications/${encodeURIComponent(args[0])}/panel-uses`));
  }
  die("panel requires applications, uses <applicationId>, preview <working|commit> [--workspace <id>], register <directory|json|@file>, or delete application <id>");
}

function sourceFiles(directory) {
  const files = [];
  function visit(relative) {
    for (const entry of fs.readdirSync(path.join(directory, relative), { withFileTypes: true })) {
      if (entry.name === ".git") continue;
      const name = path.posix.join(relative, entry.name);
      if (entry.isDirectory()) visit(name);
      else if (entry.isFile()) files.push({ path: name, encoding: "base64", content: fs.readFileSync(path.join(directory, name)).toString("base64") });
      else throw new Error(`Source must contain regular files: ${name}`);
    }
  }
  visit("");
  return files;
}

async function workspaceCommand(api, [command, ...args]) {
  const query = value => new URLSearchParams(value ? JSON.parse(readInput(value)) : {}).toString();
  if (command === "list") return print(await workbench(api, "GET", `/workspaces?${query(args[0])}`));
  if (command === "create") {
    if (args.length !== 1) die("workspace create requires a name");
    return print(await workbench(api, "POST", "/workspaces", { name: args[0] }));
  }
  if (!args[0]) die("workspace requires an id");
  const base = `/workspaces/${encodeURIComponent(args[0])}`;
  if (["get", "tree", "commits", "sessions"].includes(command))
    return print(await workbench(api, "GET", `${base}${command === "get" ? "" : `/${command}`}?${query(args[1])}`));
  if (command === "content") {
    if (!args[1]) die("workspace content requires a path");
    const params = new URLSearchParams({ path: args[1], ...(args[2] ? { commit: args[2] } : {}) });
    const response = await fetch(`${api.envUrl}/api${base}/files/content?${params}`, { headers: headers(api), redirect: "error" });
    if (!response.ok) die(`${response.status}\n${await response.text()}`);
    process.stdout.write(Buffer.from(await response.arrayBuffer()));
    return;
  }
  if (command === "diff") {
    if (args.length !== 3) die("workspace diff requires id, from and to");
    return print(await workbench(api, "GET", `${base}/diff?${new URLSearchParams({ from: args[1], to: args[2] })}`));
  }
  if (command === "delete") {
    const response = await fetch(`${api.envUrl}/api${base}`, { method: "DELETE", headers: headers(api), redirect: "error" });
    if (!response.ok) die(`${response.status}\n${await response.text()}`);
    return;
  }
  if (command === "import") {
    const message = takeOption(args, "--message");
    if (args.length !== 2 || !message) die("workspace import requires id, directory and --message");
    return print(await workbench(api, "POST", `${base}/import`, { files: sourceFiles(path.resolve(args[1])), message }));
  }
  if (command === "restore" || command === "rename") {
    if (args.length !== 2) die(`workspace ${command} requires id and ${command === "restore" ? "commit" : "name"}`);
    return print(await workbench(api, command === "restore" ? "POST" : "PATCH", `${base}${command === "restore" ? "/restore" : ""}`,
      command === "restore" ? { commit: args[1] } : { name: args[1] }));
  }
  usage();
}

function usage() {
  die(`usage: scripts/ontomato.mjs [--lang <tag>] <command>
  sdk icons
  panel applications
  panel uses <applicationId>
  panel preview <working|commit> [--workspace <id>]
  panel register <directory>                                  # publish an application directory outside the platform
  panel register <directory> --material <registration file>    # legacy single-panel material only
  panel register <json|@file>                                  # legacy single-panel material only
  panel delete application <id>
  workspace list [<page json|@file>]
  workspace create <name>
  workspace get|tree|commits|sessions <id> [<query json|@file>]
  workspace content <id> <path> [<commit>]
  workspace diff <id> <from> <to|working>
  workspace rename <id> <name>
  workspace delete <id>
  workspace import <id> <directory> --message <text>
  workspace restore <id> <commit>
  agent <...>`);
}

async function resolveWorkspace(api, workspaceId) {
  if (workspaceId || !isPlatformAuthoring()) return workspaceId;
  return (await workbench(api, "GET", "/app-builder/workspace")).workspaceId;
}

async function main() {
  const argv = process.argv.slice(2);
  const lang = takeOption(argv, "--lang") ?? inferDefaultLanguage({ skillDir: SKILL_DIR });
  const explicitWorkspaceId = takeOption(argv, "--workspace");
  const cmd = argv[0];
  if (!cmd || cmd === "--help") return usage();
  if (cmd === "agent" && (isPlatformCallbackMode("agent") || process.env.ONTOMATO_SKILL_SCENARIO === "platform")) {
    return agentChannelCommand({}, argv.slice(1));
  }
  const knownCommands = new Set(["sdk", "panel", "workspace", "agent"]);
  if (!knownCommands.has(cmd)) die(`Unknown command: ${cmd}`);
  function requiredChannels() {
    if (["sdk", "workspace"].includes(cmd)) return ["workbench"];
    if (cmd === "panel") return ["workbench", "ontology"];
    return ["ontology"];
  }
  let sharedEnv = process.env;
  let workbenchConn = null;
  let ontologyConn = null;
  for (const channel of requiredChannels()) {
    const conn = await resolveConnection(channel, {
      env: sharedEnv,
      cwd: process.cwd(),
      skillDir: SKILL_DIR,
      defaultLanguage: lang,
      requireAuth: false,
    });
    if (channel === "workbench") workbenchConn = conn;
    else if (channel === "ontology") ontologyConn = conn;
    if (conn.mode === "external" && conn.headers.tk && !sharedEnv.ONTOMATO_TK && !sharedEnv.ONTOMATO_API_KEY) {
      sharedEnv = { ...sharedEnv, ONTOMATO_TK: conn.headers.tk };
    }
  }
  const api = {
    lang,
    envUrl: workbenchConn?.baseUrl ?? "",
    ontologyUrl: ontologyConn?.baseUrl ?? "",
    workbenchHeaders: workbenchConn?.headers ?? {},
    ontologyHeaders: ontologyConn?.headers ?? {},
  };
  const needsWorkspace = cmd === "panel" && argv[1] === "preview";
  const workspaceId = needsWorkspace ? await resolveWorkspace(api, explicitWorkspaceId) : explicitWorkspaceId;
  if (cmd === "sdk") return sdkCommand(api, argv.slice(1));
  if (cmd === "panel") return panelCommand(api, workspaceId, argv.slice(1));
  if (cmd === "workspace") return workspaceCommand(api, argv.slice(1));
  if (cmd === "agent") return agentChannelCommand(api, argv.slice(1), () => ontologyHeaders(api));
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
