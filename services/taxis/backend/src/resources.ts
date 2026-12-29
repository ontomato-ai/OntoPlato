import { z } from "zod";
import type pg from "pg";
import { digest, Refusal, requireThat, type Identity, type Task } from "./contracts.js";
import { transaction } from "./database.js";
import { approvalNodes, connect, decisionContract } from "./platform.js";
import {
  adapterList,
  createAdapter,
  updateAdapter,
  saveAdapter,
  externalProfile,
  nativeProtocol,
  vault,
  type Profile,
  type Profiles,
} from "./adapters.js";
export { parseProfiles, type Profiles } from "./adapters.js";
import { loadProject, type Project } from "./project.js";

const key = z.string().trim().min(1).max(128);
const description = z.string().trim().max(1000);
const agent = z.object({ providerId: key, agentId: key }).strict();
const workflow = decisionContract.extend({ targetClass: key }).strict();
const preset = z.object({ instructions: z.string().trim().min(1).max(8000), model: key.optional() }).strict();
type Target = { adapter: string; agentRef: string };
type Grant = Target & {
  protocol: string;
  label: string;
  description: string;
  enabled: boolean;
  definition: unknown;
  executionActor: string | null;
  platformDomain: string | null;
  sealedKey: string | null;
  projectIds: string[];
  revision: number;
};
const grants = `SELECT adapter,agent_ref AS "agentRef",protocol,label,description,enabled,definition,
    project_ids AS "projectIds",execution_actor AS "executionActor",platform_domain AS "platformDomain",sealed_key AS "sealedKey",revision FROM execution_resource`;

export type PlatformGrant = { domain: string; token: string };
function platformBinding(target: Target, actor: string, domain: string) {
  return [target.adapter, target.agentRef, actor, domain];
}

function platformProfile(
  list: Profiles,
  target: Target,
  actor: string,
  identity: PlatformGrant,
  projectIds: string[],
): Profile {
  const protocol = nativeProtocol(target.adapter);
  requireThat(
    protocol && (!list.platformDomain || list.platformDomain === identity.domain),
    "DOMAIN_MISMATCH",
    403,
  );
  const principal = {
    url: list.platformUrl,
    token: identity.token,
    actor,
    platformDomain: identity.domain,
    projectIds,
  };
  return protocol === "ontoplato"
    ? { ...principal, protocol, agents: {} }
    : { ...principal, protocol, workflows: {} };
}

function aliases(profile: Profile) {
  if (profile.protocol === "praxis") return profile.workflows;
  if ("agents" in profile) return profile.agents;
  return {};
}
function permitted(profile: Profile, projectId: string, actor?: string) {
  return (
    !("projectIds" in profile) ||
    (profile.projectIds.includes(projectId) && (!actor || profile.actor === actor))
  );
}
function targetProfile(profile: Profile, ref: string, definition: unknown): Profile {
  if (definition == null) return profile;
  switch (profile.protocol) {
    case "ontoplato":
      return { ...profile, agents: { [ref]: agent.parse(definition) } };
    case "hermes":
      return { ...profile, agents: { [ref]: preset.parse(definition) } };
    case "praxis":
      return { ...profile, workflows: { [ref]: workflow.parse(definition) } };
    default:
      return profile;
  }
}

// A stored target is immutable. Recheck its grant for every admission and poll.
// Cancellation still needs to reach the original provider after a grant is disabled.
export async function resolveProfile(
  db: Pick<pg.PoolClient, "query">,
  list: Profiles,
  target: Target,
  projectId: string,
  actor: string,
  existing = false,
  cancelling = false,
) {
  const { adapter, agentRef } = target;
  const grant = (
    await db.query<Grant>(grants + " WHERE adapter=$1 AND agent_ref=$2 FOR SHARE", [adapter, agentRef])
  ).rows[0];
  let profile: Profile;
  if (grant?.executionActor) {
    requireThat(
      grant.executionActor === actor && grant.platformDomain && grant.sealedKey,
      "EXECUTOR_MISMATCH",
      403,
    );
    const token = vault(list).open(grant.sealedKey, platformBinding(target, actor, grant.platformDomain));
    profile = platformProfile(list, target, actor, { domain: grant.platformDomain, token }, grant.projectIds);
  } else profile = await externalProfile(db, list, adapter, cancelling);
  requireThat(
    cancelling ||
      (permitted(profile, projectId, actor) &&
        (!grant ||
          (grant.enabled &&
            grant.projectIds.includes(projectId) &&
            grant.protocol === (profile.protocol ?? "gateway")))),
    "RESOURCE_NOT_GRANTED",
    403,
  );
  const effective = targetProfile(profile, agentRef, grant?.definition);
  // Older gateways accepted a free-form ref. Preserve already-issued work and existing member defaults.
  const registered =
    "agents" in effective || effective.protocol === "praxis"
      ? Object.hasOwn(aliases(effective), agentRef)
      : Boolean(grant) || existing;
  requireThat(registered, "RESOURCE_UNAVAILABLE", 422);
  return effective;
}

