#!/usr/bin/env node
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { resolveConnection } from "../shared/connection.mjs";

const skillDir = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const governance = "/platform/governance";
const configuration = governance + "/policy-configuration";
const panel = "/panel/governance";
const usage = `permission.mjs actions|operations [search]
permission.mjs fields --action <name-or-id>
permission.mjs inspect|grant|revoke (--role <name-or-id> | --policy <name-or-id> | --everyone)
  (--operation <id> | --action <name-or-id> [--edit | --scope <kind> [--field <name>]])
Inspect without an operation or Action to list policy sources. Grants and revocations change one item.`;

async function connect() {
  const { baseUrl, headers } = await resolveConnection("ontology", { skillDir });
  return async (route, body) => {
    const response = await fetch(baseUrl + route, {
      method: body === undefined ? "GET" : "POST",
      headers: { ...headers, "Content-Type": "application/json" },
      body: JSON.stringify(body),
      redirect: "error",
    });
    const result = await response.json();
    if (!response.ok || result.success === false || (result.kind && result.kind !== "success")) {
      throw new Error(`${route}: ${result.message ?? result.error?.message ?? response.status} ${JSON.stringify(result.errors ?? [])}`);
    }
    return result.data ?? result;
  };
}

function resolveOne(items, key, kind) {
  const found = items.filter(item => item.id === key || item.name === key);
  if (found.length !== 1) {
    throw new Error(`Expected one ${kind} matching "${key}". Matches: ${JSON.stringify(found)}`);
  }
  return found[0];
}

async function operations(request) {
  const { groups } = await request(configuration + "/management-catalog");
  return groups.flatMap(group => group.operations.map(op => ({ ...op, group: group.label })));
}

async function roles(request) {
  const items = [];
  for (let pageNum = 1; ; pageNum++) {
    const page = await request("/role/getRoleInfoPage", { pageNum, pageSize: 100, cdt: "" });
    items.push(...page.data.map(r => ({ id: r.id, name: r.roleName, type: r.roleType })));
    if (pageNum >= page.totalPages) return items;
  }
}

async function sources(request, input, type) {
  const { policies } = await request(governance + "/policies", {});
  const eligible = policies.filter(p => !type || p.type === type);
  if (input.policy) {
    const matches = eligible.filter(p => p.id === input.policy || p.name === input.policy);
    const selected = type || !matches.length ? [resolveOne(eligible, input.policy, "policy")] : matches;
    return { policies: selected };
  }

  const directory = await roles(request);
  const everyone = directory.find(r => r.type === 2);
  const role = input.everyone ? everyone : resolveOne(directory, input.role, "role");
  if (!role) throw new Error("No domain member role found");
  if (!input.everyone && role.type === 2) throw new Error("Use --everyone only for an explicitly domain-wide request.");
  const { rolePolicies } = await request(governance + "/role-policies", {});
  const ids = new Set(rolePolicies.filter(link => link.roleId === role.id || link.roleId === everyone?.id)
    .map(link => link.policyId));
  return { role, policies: eligible.filter(p => ids.has(p.id)), names: new Set(eligible.map(p => p.name)) };
}

async function subject(request, input, writing) {
  if (input.operation) {
    if (input.action || input.scope || input.edit || input.field) throw new Error(usage);
    if (input.operation === "*") {
      return { type: 1, operation: { id: "*", label: "*" } };
    }
    const operation = (await operations(request)).find(op => op.id === input.operation);
    if (!operation) throw new Error("Unknown operation ID. Search operations first.");
    return { type: 1, operation };
  }
  if (!input.action) {
    if (writing || input.scope || input.edit || input.field) throw new Error(usage);
    return {};
  }
  const action = input.action === "*"
    ? { id: "*", name: "*", targetClass: null }
    : resolveOne(await request(configuration + "/action-catalog"), input.action, "published Action");
  if (input.edit && (input.scope || input.field)) throw new Error(usage);
  if (writing && !input.edit && !input.scope) throw new Error("Choose --edit or specify the execution scope.");
  if (input.field && (!input.scope || input.scope === "all")) throw new Error("A field requires a restricted scope.");
  if (input.action === "*" && input.scope && input.scope !== "all") {
    throw new Error("Wildcard action execution only supports --scope all.");
  }
  if (input.scope && input.scope !== "all" && (!input.field || !action.targetClass)) {
    throw new Error("Restricted execution requires a target class and --field. Use fields --action to see available fields.");
  }
  return { type: 3, action };
}

