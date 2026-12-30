import type { AgentHostSession } from "@ontomato/contracts/agent-host";
import type { AssistantAgentDefinition } from "@ontomato/contracts/assistant-chat";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { APP_BUILDER_KIND, isAppBuilderKind } from "../app-builder/definition";
import { OPS_DIAGNOSIS_KIND } from "../ops-diagnosis/definition";
import type { ModelSelection } from "@ontomato/contracts/model-settings";
import { lockSessionClaim, assertUnclaimedSession } from "../agent-host/session-claim";
import { createHash } from "node:crypto";
import type pg from "pg";
import {
  getPostgresPool,
  qualifiedTable as table,
} from "../../infrastructure/postgres";
import { transaction } from "../../infrastructure/postgres-transaction";
import {
  getStoredProduct,
  getStoredProductRevisions,
  getStoredProducts,
  listStoredProducts,
} from "../../infrastructure/product-storage-client";
import { HttpError } from "../../utils/errors";
import type { ObjectVisibilityRange } from "../product-governance/authorization";
import type { RuntimeSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import type { HomeState } from "@ontomato/contracts/platform-home";
export interface AssistantOwner {
  domainId: string;
  userId: string;
}
export interface SessionRow {
  id: string;
  domain_id: string;
  owner_id: string;
  agent_id: string;
  workspace_id: string | null;
  title: string;
  origin: NonNullable<AgentHostSession["origin"]>;
  latest_run_id: string | null;
  application_id: string | null;
  created_at: Date;
  updated_at: Date;
}
interface SessionListOptions {
  search?: string;
  limit?: number;
  agentId?: string;
  agentIds?: string[];
  agentKinds?: string[];
  applicationId?: string;
  excludeAgentKinds?: string[];
  origins?: SessionRow["origin"][];
  workspaceId?: string | null;
  after?: { updatedAt: string; id: string };
  hasRun?: boolean;
  archived?: boolean;
}

export interface TurnRow {
  id: string;
  session_id: string;
  request_seq: number;
  retrieval_scope_id: string | null;
  governance_record_id: string | null;
  input_hash: string;
  class_names: string[];
  knowledge_space_ids?: string[];
  admitted: boolean;
  // The turn's child retrievals have been closed after it ended.
  settled: boolean;
  // The turn has adopted quality checks whose completion is still being awaited.
  quality_pending: boolean;
  created_at: Date;
}
export interface StoredAgentDefinition {
  kind: string;
  name: string;
  description: string;
  icon: string | null;
  enabled: boolean;
  showInAgentPicker?: boolean;
  systemPrompt: string | null;
  engine: AssistantAgentDefinition["engine"];
  modelSelection: ModelSelection;
  skills: RuntimeSkillRef[];
  classNames: string[];
  knowledgeSpaceIds?: string[];
  enabledMcpServiceIds: string[];
  delegationTargets: AssistantAgentDefinition["delegationTargets"] | null;
  starterPrompts?: string[];
  sortOrder: number;
  applicationId: string | null;
  executionUserId: string | null;
}

export interface AgentRow {
  owner_id: string | null;
  coauthor_ids?: string[];
  execution_user_id: string | null;
  id: string;
  domain_id: string;
  revision?: number;
  kind: string;
  name: string;
  description: string;
  icon: string | null;
  enabled: boolean;
  show_in_agent_picker?: boolean;
  system_prompt: string | null;
  engine?: AssistantAgentDefinition["engine"];
  model_selection: ModelSelection;
  skills: RuntimeSkillRef[];
  class_names: string[];
  knowledge_space_ids?: string[];
  enabled_mcp_service_ids: string[];
  delegation_targets?: AssistantAgentDefinition["delegationTargets"] | null;
  starter_prompts?: string[];
  sort_order: number;
  application_id: string | null;
}

export function agentRowFromStoredRecord(record: StoredProductRecord): AgentRow {
  const def = record.definition as Partial<StoredAgentDefinition>;
  return {
    id: record.id,
    domain_id: record.domainId,
    owner_id: record.ownerId,
    ...((record.effectiveCoauthorIds ?? record.coauthorIds) !== undefined && {
      coauthor_ids: record.effectiveCoauthorIds ?? record.coauthorIds,
    }),
    revision: record.revision,
    kind: def.kind!,
    name: def.name ?? record.name,
    description: def.description ?? "",
    icon: def.icon ?? null,
    enabled: def.enabled ?? record.status !== "DISABLED",
    show_in_agent_picker: def.showInAgentPicker,
    system_prompt: def.systemPrompt ?? null,
    engine: def.engine ?? null,
    model_selection: def.modelSelection ?? { modelId: null },
    skills: def.skills ?? [],
    class_names: def.classNames ?? [],
    knowledge_space_ids: def.knowledgeSpaceIds ?? [],
    enabled_mcp_service_ids: def.enabledMcpServiceIds ?? [],
    delegation_targets: def.delegationTargets ?? null,
    starter_prompts: def.starterPrompts ?? [],
    sort_order: def.sortOrder ?? 0,
    application_id: def.applicationId === undefined ? "agents" : def.applicationId,
    execution_user_id: def.executionUserId ?? null,
  };
}

export function storedAgentDefinitionFromRow(row: AgentRow): StoredAgentDefinition {
  return {
    kind: row.kind,
    name: row.name,
    description: row.description,
    icon: row.icon,
    enabled: row.enabled,
    showInAgentPicker: row.show_in_agent_picker,
    systemPrompt: row.system_prompt,
    engine: row.engine ?? null,
    modelSelection: row.model_selection,
    skills: row.skills,
    classNames: row.class_names,
    knowledgeSpaceIds: row.knowledge_space_ids ?? [],
    enabledMcpServiceIds: row.enabled_mcp_service_ids,
    delegationTargets: row.delegation_targets ?? null,
    starterPrompts: row.starter_prompts ?? [],
    sortOrder: row.sort_order,
    applicationId: row.application_id,
    executionUserId: row.execution_user_id,
  };
}

const db = () => getPostgresPool();

function compareAgentOrder(
  left: Pick<AgentRow, "sort_order" | "name" | "id">,
  right: Pick<AgentRow, "sort_order" | "name" | "id">,
): number {
  if (left.sort_order !== right.sort_order) return left.sort_order - right.sort_order;
  if (left.name !== right.name) return left.name < right.name ? -1 : 1;
  if (left.id !== right.id) return left.id < right.id ? -1 : 1;
  return 0;
}

function visibilityMatcher(range: ObjectVisibilityRange): (agent: Pick<AgentRow, "owner_id" | "coauthor_ids" | "id">) => boolean {
  if (range.all) return () => true;
  const ids = new Set(range.objectIds);
  return (agent) =>
    (range.authorId !== null && (
      agent.owner_id === range.authorId
      || (agent.coauthor_ids?.includes(range.authorId) ?? false)
    ))
    || ids.has(agent.id);
}

async function loadDomainAgents(domainId: string, ids?: readonly string[]): Promise<AgentRow[]> {
  if (ids !== undefined) {
    if (!ids.length) return [];
    const records = await getStoredProducts(domainId, "AGENT", ids);
    return [...records.values()].map(agentRowFromStoredRecord).sort(compareAgentOrder);
  }
  const { items } = await listStoredProducts({
    domainId,
    allDomains: false,
    kind: "AGENT",
    includeDefinition: true,
  });
  return items.map(agentRowFromStoredRecord).sort(compareAgentOrder);
}

export type AgentDefinitionSummaryRow = Pick<AgentRow, "id" | "name" | "description" | "icon" | "enabled" | "kind" | "sort_order" | "application_id"> & {
  editable: boolean;
};

type AgentDefinitionRead = {
  includeSystem: boolean;
  ids?: readonly string[];
  editRange?: ObjectVisibilityRange;
  limit?: number;
  after?: { sortOrder: number; name: string; id: string };
};

export const assistantStore = {
  async agentDefinitionSummaries(domainId: string, view: ObjectVisibilityRange, { includeSystem, ids, editRange, limit, after }: AgentDefinitionRead) {
    const canView = visibilityMatcher(view);
    const canEdit = editRange ? visibilityMatcher(editRange) : () => false;
    const afterKey = after === undefined
      ? undefined
      : { sort_order: after.sortOrder, name: after.name, id: after.id };
    const matched = (await loadDomainAgents(domainId, ids)).filter(agent =>
      (includeSystem || agent.application_id === "agents")
      && canView(agent)
      && (afterKey === undefined || compareAgentOrder(agent, afterKey) > 0),
    );
    const page = limit === undefined ? matched : matched.slice(0, limit);
    return page.map((agent): AgentDefinitionSummaryRow => ({
      id: agent.id,
      kind: agent.kind,
      name: agent.name,
      description: agent.description,
      icon: agent.icon,
      enabled: agent.enabled,
      sort_order: agent.sort_order,
      application_id: agent.application_id,
      editable: canEdit(agent),
    }));
  },
  async agentDefinitionExecutionUserId(domainId: string, agentId: string): Promise<string | null> {
    const agent = await this.findAgent(agentId, domainId);
    return agent?.execution_user_id ?? null;
  },
  async agentDefinitionRelationRows<F extends "skills" | "execution_user_id" | "enabled_mcp_service_ids">(
    domainId: string, view: ObjectVisibilityRange, field: F, agentId?: string, executionUserIds?: readonly string[],
  ) {
    const canView = visibilityMatcher(view);
    const executionSet = executionUserIds === undefined ? undefined : new Set(executionUserIds);
    const candidates = agentId === undefined
      ? await loadDomainAgents(domainId)
      : await loadDomainAgents(domainId, [agentId]);
    return candidates
      .filter(agent => canView(agent) && (executionSet === undefined || (agent.execution_user_id !== null && executionSet.has(agent.execution_user_id))))
      .map(agent => ({
        id: agent.id,
        kind: agent.kind,
        name: agent.name,
        [field]: agent[field],
      }) as Pick<AgentRow, "id" | "kind" | "name" | F>);
  },
  async countVisibleAgentDefinitions(domainId: string, view: ObjectVisibilityRange, { includeSystem }: Pick<AgentDefinitionRead, "includeSystem">) {
    const canView = visibilityMatcher(view);
    return (await loadDomainAgents(domainId)).filter(agent =>
      (includeSystem || agent.application_id === "agents") && canView(agent),
    ).length;
  },
  async agents(domainId: string): Promise<AgentRow[]> {
    return (await loadDomainAgents(domainId)).filter(agent => agent.application_id === "agents");
  },
  async registeredAgentIds(domainId: string, ids: readonly string[]): Promise<string[]> {
    if (!ids.length) return [];
    const items = await getStoredProductRevisions(
      domainId,
      [...new Set(ids)].map(id => ({ kind: "AGENT" as const, id })),
    );
    return items.map(item => item.id);
  },
  async channelAgents(domainId: string): Promise<AgentRow[]> {
    return loadDomainAgents(domainId);
  },
  async appBuilder(domainId: string): Promise<AgentRow> {
    return (await loadDomainAgents(domainId)).find(agent => agent.kind === APP_BUILDER_KIND)!;
  },
  async opsDiagnosis(domainId: string): Promise<AgentRow | undefined> {
    return (await loadDomainAgents(domainId)).find(agent => agent.kind === OPS_DIAGNOSIS_KIND);
  },
  async findAgentsByIds(domainId: string, ids: readonly string[]): Promise<Map<string, AgentRow>> {
    if (!ids.length) return new Map();
    const records = await getStoredProducts(domainId, "AGENT", ids);
    return new Map([...records.entries()].map(([id, record]) => [id, agentRowFromStoredRecord(record)]));
  },
  async findAgent(id: string, domainId: string): Promise<AgentRow | undefined> {
    const record = await getStoredProduct(domainId, "AGENT", id);
    return record ? agentRowFromStoredRecord(record) : undefined;
  },
  async agent(id: string, owner: AssistantOwner): Promise<AgentRow> {
    const agent = await this.findAgent(id, owner.domainId);
    if (!agent) throw new HttpError(404, "Agent not found", "NOT_FOUND");
    return agent;
  },
  async session(
    id: string,
    owner: AssistantOwner,
    c: pg.Pool | pg.PoolClient = db(),
  ): Promise<SessionRow> {
    const r = await c.query<Omit<SessionRow, "application_id">>(
      `SELECT * FROM ${table("assistant_sessions")} WHERE id=$1 AND domain_id=$2 AND owner_id=$3`,
      [id, owner.domainId, owner.userId],
    );
    if (!r.rowCount)
      throw new HttpError(404, "Conversation not found", "NOT_FOUND");
    const row = r.rows[0]!;
    const agent = await this.findAgent(row.agent_id, owner.domainId);
    return { ...row, application_id: agent?.application_id ?? null };
  },
  /** The same owner/domain rule as session(), batched for a list's readability check. */
  async readableSessions(owner: AssistantOwner, ids: string[]): Promise<Set<string>> {
    if (!ids.length) return new Set();
    const rows = (await db().query(
      `SELECT id FROM ${table("assistant_sessions")} WHERE id=ANY($1::uuid[]) AND domain_id=$2 AND owner_id=$3`,
      [ids, owner.domainId, owner.userId],
    )).rows;
    return new Set(rows.map((row) => row.id));
  },
  async domainSession(id: string, domainId: string): Promise<SessionRow> {
    const r = await db().query<Omit<SessionRow, "application_id">>(
      `SELECT * FROM ${table("assistant_sessions")} WHERE id=$1 AND domain_id=$2`,
      [id, domainId],
    );
    if (!r.rowCount)
      throw new HttpError(404, "Conversation not found", "NOT_FOUND");
    const row = r.rows[0]!;
    const agent = await this.findAgent(row.agent_id, domainId);
    return { ...row, application_id: agent?.application_id ?? null };
  },
  /** The owner's latest conversations that ran at least once, newest first; scheduled runs do not count. */
  async recentConversations(
    owner: AssistantOwner,
  ): Promise<HomeState["recentConversations"]> {
    const result = await db().query(
      `SELECT id AS "sessionId", agent_id AS "agentId", title, updated_at AS "updatedAt"
       FROM ${table("assistant_sessions")}
       WHERE domain_id=$1 AND owner_id=$2 AND latest_run_id IS NOT NULL AND origin='user' AND archived_at IS NULL
       ORDER BY updated_at DESC, id DESC
       LIMIT 6`,
      [owner.domainId, owner.userId],
    );
    return result.rows.map((row) => ({
      sessionId: row.sessionId,
      agentId: row.agentId,
      title: row.title,
      updatedAt: row.updatedAt.toISOString(),
    }));
  },
  /** Lists sessions private to the current user and domain, ordered for keyset pagination. */
  async listSessions(owner: AssistantOwner, options: SessionListOptions) {
    const search = options.search?.trim();
    const needsAllDomainAgents =
      Boolean(search)
      || options.agentKinds !== undefined
      || options.applicationId !== undefined
      || options.excludeAgentKinds !== undefined;
    const domainAgents = needsAllDomainAgents ? await this.channelAgents(owner.domainId) : undefined;
    const params: unknown[] = [owner.domainId, owner.userId];
    const where = ["s.domain_id=$1", "s.owner_id=$2", options.archived ? "s.archived_at IS NOT NULL" : "s.archived_at IS NULL"];
    const bind = (value: unknown) => {
      params.push(value);
      return `$${params.length}`;
    };
    if (options.origins !== undefined) where.push(`s.origin=ANY(${bind(options.origins)}::text[])`);
    if (options.hasRun) where.push("s.latest_run_id IS NOT NULL");
    if (search) {
      const pattern = bind(`%${search.replace(/[\\%_]/g, "\\$&")}%`);
      const lowered = search.toLowerCase();
      const matchedAgentIds = domainAgents!
        .filter(agent => agent.name.toLowerCase().includes(lowered))
        .map(agent => agent.id);
      where.push(
        matchedAgentIds.length > 0
          ? `(s.title ILIKE ${pattern} ESCAPE '\\' OR s.agent_id=ANY(${bind(matchedAgentIds)}::uuid[]))`
          : `s.title ILIKE ${pattern} ESCAPE '\\'`,
      );
    }
    if (options.agentId !== undefined) where.push(`s.agent_id=${bind(options.agentId)}`);
    if (options.agentIds !== undefined) where.push(`s.agent_id=ANY(${bind(options.agentIds)}::uuid[])`);
    if (options.agentKinds !== undefined || options.applicationId !== undefined || options.excludeAgentKinds !== undefined) {
      let matchingAgents = domainAgents!;
      if (options.agentKinds !== undefined) {
        const kinds = new Set(options.agentKinds);
        matchingAgents = matchingAgents.filter(agent => kinds.has(agent.kind));
      }
      if (options.applicationId !== undefined) {
        matchingAgents = matchingAgents.filter(agent => agent.application_id === options.applicationId);
      }
      if (options.excludeAgentKinds !== undefined) {
        const excluded = new Set(options.excludeAgentKinds);
        matchingAgents = matchingAgents.filter(agent => !excluded.has(agent.kind));
      }
      where.push(`s.agent_id=ANY(${bind(matchingAgents.map(agent => agent.id))}::uuid[])`);
    }
    if (options.workspaceId === null) where.push("s.workspace_id IS NULL");
    else if (options.workspaceId !== undefined) where.push(`s.workspace_id=${bind(options.workspaceId)}`);
    if (options.after) {
      where.push(`(s.updated_at,s.id)<(${bind(options.after.updatedAt)}::timestamptz,${bind(options.after.id)}::uuid)`);
    }
    // Keep PostgreSQL's microseconds in the cursor; the displayed Date has millisecond precision.
    const result = await db().query<Omit<SessionRow, "application_id"> & { cursorUpdatedAt: string }>(
      `SELECT s.*,
              to_char(s.updated_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"') AS "cursorUpdatedAt"
       FROM ${table("assistant_sessions")} s
       WHERE ${where.join(" AND ")}
       ORDER BY s.updated_at DESC, s.id DESC
       LIMIT ${bind(options.limit ?? 20)}`,
      params,
    );
    const agentById = domainAgents
      ? new Map(domainAgents.map(agent => [agent.id, agent]))
      : await this.findAgentsByIds(owner.domainId, result.rows.map(row => row.agent_id));
    return result.rows.map(row => {
      const agent = agentById.get(row.agent_id);
      return {
        ...row,
        application_id: agent?.application_id ?? null,
        agentName: agent?.name ?? null,
        agentKind: agent?.kind ?? null,
      };
    });
  },
  /** Batch reads session metadata owned by the current user in the current domain. */
  async ownedSessionsByIds(
    owner: AssistantOwner,
    ids: readonly string[],
  ): Promise<Map<string, { sessionId: string; agentId: string; agentName: string; title: string; updatedAt: string }>> {
    if (!ids.length) return new Map();
    const result = await db().query<{
      sessionId: string;
      agentId: string;
      title: string;
      updatedAt: Date;
    }>(
      `SELECT s.id AS "sessionId", s.agent_id AS "agentId", s.title, s.updated_at AS "updatedAt"
       FROM ${table("assistant_sessions")} s
       WHERE s.id = ANY($1::uuid[]) AND s.domain_id=$2 AND s.owner_id=$3`,
      [ids, owner.domainId, owner.userId],
    );
    const agentsById = await this.findAgentsByIds(owner.domainId, result.rows.map(row => row.agentId));
    return new Map(result.rows.map(row => [row.sessionId, {
      sessionId: row.sessionId,
      agentId: row.agentId,
      agentName: agentsById.get(row.agentId)?.name ?? "",
      title: row.title,
      updatedAt: row.updatedAt.toISOString(),
    }]));
  },
  /** Archive is a list filter; the underlying session and its files remain intact. */
  async setBuilderSessionArchived(owner: AssistantOwner, sessionId: string, archived: boolean) {
    const builder = await this.appBuilder(owner.domainId);
    if (!builder) throw new HttpError(404, "Conversation not found", "NOT_FOUND");
    const result = await db().query(
      `UPDATE ${table("assistant_sessions")}
          SET archived_at=CASE WHEN $5::boolean THEN COALESCE(archived_at, NOW()) ELSE NULL END
        WHERE id=$1 AND domain_id=$2 AND owner_id=$3 AND agent_id=$4 AND workspace_id IS NOT NULL`,
      [sessionId, owner.domainId, owner.userId, builder.id, archived],
    );
    if (!result.rowCount) throw new HttpError(404, "Conversation not found", "NOT_FOUND");
  },
  /** Updates the title of a session owned by the current user. */
  async renameSession(
    owner: AssistantOwner,
    sessionId: string,
    title: string,
  ): Promise<{ sessionId: string; agentId: string; title: string; updatedAt: string }> {
    const trimmed = title.trim();
    if (!trimmed || trimmed.length > 200)
      throw new HttpError(400, "Session title must be between 1 and 200 characters", "INVALID_REQUEST");
    const result = await db().query<{ sessionId: string; agentId: string; title: string; updatedAt: Date }>(
      `UPDATE ${table("assistant_sessions")}
       SET title=$4
       WHERE id=$1 AND domain_id=$2 AND owner_id=$3
       RETURNING id AS "sessionId", agent_id AS "agentId", title, updated_at AS "updatedAt"`,
      [sessionId, owner.domainId, owner.userId, trimmed],
    );
    if (!result.rowCount)
      throw new HttpError(404, "Conversation not found", "NOT_FOUND");
    const row = result.rows[0]!;
    return {
      sessionId: row.sessionId,
      agentId: row.agentId,
      title: row.title,
      updatedAt: row.updatedAt.toISOString(),
    };
  },
  async create(id: string, owner: AssistantOwner, agentId: string, origin: SessionRow["origin"] = "user", workspaceId?: string, fromChannel = false) {
    const same = (row: SessionRow, workspace: string | null) =>
      row.agent_id === agentId && row.workspace_id === workspace;
    return transaction(async (tx) => {
    await lockSessionClaim(tx, id);
    const existing = await tx.query(
      `SELECT id FROM ${table("assistant_sessions")} WHERE id=$1`,
      [id],
    );
    if (existing.rowCount) {
      const row = await this.session(id, owner, tx);
      if (!same(row, workspaceId ?? null))
        throw new HttpError(
          409,
          "Idempotency key reused",
          "IDEMPOTENCY_CONFLICT",
        );
      return { row, replayed: true };
    }
    await assertUnclaimedSession(tx, id, owner, fromChannel);
    const a = await this.agent(agentId, owner);
    if (!a.enabled)
      throw new HttpError(409, "Agent disabled", "AGENT_DISABLED");
    const boundWorkspace = workspaceId ?? null;
    if (isAppBuilderKind(a.kind) && !boundWorkspace)
      throw new HttpError(400, "App builder conversations require a workspace", "INVALID_REQUEST");
    const r = await tx.query(
      `INSERT INTO ${table("assistant_sessions")} (id,domain_id,owner_id,agent_id,origin,workspace_id) VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING`,
      [id, owner.domainId, owner.userId, agentId, origin, boundWorkspace],
    );
    const row = await this.session(id, owner, tx);
    if (!same(row, boundWorkspace))
      throw new HttpError(
        409,
        "Idempotency key reused",
        "IDEMPOTENCY_CONFLICT",
      );
    return { row, replayed: !r.rowCount };
    });
  },
  /** A turn found by the service in its domain, with the owner the service then acts for. */
  async domainTurn(id: string, domainId: string): Promise<TurnRow & AssistantOwner> {
    const r = await db().query(
      `SELECT t.*,s.domain_id AS "domainId",s.owner_id AS "userId" FROM ${table("assistant_turns")} t JOIN ${table("assistant_sessions")} s ON s.id=t.session_id WHERE t.id=$1 AND s.domain_id=$2`,
      [id, domainId],
    );
    if (!r.rowCount) throw new HttpError(404, "Run not found", "NOT_FOUND");
    return r.rows[0];
  },
  async turn(id: string, owner: AssistantOwner): Promise<TurnRow> {
    const r = await db().query(
      `SELECT t.* FROM ${table("assistant_turns")} t JOIN ${table("assistant_sessions")} s ON s.id=t.session_id WHERE t.id=$1 AND s.domain_id=$2 AND s.owner_id=$3`,
      [id, owner.domainId, owner.userId],
    );
    if (!r.rowCount) throw new HttpError(404, "Run not found", "NOT_FOUND");
    return r.rows[0];
  },
  async reserve(
    sessionId: string,
    id: string,
    message: string,
    owner: AssistantOwner,
    classNames: string[],
  ) {
    return transaction(async (c) => {
      await this.session(sessionId, owner, c);
      await c.query(
        `SELECT id FROM ${table("assistant_sessions")} WHERE id=$1 FOR UPDATE`,
        [sessionId],
      );
      const old = await c.query(
        `SELECT * FROM ${table("assistant_turns")} WHERE id=$1`,
        [id],
      );
      if (old.rowCount) {
        if (
          old.rows[0].session_id !== sessionId ||
          old.rows[0].input_hash !==
            createHash("sha256").update(message).digest("hex")
        )
          throw new HttpError(
            409,
            "Idempotency key reused",
            "IDEMPOTENCY_CONFLICT",
          );
        return { row: old.rows[0] as TurnRow, replayed: true };
      }
      const result = await c.query(
        `INSERT INTO ${table("assistant_turns")} (id,session_id,request_seq,input_hash,class_names) SELECT $1,$2,COALESCE(MAX(request_seq),-1)+1,$3,$4 FROM ${table("assistant_turns")} WHERE session_id=$2 RETURNING *`,
        [
          id,
          sessionId,
          createHash("sha256").update(message).digest("hex"),
          JSON.stringify(classNames),
        ],
      );
      return { row: result.rows[0] as TurnRow, replayed: false };
    });
  },
  async recordRetrievalScope(id: string, owner: AssistantOwner, scopeId: string) {
    await db().query(`UPDATE ${table("assistant_turns")} t SET retrieval_scope_id=$4 FROM ${table("assistant_sessions")} s WHERE t.session_id=s.id AND t.id=$1 AND s.domain_id=$2 AND s.owner_id=$3`, [id,owner.domainId,owner.userId,scopeId]);
  },
  async recordGovernanceWindow(id: string, owner: AssistantOwner, recordId: string) {
    await db().query(`UPDATE ${table("assistant_turns")} t SET governance_record_id=$4 FROM ${table("assistant_sessions")} s WHERE t.session_id=s.id AND t.id=$1 AND s.domain_id=$2 AND s.owner_id=$3`, [id,owner.domainId,owner.userId,recordId]);
  },
  async governanceWindow(id: string, owner: AssistantOwner): Promise<string | null> {
    const row=(await db().query(`SELECT t.governance_record_id FROM ${table("assistant_turns")} t JOIN ${table("assistant_sessions")} s ON s.id=t.session_id WHERE t.id=$1 AND s.domain_id=$2 AND s.owner_id=$3`,[id,owner.domainId,owner.userId])).rows[0];
    return row?.governance_record_id ?? null;
  },
  async admitted(id: string, message: string) {
    await transaction(async (c) => {
      const r = await c.query(
        `UPDATE ${table("assistant_turns")} SET admitted=true WHERE id=$1 AND NOT admitted RETURNING session_id`,
        [id],
      );
      if (r.rowCount)
        await c.query(
          `UPDATE ${table("assistant_sessions")} SET title=CASE WHEN latest_run_id IS NULL THEN $2 ELSE title END,latest_run_id=$3,updated_at=now() WHERE id=$1`,
          [r.rows[0].session_id, message, id],
        );
    });
  },
  async settled(id: string) {
    await db().query(`UPDATE ${table("assistant_turns")} SET settled=true WHERE id=$1`, [id]);
  },
  async markQualityPending(id: string) {
    await db().query(`UPDATE ${table("assistant_turns")} SET quality_pending=true WHERE id=$1`, [id]);
  },
  async clearQualityPending(id: string) {
    await db().query(`UPDATE ${table("assistant_turns")} SET quality_pending=false WHERE id=$1 AND quality_pending`, [id]);
  },
  /** Turns not yet settled, oldest first and after the given position, with the owner needed to finish them. */
  async unsettled(limit: number, after?: { createdAt: Date; id: string }): Promise<(TurnRow & AssistantOwner)[]> {
    return (
      await db().query(
        `SELECT t.*,s.domain_id AS "domainId",s.owner_id AS "userId" FROM ${table("assistant_turns")} t
         JOIN ${table("assistant_sessions")} s ON s.id=t.session_id
         WHERE NOT t.settled AND ($2::timestamptz IS NULL OR (t.created_at,t.id)>($2,$3::uuid))
         ORDER BY t.created_at,t.id LIMIT $1`,
        [limit, after?.createdAt ?? null, after?.id ?? null],
      )
    ).rows;
  },
  /** Settled turns still awaiting quality check completion, oldest first and after the given position. */
  async qualityPending(limit: number, after?: { createdAt: Date; id: string }): Promise<(TurnRow & AssistantOwner)[]> {
    return (
      await db().query(
        `SELECT t.*,s.domain_id AS "domainId",s.owner_id AS "userId" FROM ${table("assistant_turns")} t
         JOIN ${table("assistant_sessions")} s ON s.id=t.session_id
         WHERE t.settled AND t.quality_pending AND ($2::timestamptz IS NULL OR (t.created_at,t.id)>($2,$3::uuid))
         ORDER BY t.created_at,t.id LIMIT $1`,
        [limit, after?.createdAt ?? null, after?.id ?? null],
      )
    ).rows;
  },
  async turns(sessionId: string): Promise<TurnRow[]> {
    return (
      await db().query(
        `SELECT * FROM ${table("assistant_turns")} WHERE session_id=$1 AND admitted ORDER BY request_seq`,
        [sessionId],
      )
    ).rows;
  },
};
