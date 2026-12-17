#!/usr/bin/env node
// Standalone CLI for ontoplato-capability-builder: Action, MetricView, and Function maintenance.
import { executeStandaloneAction } from "../shared/action-execution.mjs";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  inferDefaultLanguage,
  isPlatformCallbackMode,
  resolveConnection,
} from "../shared/client.mjs";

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

function takeFlag(argv, name) {
  const i = argv.indexOf(name);
  if (i < 0) return false;
  argv.splice(i, 1);
  return true;
}

function ontologyHeaders(api) {
  return { ...(api.ontologyHeaders ?? {}) };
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

const print = value => console.log(JSON.stringify(value, null, 2));

function printData(json) {
  if (typeof json.data === "string") console.log(json.data);
  else console.log(JSON.stringify(json.data, null, 2));
}

function isPlatformAuthoring() {
  return isPlatformCallbackMode("authoring") || Boolean(process.env.ONTOMATO_EXECUTION_CALLBACK);
}

async function withAuthoring(api, kind, work) {
  if (isPlatformAuthoring()) {
    const authoring = await resolveConnection("authoring", { defaultLanguage: api.lang });
    return work(async (operation, input) => readJson(await fetch(`${authoring.baseUrl}/${kind}/${operation}`, {
      method: input === undefined ? "GET" : "POST",
      headers: {
        "Content-Type": "application/json",
        ...authoring.headers,
      },
      body: input === undefined ? undefined : JSON.stringify(input),
      redirect: "error",
    })));
  }

  const root = "/ontology/ai/generation";
  const { runId } = await requestJson(api, "POST", `${root}/gates`, { kind: kind === "action" ? "action" : "metric" });
  try {
    return await work((operation, input = {}) =>
      requestJson(api, "POST", `${root}/${runId}/authoring/${kind}/${operation}`, input));
  } finally {
    await requestJson(api, "POST", `${root}/${runId}/close`, {});
  }
}

// Who may use a definition after its first publication: only me (self), all domain members, or one object policy.
function publicationAccess(value) {
  if (value === "self") return { kind: "self" };
  if (value === "domain") return { kind: "domain" };
  const policyId = value.startsWith("policy:") ? value.slice("policy:".length) : "";
  if (!policyId) die("--access requires self, domain, or policy:<policyId>");
  return { kind: "policy", policyId };
}

async function runAuthorTest(author, input) {
  const { result } = await author("test", input);
  if (result.error) throw new Error(result.error);
}

async function generateMetricView(api, args) {
  const save = takeFlag(args, "--save");
  if (args.length !== 1) die("Usage: metric-view generate [--save] <definition JSON or @file>");
  const definition = JSON.parse(readInput(args[0]));
  const accepted = await withAuthoring(api, "metric-view", async author => {
    const { files, parameters = [], returnDef } = definition.function;
    const columnLabels = returnDef?.columnLabels;
    await runAuthorTest(author, { files, parameters, columnLabels });
    for (const binding of definition.bindings ?? []) {
      await runAuthorTest(author, {
        files,
        parameters: parameters.map(parameter => ({ ...parameter, value: binding.parameters[parameter.name] })),
        columnLabels,
      });
    }
    return (await author("adopt", { definition })).definition;
  });
  if (save) {
    printData(await requestJson(api, "POST", "/metricView/save", accepted));
  } else {
    print(accepted);
  }
}

async function trialAction(api, args) {
  const sample = takeOption(args, "--sample");
  const parameters = takeOption(args, "--parameters");
  if (args.length !== 1) {
    die("Usage: action trial <id> [--sample <JSON or @file>] [--parameters <JSON or @file>]");
  }
  const body = { id: args[0] };
  if (sample !== null) body.sample = JSON.parse(readInput(sample));
  if (parameters !== null) body.parameters = JSON.parse(readInput(parameters));
  const response = await requestJson(api, "POST", "/action/trial", body);
  printData(response);
  if (response.data?.passed === false) process.exitCode = 1;
}

async function assetCommand(api, prefix, argv) {
  const sub = argv[0];
  const rest = argv.slice(1);
  if (sub === "context") {
    if (rest.length) die(`Usage: ${prefix === "action" ? "action" : "metric-view"} context`);
    const kind = prefix === "action" ? "action" : "metric-view";
    return print(await withAuthoring(api, kind, author => author("context")));
  }
  if (sub === "generate" && prefix === "metricView") return generateMetricView(api, rest);
  if (sub === "trial" && prefix === "action") return trialAction(api, rest);
  if (sub === "execute") {
    const bindingId = prefix === "metricView" ? takeOption(rest, "--binding") : null;
    const files = [];
    if (prefix === "action") {
      for (
        let f = takeOption(rest, "--file");
        f != null;
        f = takeOption(rest, "--file")
      )
        files.push(f);
    }
    if (rest[0] == null) die(`${prefix} execute requires an id`);
    // A MetricView or Action without parameters is called with an empty parameter object.
    const param = rest[1] == null ? {} : JSON.parse(readInput(rest[1]));
    if (prefix === "action") {
      const out = await executeStandaloneAction(api.ontologyUrl, ontologyHeaders(api), rest[0], param, files);
      if (!out.ok) die(out.message);
      printData(out);
      return;
    }
    printData(
      await requestJson(api, "POST", `/${prefix}/execute`, {
        id: rest[0],
        param,
        ...(bindingId ? { bindingId } : {}),
      }),
    );
    return;
  }
  if (sub === "find") {
    if (rest[0] == null) die(`${prefix} find requires a class name`);
    const body = { className: rest[0] };
    if (rest.length > 1) body.question = rest.slice(1).join(" ");
    printData(await requestJson(api, "POST", `/${prefix}/find`, body));
    return;
  }
  if (sub === "get") {
    if (rest[0] === "--name") {
      if (rest.length !== 2 || !rest[1].trim()) die("get --name requires one published name");
      const { data } = await requestJson(api, "POST", `/${prefix}/queryList`, { status: "PUBLISHED" });
      const matches = data.filter(item => item.name === rest[1]);
      if (!matches.length) die(`No visible published ${prefix} named "${rest[1]}".`);
      if (matches.length > 1) die(`Multiple matches. Use get <id>: ${JSON.stringify(matches.map(item => item.id))}`);
      return print(matches[0]);
    }
    if (rest[0] == null) die(`${prefix} get requires an id`);
    printData(
      await requestJson(api, "POST", `/${prefix}/queryById`, { id: rest[0] }),
    );
    return;
  }
  if (sub === "save") {
    if (rest[0] == null) die(`${prefix} save requires a JSON definition`);
    printData(await requestJson(api, "POST", `/${prefix}/save`, JSON.parse(readInput(rest[0]))));
    return;
  }
  if (sub === "publish" || (sub === "retire" && prefix === "action")) {
    const status = sub === "retire" ? "UNUSED" : "PUBLISHED";
    const access = sub === "publish" && prefix === "metricView" ? takeOption(rest, "--access") : null;
    if (rest.length !== 1) {
      if (sub === "retire") die("Usage: action retire <id>");
      die(prefix === "action" ? "Usage: action publish <id>" : "Usage: metric-view publish <id> [--access self|domain|policy:<policyId>]");
    }
    const body = { ids: rest, status };
    if (access !== null) body.publicationAccess = publicationAccess(access);
    const response = await requestJson(api, "POST", `/${prefix}/setStatus`, body);
    const [item] = response.data.items;
    if (item.outcome !== "success") throw new Error(`${item.code ?? item.outcome}: ${item.error.message}`);
    print(item.data);
    return;
  }
  if (sub === "delete") {
    if (rest[0] == null) die(`${prefix} delete requires an id`);
    await requestJson(api, "POST", `/${prefix}/delete`, { id: rest[0] });
    console.log("ok");
    return;
  }
  usage();
}

async function functionCommand(api, [command, ...args]) {
  if (command === "list") return printData(await requestJson(api, "POST", "/function/queryList", args[0] ? JSON.parse(readInput(args[0])) : {}));
  if (args.length !== 1) die("function get/save/delete requires one id or definition");
  if (command === "get") return printData(await requestJson(api, "POST", "/function/queryById", { id: args[0] }));
  if (command === "save") return printData(await requestJson(api, "POST", "/function/save", JSON.parse(readInput(args[0]))));
  if (command === "delete") return print(await requestJson(api, "POST", "/function/delete", { id: args[0] }));
  usage();
}

function usage() {
  die(`usage: scripts/capability.mjs [--lang <tag>] <command>
  function list [<filter json|@file>]
  function get <id>
  function save <definition json|@file>
  function delete <id>
  metric-view context
  metric-view generate [--save] <definition JSON or @file>
  metric-view execute <id> [<param json|@file>] [--binding <id>]
  metric-view find <class> [<question>]
  metric-view get <id> | get --name <published name>
  metric-view save <json|@file>
  metric-view publish <id> [--access self|domain|policy:<policyId>]   # optional; defaults to self on first publication
  metric-view delete <id>
  action context
  action trial <id> [--sample <json|@file>] [--parameters <json|@file>]
  action find <class> [<question>]
  action get <id> | get --name <published name>
  action save <json|@file>
  action publish <id>
  action retire <id>
  action delete <id>
  action re-explain [--missing] [--id <id> ...]
  action execute <id> [<param json|@file>] [--file <path> ...]`);
}

async function main() {
  const argv = process.argv.slice(2);
  const lang = takeOption(argv, "--lang") ?? inferDefaultLanguage({ skillDir: SKILL_DIR });
  const cmd = argv[0];
  if (!cmd || cmd === "--help") return usage();
  if (!["function", "metric-view", "action"].includes(cmd)) die(`Unknown command: ${cmd}`);

  const platformAuthoringOnly = (
    (cmd === "metric-view" && (argv[1] === "context" || (argv[1] === "generate" && !argv.includes("--save"))))
    || (cmd === "action" && argv[1] === "context")
  ) && isPlatformCallbackMode("authoring");

  const ontologyConn = platformAuthoringOnly
    ? null
    : await resolveConnection("ontology", {
        env: process.env,
        cwd: process.cwd(),
        skillDir: SKILL_DIR,
        defaultLanguage: lang,
        requireAuth: false,
      });

  const api = {
    lang,
    ontologyUrl: ontologyConn?.baseUrl ?? "",
    ontologyHeaders: ontologyConn?.headers ?? {},
  };

  if (cmd === "function") return functionCommand(api, argv.slice(1));
  if (cmd === "action" && argv[1] === "re-explain") {
    const rest = argv.slice(2);
    const missing = takeFlag(rest, "--missing");
    const ids = [];
    for (
      let v = takeOption(rest, "--id");
      v != null;
      v = takeOption(rest, "--id")
    )
      ids.push(v);
    printData(
      await requestJson(api, "POST", "/action/re-explain", {
        ids,
        missingOnly: missing,
      }),
    );
    return;
  }
  if (cmd === "metric-view") return assetCommand(api, "metricView", argv.slice(1));
  if (cmd === "action") return assetCommand(api, "action", argv.slice(1));
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