export async function verifyTarget(
  db: pg.PoolClient,
  list: Profiles,
  target: Target,
  projectId: string,
  actor: string,
  task?: Task,
) {
  const profile = await resolveProfile(db, list, target, projectId, actor);
  if (profile.protocol !== "praxis") {
    requireThat(!task?.workflow, "EXECUTOR_KIND_MISMATCH", 422);
    return;
  }
  const definition = profile.workflows[target.agentRef]!;
  // Keep server-defined workflow aliases usable by old standalone callers.
  if (!task) {
    requireThat(
      Object.hasOwn(list.configured, target.adapter) &&
        Object.hasOwn(aliases(list.configured[target.adapter]!), target.agentRef),
      "WORKFLOW_NODE_ONLY",
      422,
    );
    return;
  }
  requireThat(
    task.workflow &&
      task.workflow.workflowId === definition.workflowId &&
      task.workflow.version === definition.version &&
      task.workflow.targetClass === definition.targetClass,
    "INVALID_WORKFLOW_CONTRACT",
    422,
  );
}

async function catalogue(db: pg.Pool | pg.PoolClient, list: Profiles, projectId?: string) {
  const stored = (await db.query<Grant>(grants + " ORDER BY adapter,agent_ref")).rows;
  const connections = await adapterList(db, list);
  const resources = [];
  // Keep original profile names as routing keys for legacy bindings. Both built-in
  // directories group resources by protocol, irrespective of their execution identity.
  const names = new Set([...Object.keys(list.configured), ...connections.map((c) => c.adapter)]);
  for (const adapter of names) {
    const configured = Object.hasOwn(list.configured, adapter) ? list.configured[adapter] : undefined;
    const connection = connections.find((c) => c.adapter === adapter);
    const protocol = configured?.protocol ?? connection?.protocol ?? "gateway";
    if (
      projectId &&
      ((configured && !permitted(configured, projectId)) ||
        (connection && "enabled" in connection && !connection.enabled))
    )
      continue;
    const rows = new Map(stored.filter((g) => g.adapter === adapter).map((g) => [g.agentRef, g]));
    const defaults = configured ? aliases(configured) : {};
    for (const agentRef of new Set([...Object.keys(defaults), ...rows.keys()])) {
      const grant = rows.get(agentRef);
      if (
        grant &&
        (grant.protocol !== protocol ||
          (projectId && (!grant.enabled || !grant.projectIds.includes(projectId))))
      )
        continue;
      if (grant?.definition == null && !Object.hasOwn(defaults, agentRef)) continue;
      if (grant?.platformDomain && list.platformDomain && grant.platformDomain !== list.platformDomain)
        continue;
      const target = grant?.definition ?? (defaults as Record<string, unknown>)[agentRef];
      resources.push({
        adapter,
        agentRef,
        protocol,
        label: grant?.label ?? agentRef,
        description: grant?.description ?? "",
        adapterLabel: connection && "label" in connection ? connection.label : undefined,
        actor: grant?.executionActor ?? (configured && "actor" in configured ? configured.actor : undefined),
        workflow: protocol === "praxis" ? workflow.parse(target) : undefined,
        model: protocol === "hermes" ? (target as { model?: string }).model : undefined,
        ...(!projectId && {
          enabled: grant?.enabled ?? true,
          revision: grant?.revision ?? 0,
          projectIds:
            grant?.projectIds ?? (configured && "projectIds" in configured ? configured.projectIds : null),
        }),
      });
    }
  }
  return { resources, connections };
}

export async function assistants(db: pg.PoolClient, list: Profiles, projectId: string, actor: string) {
  const { resources } = await catalogue(db, list, projectId);
  return resources
    .filter((r) => {
      if (r.protocol !== "ontoplato" || r.actor !== actor) return false;
      const profile = list.configured[r.adapter];
      return (
        !list.platformDomain ||
        !profile ||
        (profile.protocol === "ontoplato" && profile.platformDomain === list.platformDomain)
      );
    })
    .map(({ adapter, agentRef, label, description }) => ({ adapter, agentRef, label, description }));
}

export function checkAssistant(list: Profiles, profile: Profile) {
  requireThat(profile.protocol === "ontoplato", "EXECUTOR_KIND_MISMATCH", 422);
  requireThat(!list.platformDomain || profile.platformDomain === list.platformDomain, "DOMAIN_MISMATCH", 403);
}

export async function requireAssistant(p: Project, target: Target) {
  requireThat(p.profiles, "RESOURCE_UNAVAILABLE", 422);
  const profile = await resolveProfile(p.db, p.profiles, target, p.id, p.actor);
  checkAssistant(p.profiles, profile);
}

