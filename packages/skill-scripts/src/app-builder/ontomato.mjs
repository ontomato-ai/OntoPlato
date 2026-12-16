#!/usr/bin/env node
// CLI for ontoplato-panel-builder: SDK inspection, custom domain components, projections, panels, scaffold, and check.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import {
  inferDefaultLanguage,
  resolveConnection,
} from "./client.mjs";
import { domainApplicationIconChoices, panelRegistrationClient } from "./panel-registration.mjs";
import { currentSdkClient, installedPanelSdk, readLocalComponentPackages } from "./current-sdk.mjs";
import { checkBuiltinPanelSource, checkPanelWorkspace, describePanelType } from "./panel-check.mjs";
import { managementPanel, writeManagementPanel } from "./panel-scaffold.mjs";

const SKILL_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

function die(message) {
  console.error(message);
  process.exit(1);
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

function headers(api) {
  return { ...(api.workbenchHeaders ?? api.ontologyHeaders ?? {}) };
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

async function workbench(api, method, endpoint, body, decode = readJson) {
  return decode(await fetch(`${api.envUrl}/api${endpoint}`, {
    method,
    headers: { ...headers(api), "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
    redirect: "error",
  }));
}

const print = value => console.log(JSON.stringify(value, null, 2));

async function sdkCommand(api, args) {
  const sdk = currentSdkClient({ workbenchUrl: api.envUrl, headers: headers(api) });
  if (args[0] === "current" && args.length === 1) return print(await sdk.current());
  if (args[0] === "icons" && args.length === 1) {
    return print(domainApplicationIconChoices(await sdk.check(await sdk.current())));
  }
  if (args[0] === "package" && args.length === 2) {
    const checks = await sdk.check(await sdk.current());
    return print(await sdk.componentPackage(args[1], checks));
  }
  if (args[0] !== "read" || args.length !== 2) die("sdk requires current, icons, package <name>, or read <relative path>");
  console.log(await (await sdk.read(await sdk.current(), args[1])).text());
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

const domainComponentPath = id => `/domain-components${id === undefined ? "" : "/" + encodeURIComponent(id)}`;

async function loadDomainComponentDeclaration(api, id) {
  const result = await workbench(
    api,
    "GET",
    domainComponentPath(id),
    undefined,
    response => (response.status === 404 ? null : readJson(response)),
  );
  return result?.component.declaration;
}

async function componentCommand(api, [command, ...args]) {
  if (command === "list") {
    const search = takeOption(args, "--search") ?? takeOption(args, "--q");
    const offset = takeOption(args, "--offset");
    const limit = takeOption(args, "--limit");
    if (args.length !== 0) die("component list [--search <text>] [--offset <n>] [--limit <n>]");
    const query = new URLSearchParams();
    if (search !== null) query.set("search", search);
    if (offset !== null) query.set("offset", offset);
    if (limit !== null) query.set("limit", limit);
    const suffix = query.size ? `?${query}` : "";
    return print(await workbench(api, "GET", `/component-catalogue${suffix}`));
  }
  const revision = takeOption(args, "--revision");
  if (command === "read" && args.length === 1) return print(await workbench(api, "GET", domainComponentPath(args[0])));
  if (command !== "register" || args.length !== 1) die("component list [--search <text>] [--offset <n>] [--limit <n>] | read <id> | register <directory> [--revision <number>]");
  const directory = args[0];
  const file = path.join(directory, "component.json");
  const { publicationAccess, ...definition } = JSON.parse(fs.readFileSync(file, "utf8"));
  delete definition.visibility;
  const template = fs.readFileSync(path.join(directory, "component.html"), "utf8");
  const moduleFile = path.join(directory, "component.mjs");
  const module = fs.existsSync(moduleFile) ? fs.readFileSync(moduleFile, "utf8") : undefined;
  const id = definition.declaration?.componentId;
  if (revision !== null && (!id || !Number.isSafeInteger(Number(revision)) || Number(revision) <= 0))
    die("Component update requires a saved component ID and a positive revision");
  const body = {
    ...definition,
    source: { template, module },
    ...(revision === null ? (publicationAccess ? { publicationAccess } : {}) : { revision: Number(revision) }),
  };
  const { component } = await workbench(api, revision === null ? "POST" : "PUT", domainComponentPath(revision === null ? undefined : id), body);
  if (!id) {
    definition.declaration.componentId = component.declaration.componentId;
    fs.writeFileSync(file, JSON.stringify({ ...definition, ...(publicationAccess ? { publicationAccess } : {}) }, null, 2) + "\n");
  }
  print({ componentId: component.declaration.componentId, revision: component.revision });
}

async function checkCurrentPanel(api, directory, materialPath) {
  const sdk = currentSdkClient({ workbenchUrl: api.envUrl, headers: headers(api) });
  const release = await sdk.current();
  const [checks, catalogue] = await Promise.all([sdk.check(release), sdk.components(release)]);
  const typeTable = await readPlatformTypeTable(api, checks);
  const lookup = (kind, id) => workbench(
    api,
    "GET",
    `/product-${kind}s/${encodeURIComponent(id)}`,
    undefined,
    async response => {
      if (response.status === 404) return null;
      try {
        return (await readJson(response))[kind];
      } catch (error) {
        throw new Error(`${kind} ${id}: ${error.message}`, { cause: error });
      }
    },
  );
  const registration = panelRegistrationClient({ workbenchUrl: api.envUrl, headers: headers(api) });
  const findChartSource = source => registration.findChartSource(source, checks);
  return print(await checkPanelWorkspace(directory, {
    checks,
    catalogue,
    version: release.version,
    digest: release.digest,
    typeTable,
    lookup,
    findChartSource,
    materialPath,
    loadPackage: async name => {
      try {
        return await sdk.componentPackage(name, checks);
      } catch (error) {
        if (/\b404\b/.test(error.message)) return null;
        throw error;
      }
    },
    loadDomainPackageComponents: ids => sdk.domainComponentPackages(ids, checks),
    checkDomainPackage: async pkgRef => {
      const result = await sdk.componentCatalogue({ search: pkgRef, limit: 200 }, checks);
      return (result.items ?? []).some(item => item.source === "domain-package" && item.packageRef === pkgRef);
    },
    loadDomainComponent: id => loadDomainComponentDeclaration(api, id),
  }));
}

async function panelCommand(api, [command, ...args]) {
  if (command === "type") {
    const readName = takeOption(args, "--read");
    const all = takeFlag(args, "--all");
    if (all ? args.length || readName !== null : args.length !== 1) {
      die("panel type <type-id> [--read <name>] or panel type --all");
    }
    const [id] = args;
    const sdk = currentSdkClient({ workbenchUrl: api.envUrl, headers: headers(api) });
    const checks = await sdk.check(await sdk.current());
    const typeTable = await readPlatformTypeTable(api, checks);
    if (all) return print(typeTable);
    try {
      return print(describePanelType(typeTable, id, readName));
    } catch (error) {
      die(error.message);
    }
  }
  if (command === "scaffold") {
    const id = takeOption(args, "--id") ?? undefined;
    const operations = [];
    const batches = [];
    for (const [flag, values] of [["--operation", operations], ["--batch", batches]]) {
      let operation = takeOption(args, flag);
      while (operation !== null) {
        values.push(operation);
        operation = takeOption(args, flag);
      }
    }
    if (args.length !== 2) die("panel scaffold <type> <new directory> [--id <application id>] [--operation <id>] [--batch <id>]");
    const [type, directory] = args;
    const sdk = currentSdkClient({ workbenchUrl: api.envUrl, headers: headers(api) });
    const release = await sdk.current();
    const [checks, catalogue] = await Promise.all([sdk.check(release), sdk.components(release)]);
    const typeTable = await readPlatformTypeTable(api, checks);
    const panel = managementPanel(type, checks, typeTable, { id, operations, batches });
    await writeManagementPanel(directory, panel, checks, { catalogue, typeTable });
    return print({ directory, entry: panel.entry });
  }
  if (command === "delete") {
    const [kind, id] = args;
    if (args.length !== 2 || kind !== "panel") {
      die("panel delete panel <id> (to delete an application use ontoplato-app-builder)");
    }
    const client = panelRegistrationClient({ workbenchUrl: api.envUrl, ontologyUrl: api.ontologyUrl, headers: headers(api) });
    const result = await client.deletePanel(id);
    return print({ kind, id, ...result });
  }
  if (command === "projections") {
    const query = new URLSearchParams();
    const q = takeOption(args, "--q") ?? takeOption(args, "--search");
    const componentId = takeOption(args, "--component");
    const objectType = takeOption(args, "--object-type");
    const scope = takeOption(args, "--scope");
    const sort = takeOption(args, "--sort");
    const limit = takeOption(args, "--limit");
    const cursor = takeOption(args, "--cursor");
    if (args.length > 0) {
      die("panel projections [--q <text>] [--component <componentId>] [--object-type <typeId>] [--scope all|mine|shared] [--sort updated|name] [--limit <n>] [--cursor <token>]");
    }
    if (q !== null) query.set("q", q);
    if (componentId !== null) query.set("componentId", componentId);
    if (objectType !== null) query.set("objectType", objectType);
    if (scope !== null) query.set("scope", scope);
    if (sort !== null) query.set("sort", sort);
    if (limit !== null) query.set("limit", limit);
    if (cursor !== null) query.set("cursor", cursor);
    const suffix = query.size ? `?${query}` : "";
    return print(await workbench(api, "GET", `/product-projections${suffix}`));
  }
  if ((command === "projection" || command === "get") && args.length === 1) {
    const collection = command === "projection" ? "projections" : "panels";
    return print(await workbench(api, "GET", `/product-${collection}/${encodeURIComponent(args[0])}`));
  }
  die("panel requires type <id> [--read <name>], type --all, delete panel <id>, projections [--q <text>] [--component <id>] [--object-type <typeId>], projection <id>, get <id>, scaffold <type> <directory>, or check <directory>");
}

function usage() {
  die(`usage: scripts/ontomato.mjs [--lang <tag>] <command>
  sdk current
  sdk icons
  sdk read <relative path, e.g. docs/components.md or docs/components/ObjectList.md>
  sdk package <name>
  component list [--search <text>] [--offset <n>] [--limit <n>]
  component read <id>
  component register <directory> [--revision <number>]
  panel type <id> [--read <name>]
  panel type --all
  panel delete panel <id>
  panel projections [--q <text>] [--component <componentId>] [--object-type <typeId>] [--scope all|mine|shared] [--sort updated|name] [--limit <n>] [--cursor <token>]
  panel projection <id>
  panel get <id>
  panel scaffold <type> <new directory> [--id <application id>] [--operation <id>] [--batch <id>]
  panel check <directory> [--material <registration file>] [--sdk-dir <installed SDK release directory> [--component-package <release directory>]... [--domain-component-package <release directory>]... [--type-table <file>]]
  panel check <platform panel directory> --builtin --sdk-dir <installed SDK release directory>`);
}

async function main() {
  const argv = process.argv.slice(2);
  const lang = takeOption(argv, "--lang") ?? inferDefaultLanguage({ skillDir: SKILL_DIR });
  const cmd = argv[0];
  if (!cmd || cmd === "--help") return usage();
  const checkingPanel = cmd === "panel" && argv[1] === "check";
  const builtin = checkingPanel && takeFlag(argv, "--builtin");
  const sdkDirectory = checkingPanel ? takeOption(argv, "--sdk-dir") : null;
  const materialPath = checkingPanel ? takeOption(argv, "--material") ?? undefined : undefined;
  const typeTablePath = checkingPanel ? takeOption(argv, "--type-table") : null;
  const packageDirectories = [];
  const domainPackageDirectories = [];
  if (checkingPanel) {
    let directory = takeOption(argv, "--component-package");
    while (directory !== null) {
      packageDirectories.push(directory);
      directory = takeOption(argv, "--component-package");
    }
    directory = takeOption(argv, "--domain-component-package");
    while (directory !== null) {
      domainPackageDirectories.push(directory);
      directory = takeOption(argv, "--domain-component-package");
    }
    if (argv.length !== 3) die("panel check requires one workspace directory");
  }
  const offlineMaterial = typeTablePath !== null || packageDirectories.length > 0 || domainPackageDirectories.length > 0;
  if (builtin && (sdkDirectory === null || materialPath !== undefined || offlineMaterial)) {
    die("panel check <platform panel directory> --builtin --sdk-dir <installed SDK release directory>");
  }
  if (offlineMaterial && sdkDirectory === null) die("--component-package, --domain-component-package, and --type-table require --sdk-dir");
  if (sdkDirectory !== null) {
    const sdk = await installedPanelSdk(sdkDirectory);
    if (builtin) return print(await checkBuiltinPanelSource(argv[2], sdk.checks, { assignIds: true }));
    const [packages, domainPackages] = await Promise.all([
      readLocalComponentPackages(packageDirectories, sdk.checks),
      readLocalComponentPackages(domainPackageDirectories, sdk.checks),
    ]);
    const typeTable = typeTablePath === null
      ? undefined
      : sdk.checks.platformTypeTableResponseSchema.parse(JSON.parse(fs.readFileSync(typeTablePath, "utf8")));
    return print(await checkPanelWorkspace(argv[2], {
      ...sdk,
      materialPath,
      typeTable,
      loadPackage: name => packages.get(name),
      loadDomainPackage: name => domainPackages.get(name),
    }));
  }
  if (!["sdk", "component", "panel"].includes(cmd)) die(`Unknown command: ${cmd}`);
  function requiredChannels() {
    if (cmd === "panel" && argv[1] === "delete") return ["workbench", "ontology"];
    return ["workbench"];
  }
  async function commandApi(channels = requiredChannels()) {
    let sharedEnv = process.env;
    let workbenchConn = null;
    let ontologyConn = null;
    for (const channel of channels) {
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
    return {
      lang,
      envUrl: workbenchConn?.baseUrl ?? "",
      ontologyUrl: ontologyConn?.baseUrl ?? "",
      workbenchHeaders: workbenchConn?.headers ?? {},
      ontologyHeaders: ontologyConn?.headers ?? {},
    };
  }
  if (checkingPanel) {
    try {
      return await checkCurrentPanel(await commandApi(["workbench"]), argv[2], materialPath);
    } catch (error) {
      if (error.message !== "fetch failed") throw error;
      throw new Error(`${error.message}. To check a built-in panel offline, pass --builtin --sdk-dir <built-sdk-dir>.`, { cause: error });
    }
  }
  const api = await commandApi();
  if (cmd === "sdk") return sdkCommand(api, argv.slice(1));
  if (cmd === "component") return componentCommand(api, argv.slice(1));
  if (cmd === "panel") return panelCommand(api, argv.slice(1));
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