export async function readPolicy(request, policy, target, role) {
  const { fields } = await request(panel + "/policies/record", { id: policy.id });
  const audience = fields.sharedRoles.map(r => ({ id: r.primaryKey, name: r.label }));
  const domainWide = fields.isDomainMemberDefault;
  const withinAudience = !role || (role.type === 2 ? domainWide
    : !domainWide && audience.length === 1 && audience[0].id === role.id);
  const info = { id: policy.id, name: policy.name, type: policy.type, domainWide, audience, withinAudience };
  if (!target.type) return { info, raw: {} };
  const grants = await request(configuration + (target.operation ? "/management" : "/objects"), { policyId: policy.id });
  if (target.operation) {
    const hasWildcard = grants.includes("*");
    const hasExact = grants.includes(target.operation.id);
    info.allManagementOperations = hasWildcard;
    info.granted = hasExact || hasWildcard;
    if (target.operation.id !== "*" && hasWildcard) info.coveredByWildcard = true;
    return { info, raw: { granted: hasExact }, grants };
  }
  const exactRows = grants.filter(g => g.target.kind === "ACTION" && g.target.id === target.action.id);
  const wildcardRows = target.action.id === "*"
    ? []
    : grants.filter(g => g.target.kind === "ACTION" && g.target.id === "*");
  const rawScopes = exactRows.filter(g => g.verb === "EXECUTE").map(g => g.scope);
  const rawEdit = exactRows.some(g => g.verb === "EDIT");
  const wildcardScopes = wildcardRows.filter(g => g.verb === "EXECUTE").map(g => g.scope);
  const wildcardEdit = wildcardRows.some(g => g.verb === "EDIT");
  info.scopes = [...rawScopes, ...wildcardScopes];
  info.edit = rawEdit || wildcardEdit;
  if (wildcardRows.length > 0) info.wildcard = true;
  return {
    info,
    raw: { scopes: rawScopes, edit: rawEdit },
    wildcard: { scopes: wildcardScopes, edit: wildcardEdit },
    grants,
  };
}

function matches(scope, input) {
  return scope.kind === input.scope && (input.scope === "all" || scope.field === input.field);
}

function covers(scope, input) {
  return scope.kind === "all" || matches(scope, input);
}

function holdsEffective(info, input) {
  if (input.operation) return Boolean(info.granted);
  return input.edit ? Boolean(info.edit) : (info.scopes ?? []).some(scope => covers(scope, input));
}

function holdsRaw(raw, input) {
  if (input.operation) return Boolean(raw.granted);
  return input.edit ? Boolean(raw.edit) : (raw.scopes ?? []).some(scope => matches(scope, input));
}

function holdsWildcardEffective(item, input) {
  if (input.operation) return Boolean(item.info.coveredByWildcard);
  return input.edit ? Boolean(item.wildcard?.edit) : (item.wildcard?.scopes ?? []).some(scope => covers(scope, input));
}

// The owner replaces only the submitted field. Preserve other Actions and other scopes in that field.
export function change(grants, target, input, add) {
  if (target.operation) {
    if (target.operation.id === "*") {
      return add
        ? { allManagementOperations: true }
        : { allManagementOperations: false, managementOperations: grants.filter(id => id !== "*") };
    }
    const ids = new Set(grants);
    if (add) ids.add(target.operation.id);
    else ids.delete(target.operation.id);
    return { managementOperations: [...ids] };
  }
  const actions = grants.filter(g => g.target.kind === "ACTION");
  const id = target.action.id;
  if (input.edit) {
    const entries = actions.filter(g => g.verb === "EDIT" && g.target.id !== id).map(g => [g.target.id, "edit"]);
    if (add) entries.push([id, "edit"]);
    return { actionEditGrants: Object.fromEntries(entries) };
  }
  const actionGrants = actions.filter(g => g.verb === "EXECUTE" && !(g.target.id === id && matches(g.scope, input)))
    .map(g => ({ actionId: g.target.id, scopeKind: g.scope.kind, className: g.scope.className, field: g.scope.field }));
  if (add) actionGrants.push({ actionId: id, scopeKind: input.scope, field: input.field });
  return { actionGrants };
}

async function createForRole(request, role, type, names) {
  let name = role.name;
  for (let n = 2; names.has(name); n++) {
    const suffix = ` (${n})`;
    name = role.name.slice(0, 100 - suffix.length) + suffix;
  }
  const { id } = await request(panel + "/policies/save", { postName: name, postType: type });
  try {
    await request(panel + "/roles/add-policies", { id: role.id, policyIds: [id] });
  } catch (error) {
    const { roleCount } = await request(panel + "/policies/usage", { id });
    if (!roleCount) await request(panel + "/policies/delete", { id });
    throw error;
  }
  return { id, name, type };
}