export async function projectResources(pool: pg.Pool, list: Profiles, identity: Identity, input: unknown) {
  const { projectId, planId } = z
    .object({ projectId: z.string().uuid(), planId: z.string().uuid().optional() })
    .strict()
    .parse(input);
  return transaction(pool, async (db) => {
    const project = await loadProject(db, projectId, identity, false);
    await project.authorize("owner", "pm");
    const plan = planId
      ? (
          await db.query(
            `SELECT specification FROM plan_version
      WHERE project_id=$1 AND id=$2`,
            [projectId, planId],
          )
        ).rows[0]?.specification
      : undefined;
    const members = await db.query("SELECT actor_id FROM taxis_project_member_v1 WHERE project_id=$1", [
      projectId,
    ]);
    const participants = new Set(members.rows.map((row) => row.actor_id));
    const resources = (await catalogue(db, list, projectId)).resources.filter(
      (r) => !r.actor || participants.has(r.actor),
    );
    return { resources, plan };
  });
}

const command = z.discriminatedUnion("op", [
  createAdapter,
  updateAdapter,
  z.object({ op: z.literal("list") }).strict(),
  z.object({ op: z.literal("inspect"), adapter: key }).strict(),
  z
    .object({
      op: z.literal("approvals"),
      adapter: key,
      workflowId: key,
      version: z.number().int().positive(),
    })
    .strict(),
  z
    .object({
      op: z.literal("save"),
      adapter: key,
      agentRef: key,
      label: key,
      description,
      enabled: z.boolean(),
      projectIds: z.array(z.string().uuid()).max(1000),
      revision: z.number().int().nonnegative(),
      definition: z.unknown().optional(),
      executionActor: key.optional(),
    })
    .strict(),
]);

async function inspect(profile: Profile) {
  if (profile.protocol === "ontoplato" || profile.protocol === "praxis") {
    const { request } = await connect(profile, profile.actor);
    if (profile.protocol === "ontoplato") {
      const response = await request("/api/data-query/platform/agent-channel/commands", { op: "list" });
      return z
        .object({
          agents: z.array(z.object({ ref: agent, name: z.string(), description: z.string().nullish() })),
        })
        .parse(response).agents;
    }
    const response = await request("/api/data-query/workflow/query", { status: "ACTIVE" });
    const entries = z
      .array(
        z.object({
          id: key,
          name: z.string(),
          version: z.coerce.number().int().positive(),
          description: z.string().nullish(),
        }),
      )
      .parse(response);
    return entries.map(({ id, name, version, description }) => ({
      name,
      description,
      ref: { workflowId: id, version },
    }));
  }
  const path = profile.protocol === "hermes" ? "/v1/capabilities" : profile.healthPath;
  if (!path) return null;
  const response = await fetch(profile.url.replace(/\/$/, "") + path, {
    headers: { authorization: "Bearer " + profile.token },
    signal: AbortSignal.timeout(6000),
    redirect: "error",
  });
  await response.body?.cancel();
  if (!response.ok) throw Error("Connection unavailable");
  return [];
}

async function discover(profile: Profile) {
  try {
    return await inspect(profile);
  } catch {
    throw new Refusal("DISCOVERY_FAILED", 422);
  }
}

async function approvals(profile: Profile, ref: { workflowId: string; version: number }) {
  requireThat(profile.protocol === "praxis", "EXECUTOR_KIND_MISMATCH", 422);
  try {
    const { request } = await connect(profile, profile.actor);
    return await approvalNodes(request, ref);
  } catch {
    throw new Refusal("DISCOVERY_FAILED", 422);
  }
}

async function registration(profile: Profile, value: unknown) {
  if (profile.protocol === "hermes") return preset.parse(value);
  if (profile.protocol === "ontoplato" || profile.protocol === "praxis") {
    const definition = profile.protocol === "praxis" ? workflow.parse(value) : agent.parse(value);
    const ref =
      "workflowId" in definition
        ? { workflowId: definition.workflowId, version: definition.version }
        : definition;
    requireThat(
      (await discover(profile))?.some((item) => digest(item.ref) === digest(ref)),
      "RESOURCE_UNAVAILABLE",
      422,
    );
    if ("workflowId" in definition)
      requireThat(
        (await approvals(profile, definition)).some((node) => node.id === definition.decisionNode),
        "MISSING_APPROVAL_NODE",
        422,
      );
    return definition;
  }
  requireThat(value === undefined, "INVALID_PAYLOAD", 422);
  return {};
}

