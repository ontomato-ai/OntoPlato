import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";

const require = createRequire(new URL("../../packages/workbench-server/package.json", import.meta.url));
const endpoint = "/platform/applications/service/entry-dependencies";

function itemKey({ objectType, objectKey }) {
  return JSON.stringify([objectType, objectKey]);
}

function dependencyKey(dependency) {
  const { objectType, objectKey, verb, scope } = dependency;
  return JSON.stringify([objectType, objectKey, verb, scope ? [scope.kind, scope.className, scope.field] : null]);
}

function difference(workbench, java) {
  const workbenchKeys = new Set(workbench.map(dependencyKey));
  const javaKeys = new Set(java.map(dependencyKey));
  const workbenchOnly = workbench.filter(dependency => !javaKeys.has(dependencyKey(dependency)));
  const javaOnly = java.filter(dependency => !workbenchKeys.has(dependencyKey(dependency)));
  const changed = [];
  const keys = new Set(workbenchOnly.map(itemKey));
  for (const key of keys) {
    const javaItems = javaOnly.filter(dependency => itemKey(dependency) === key);
    if (javaItems.length) {
      changed.push({ workbench: workbenchOnly.filter(dependency => itemKey(dependency) === key), java: javaItems });
    }
  }
  const changedKeys = new Set(changed.map(change => itemKey(change.workbench[0])));
  return {
    onlyWorkbench: workbenchOnly.filter(dependency => !changedKeys.has(itemKey(dependency))),
    onlyJava: javaOnly.filter(dependency => !changedKeys.has(itemKey(dependency))),
    changed,
  };
}

function legacyDependencies({ entryKey, roots }, panels, boundEntries) {
  const { panelIds, agentIds, boundPanelRoot } = roots;
  const dependencies = agentIds.map(objectKey => ({ objectType: "AGENT", objectKey, verb: "USE" }));
  for (const panelId of panelIds) {
    if (boundPanelRoot?.panelId === panelId && !boundPanelRoot.alsoUnbound) continue;
    dependencies.push(...(panels.get(panelId) ?? []));
  }
  if (boundPanelRoot) dependencies.push(...(boundEntries.get(entryKey) ?? []));
  return [...new Map(dependencies.map(dependency => [dependencyKey(dependency), dependency])).values()];
}

function required(environment, name) {
  const value = environment[name];
  if (!value) throw new Error(`Set ${name}`);
  return value;
}

async function connect(connectionString) {
  const { Client } = require("pg");
  const client = new Client({ connectionString });
  await client.connect();
  return client;
}

export async function compare(environment, { open = connect, request = fetch } = {}) {
  const domainId = required(environment, "ENTRY_DEPENDENCY_DOMAIN_ID");
  const javaUrl = required(environment, "ENTRY_DEPENDENCY_JAVA_URL");
  const token = required(environment, "ENTRY_DEPENDENCY_SERVICE_TOKEN");
  const connectionString = required(environment, "ENTRY_DEPENDENCY_WORKBENCH_DATABASE_URL");
  const schema = `"${required(environment, "ENTRY_DEPENDENCY_WORKBENCH_SCHEMA").replaceAll('"', '""')}"`;
  const client = await open(connectionString);
  let rows;
  try {
    await client.query("BEGIN READ ONLY");
    ({ rows } = await client.query(`
      SELECT panel_id AS id, false AS bound, dependencies
      FROM ${schema}.product_panel_entry_dependencies WHERE domain_id IN ($1, '')
      UNION ALL
      SELECT entry_id AS id, true AS bound, dependencies
      FROM ${schema}.product_bound_entry_panel_dependencies WHERE domain_id IN ($1, '')
    `, [domainId]));
    await client.query("COMMIT");
  } finally {
    await client.end();
  }

  const readJava = entryKey => request(javaUrl.replace(/\/$/u, "") + endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": token },
    body: JSON.stringify({ domainId, entryKey }),
  });
  const directory = await readJava();
  if (!directory.ok) throw new Error(`Java entry listing failed (HTTP ${directory.status})`);
  const { success, data } = await directory.json();
  if (!success) throw new Error("Java entry listing reported failure");
  const panels = new Map();
  const boundEntries = new Map();
  for (const row of rows) (row.bound ? boundEntries : panels).set(row.id, row.dependencies);
  const diffs = [];
  const errors = [];
  for (const { entryKey } of data.entries) {
    const response = await readJava(entryKey);
    if (!response.ok) {
      errors.push({ entryKey, status: response.status });
      continue;
    }
    const result = await response.json();
    if (!result.success) {
      errors.push({ entryKey, code: result.code, message: result.message });
      continue;
    }
    const [entry] = result.data.entries;
    const diff = difference(legacyDependencies(entry, panels, boundEntries), entry.dependencies);
    if (diff.onlyWorkbench.length || diff.onlyJava.length || diff.changed.length) {
      diffs.push({ entryKey, ...diff });
    }
  }
  return { domainId, compared: data.entries.length - errors.length, diffs, errors };
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    const report = await compare(process.env);
    process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
    if (report.errors.length) process.exitCode = 2;
    else if (report.diffs.length) process.exitCode = 1;
  } catch (error) {
    process.stderr.write(`${error.message}\n`);
    process.exitCode = 2;
  }
}