export async function apply(request, command, input) {
  const writing = command !== "inspect";
  if ([input.role, input.policy, input.everyone].filter(Boolean).length !== 1) throw new Error(usage);
  const target = await subject(request, input, writing);
  const { role, policies, names } = await sources(request, input, target.type);
  const items = await Promise.all(policies.map(p => readPolicy(request, p, target, role)));
  const fixed = role?.type === 1 && target.type === 1;
  const result = {
    role, ...target, changedPolicies: [], sources: items.map(item => item.info),
    coverage: role ? "Role policies and domain defaults only. Individual access, other roles, authorship and workflow grants are not evaluated."
      : "Selected policy only. Other access sources are not evaluated.",
    ...(fixed && { fixedAccess: "Administrator roles have all management operations regardless of policy grants." }),
  };
  if (!writing || fixed) return result;
  const adding = command === "grant";
  const owned = items.filter(item => item.info.withinAudience);
  if (adding && items.some(item => holdsEffective(item.info, input))) return result;
  if (adding && !owned.length) {
    if (role.type === 2) throw new Error("No matching domain default policy found");
    const created = await createForRole(request, role, target.type, names);
    const item = await readPolicy(request, created, target, role);
    if (!item.info.withinAudience) throw new Error(`Check the audience of policy ${created.id} before granting access.`);
    owned.push(item);
    items.push(item);
    result.sources.push(item.info);
  }

  const preferred = owned.find(item => item.raw.edit || item.raw.scopes?.length) ?? owned[0];
  // Decide revocation targets strictly from raw policy rows so revoking a concrete target never clears a wildcard (*).
  const selected = adding ? [preferred] : owned.filter(item => holdsRaw(item.raw, input));
  for (const item of selected) {
    await request(panel + "/policies/save", { id: item.info.id, ...change(item.grants, target, input, adding) });
    const saved = await readPolicy(request, item.info, target, role);
    if (holdsRaw(saved.raw, input) !== adding) throw new Error(`Grant read-back mismatch for ${item.info.id}`);
    Object.assign(item.info, saved.info);
    item.raw = saved.raw;
    item.wildcard = saved.wildcard;
    item.grants = saved.grants;
    result.changedPolicies.push(item.info.id);
  }
  // Evaluate effective access across all remaining sources (including skipped shared policies and active wildcards).
  const remainingEffective = !adding ? items.filter(item => holdsEffective(item.info, input)) : [];
  if (remainingEffective.length > 0) {
    result.stillEffective = true;
    const byWildcard = remainingEffective.some(item => holdsWildcardEffective(item, input));
    const skippedShared = remainingEffective.filter(item => !item.info.withinAudience).map(item => item.info.id);
    const notices = [];
    if (byWildcard) {
      notices.push(target.operation
        ? "Wildcard management grant (*) remains active and still covers this operation. Pass --operation \"*\" explicitly to revoke it."
        : "Wildcard Action grant (*) remains active and still covers this Action. Pass --action \"*\" explicitly to revoke it.");
    }
    if (skippedShared.length > 0) {
      notices.push(`Shared or domain-wide policies were not modified and still cover this access: ${skippedShared.join(", ")}. Pass --policy <id> explicitly to edit them.`);
    }
    if (notices.length === 0) {
      notices.push("A broader Action grant (scope: all) remains active and still covers this scope. Pass --scope all explicitly to revoke it.");
    }
    result.wildcardNotice = notices.join(" ");
  }
  return result;
}

async function main() {
  const { positionals: [command, search, extra], values } = parseArgs({
    allowPositionals: true,
    options: {
      role: { type: "string" }, policy: { type: "string" }, everyone: { type: "boolean" },
      action: { type: "string" }, edit: { type: "boolean" }, scope: { type: "string" },
      field: { type: "string" }, operation: { type: "string" }, help: { type: "boolean" },
    },
  });
  if (!command || values.help) return usage;
  const request = await connect();
  if (command === "operations" || command === "actions") {
    const list = command === "operations" ? await operations(request) : await request(configuration + "/action-catalog");
    return search ? list.filter(row => JSON.stringify(row).toLowerCase().includes(search.toLowerCase())) : list;
  }
  if (command === "fields" && values.action) {
    const { action } = await subject(request, { action: values.action }, false);
    if (!action.targetClass) return { action, fields: [] };
    const rows = await request("/ontology/model/attributes?className=" + encodeURIComponent(action.targetClass));
    return { action, fields: rows.filter(a => a.enable).map(({name, showName, type}) => ({name, showName, type})) };
  }
  if (!["inspect", "grant", "revoke"].includes(command) || search || extra) throw new Error(usage);
  return apply(request, command, values);
}

const isEntrypoint =
  process.argv[1] && path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url));

if (isEntrypoint) {
  main().then(result => console.log(typeof result === "string" ? result : JSON.stringify(result, null, 2)))
    .catch(error => { console.error(error.message); process.exitCode = 1; });
}