export async function manageResources(
  pool: pg.Pool,
  list: Profiles,
  actor: string,
  input: unknown,
  identity?: PlatformGrant,
) {
  const data = command.parse(input);
  if (data.op === "list") {
    const projects = await pool.query("SELECT id,title,project_key AS key FROM project ORDER BY title,id");
    return { projects: projects.rows, ...(await catalogue(pool, list)) };
  }
  if (data.op === "createAdapter" || data.op === "updateAdapter") return saveAdapter(pool, list, actor, data);
  const native = nativeProtocol(data.adapter);
  let profile: Profile;
  let sealedKey: string | undefined;
  if (native) {
    requireThat(data.op === "save" && data.executionActor, "PLATFORM_GRANT_REQUIRED", 403);
    if (!data.enabled) {
      requireThat(data.revision > 0 && !data.definition, "INVALID_PAYLOAD", 422);
      const saved = await pool.query(
        `UPDATE execution_resource SET enabled=false,revision=revision+1,updated_at=now(),updated_by=$1,
        label=$6,description=$7,project_ids=$8
        WHERE adapter=$2 AND agent_ref=$3 AND revision=$4 AND execution_actor=$5
        AND cardinality($8::uuid[])=(SELECT count(*) FROM project WHERE id=ANY($8::uuid[]))`,
        [
          actor,
          data.adapter,
          data.agentRef,
          data.revision,
          data.executionActor,
          data.label,
          data.description,
          data.projectIds,
        ],
      );
      requireThat(saved.rowCount, "STALE_RESOURCE");
      return { revision: data.revision + 1 };
    }
    requireThat(identity?.token && identity.domain, "PLATFORM_GRANT_REQUIRED", 403);
    profile = platformProfile(list, data, data.executionActor, identity, data.projectIds);
    sealedKey = vault(list).seal(identity.token, platformBinding(data, data.executionActor, identity.domain));
  } else {
    requireThat(!identity && (data.op !== "save" || !data.executionActor), "INVALID_PAYLOAD", 422);
    profile = await externalProfile(pool, list, data.adapter);
  }
  if (data.op === "approvals") return { nodes: await approvals(profile, data) };
  if (data.op === "inspect") return { options: await discover(profile) };
  const { adapter, agentRef, label, description, enabled, projectIds, revision } = data;
  requireThat(!enabled || projectIds.length, "PROJECT_REQUIRED", 422);
  const projects = await pool.query("SELECT id FROM project WHERE id=ANY($1::uuid[])", [projectIds]);
  requireThat(
    projects.rowCount === projectIds.length && projectIds.every((id) => permitted(profile, id)),
    "PROJECT_NOT_GRANTED",
    403,
  );
  if (native && enabled) {
    const members = await pool.query(
      "SELECT DISTINCT project_id FROM taxis_project_member_v1 WHERE project_id=ANY($1::text[]) AND actor_id=$2",
      [projectIds, data.executionActor],
    );
    requireThat(members.rowCount === projectIds.length, "EXECUTOR_MISMATCH", 422);
  }
  const protocol = profile.protocol ?? "gateway";
  if (revision > 0) {
    requireThat(data.definition === undefined, "IMMUTABLE_TARGET", 422);
    if (native) {
      const stored = await pool.query<Grant>(grants + " WHERE adapter=$1 AND agent_ref=$2 AND revision=$3", [
        adapter,
        agentRef,
        revision,
      ]);
      const resource = stored.rows[0];
      requireThat(
        resource &&
          resource.executionActor === data.executionActor &&
          resource.platformDomain === identity?.domain,
        "STALE_RESOURCE",
      );
      await registration(profile, resource.definition);
    }
    const saved = await pool.query(
      `UPDATE execution_resource SET label=$3,description=$4,enabled=$5,project_ids=$6,
      revision=revision+1,updated_by=$7,updated_at=now(),sealed_key=coalesce($10,sealed_key)
      WHERE adapter=$1 AND agent_ref=$2 AND protocol=$8 AND revision=$9
      AND execution_actor IS NOT DISTINCT FROM $11 AND platform_domain IS NOT DISTINCT FROM $12`,
      [
        adapter,
        agentRef,
        label,
        description,
        enabled,
        projectIds,
        actor,
        protocol,
        revision,
        sealedKey,
        data.executionActor,
        identity?.domain,
      ],
    );
    requireThat(saved.rowCount, "STALE_RESOURCE");
  } else {
    const predefined = Object.hasOwn(aliases(profile), agentRef);
    requireThat(!predefined || data.definition === undefined, "IMMUTABLE_TARGET", 422);
    const definition = predefined ? null : await registration(profile, data.definition);
    await pool.query(
      `INSERT INTO execution_resource(adapter,agent_ref,protocol,definition,label,description,
      enabled,project_ids,updated_by,sealed_key,execution_actor,platform_domain) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)`,
      [
        adapter,
        agentRef,
        protocol,
        definition,
        label,
        description,
        enabled,
        projectIds,
        actor,
        sealedKey,
        data.executionActor,
        identity?.domain,
      ],
    );
  }
  return { revision: revision + 1 };
}
