import { createHash } from "node:crypto";
import { readStoredPanelOperationIntent, type PanelHumanOperationIntent, type PanelOperationIntent, type PanelOperationOutcome } from "@ontomato/contracts/panel-agent";
import type { PanelObjectIdentity } from "@ontomato/contracts/panel-manifest";
import type { AgentSessionRef } from "@ontomato/contracts/agent-channel";
import { getPostgresPool, qualifiedTable as t } from "../../infrastructure/postgres";
import { transaction } from "../../infrastructure/postgres-transaction";
import { HttpError } from "../../utils/errors";
import type { AssistantOwner } from "../assistant/store";

import { panelSecretStore } from "./secret-store";

const db = () => getPostgresPool();

function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value as Record<string, unknown>).sort()
      .map(key => `${JSON.stringify(key)}:${stableJson((value as Record<string, unknown>)[key])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

export function isGewuTerminalUnknownOutcome(outcome: unknown): boolean {
  if (!outcome || typeof outcome !== "object") return false;
  const row = outcome as { kind?: unknown; items?: unknown };
  if (row.kind === "unknown") return true;
  return row.kind === "batch" && Array.isArray(row.items)
    && row.items.some(item => (item as { outcome?: { kind?: unknown } } | null)?.outcome?.kind === "unknown");
}

export function isGewuUnsettledOutcome(outcome: unknown): boolean {
  return outcome == null || isGewuTerminalUnknownOutcome(outcome);
}

const unknownOutcome = isGewuTerminalUnknownOutcome;

/** Only a recorded terminal unknown can be reconciled; null means the dispatch may still be running. */
export const GEWU_TERMINAL_UNKNOWN_SQL = `(
  intent->'outcome'->>'kind'='unknown'
  OR (intent->'outcome'->>'kind'='batch' AND intent->'outcome'->'items' @> '[{"outcome":{"kind":"unknown"}}]'::jsonb)
)`;

const unsettledSql = `(
  intent->'outcome' IS NULL
  OR intent->>'outcome' IS NULL
  OR ${GEWU_TERMINAL_UNKNOWN_SQL}
)`;

// The JSONB args value is an array: index 0 and 2 are integers, not text keys.
// Keep the extracted payload parenthesized before subtracting concurrency/session
// tokens so PostgreSQL never parses the subtraction against the path expression.
export const GEWU_WRITE_MATCH_SQL = `intent->'call'->'input'->'args'->>0=$3
  AND (intent->'call'->'input'->'args'->2->>'action')=$4
  AND ((intent->'call'->'input'->'args'->2->'payload')
    - 'scope_hash' - 'expected_revision' - 'expected_effect' - 'session_id')=$5::jsonb`;

export interface GewuWriteGuard {
  readonly ontologyId: number;
  readonly action: string;
  /** Intended effect with session and optimistic-concurrency tokens removed. */
  readonly effectPayload: Readonly<Record<string, unknown>>;
  readonly supersedeReason: { readonly code: string; readonly message: string };
}

export const panelOperationStore = {
  async getRaw(owner: AssistantOwner, id: string): Promise<unknown> {
    const row = (await db().query(`SELECT intent FROM ${t("panel_operation_intents")} WHERE domain_id=$1 AND owner_id=$2 AND id=$3`, [owner.domainId,owner.userId,id])).rows[0];
    if (!row) throw new HttpError(404,"Operation intent not found","NOT_FOUND");
    return row.intent;
  },
  async get(owner: AssistantOwner, id: string) {
    const row = (await db().query(`SELECT intent FROM ${t("panel_operation_intents")} WHERE domain_id=$1 AND owner_id=$2 AND id=$3`, [owner.domainId,owner.userId,id])).rows[0];
    if (!row) throw new HttpError(404,"Operation intent not found","NOT_FOUND");
    return readStoredPanelOperationIntent(row.intent);
  },
  async listUnsettledGewuWrites(owner: AssistantOwner) {
    const { rows } = await db().query<{ id: string; intent: unknown }>(
      `SELECT id,intent FROM ${t("panel_operation_intents")}
       WHERE domain_id=$1 AND owner_id=$2
         AND intent->'operation'->>'handlerRef'='gewu.writeOntology'
         AND intent->>'dispatched'='true'
         AND intent->'invalidated' IS NULL
         AND intent->'writeResolution' IS NULL
         AND ${unsettledSql}
       ORDER BY id`,
      [owner.domainId, owner.userId],
    );
    // Keep raw rows for the owner-scoped view: historical intents cannot always
    // satisfy the current intent schema, but still block the same write and must
    // remain visible to an explicit owner reconciliation.
    return rows.map(row => ({ id: String(row.id), intent: row.intent }));
  },
  async listPlatformOntologyPublishIntents(owner: AssistantOwner) {
    const { rows } = await db().query<{ id: string; intent: unknown }>(
      `SELECT id,intent FROM ${t("panel_operation_intents")}
       WHERE domain_id=$1
         AND intent->'operation'->>'handlerRef'='gewu.publishPlatformOntology'
         AND intent->>'dispatched'='true'
         AND intent->'invalidated' IS NULL
       ORDER BY id`,
      [owner.domainId],
    );
    // Keep raw rows for the domain-scoped publisher service: one domain/ontology's positive
    // confirmation history is the only basis for definition attribution, while
    // unresolved publish intents block the same ontology until read-only review.
    return rows.map(row => ({ id: String(row.id), intent: row.intent }));
  },
  async find(owner: AssistantOwner, id: string) {
    const row = (await db().query(`SELECT intent,owner_id FROM ${t("panel_operation_intents")} WHERE domain_id=$1 AND id=$2`, [owner.domainId,id])).rows[0];
    if (!row) return null;
    if (row.owner_id !== owner.userId) throw new HttpError(403,"Operation belongs to another user","FORBIDDEN");
    return readStoredPanelOperationIntent(row.intent);
  },
  async insert(owner: AssistantOwner, intent: PanelOperationIntent) {
    const questionId = intent.source.kind === "agent-page" ? intent.source.questionId : null;
    await db().query(`INSERT INTO ${t("panel_operation_intents")} (domain_id,id,owner_id,question_id,intent) VALUES($1,$2,$3,$4,$5) ON CONFLICT(domain_id,id) DO NOTHING`, [owner.domainId,intent.intentId,owner.userId,questionId,intent]);
    return this.get(owner,intent.intentId);
  },
  /**
   * Persist a GeWu write only while no dispatched write with the same target and
   * intended effect is still unsettled. The advisory lock and insert share one
   * database transaction, so two Node workers cannot both pass a check-then-insert
   * race. Undispatched intents are safe to supersede because dispatch claims them
   * atomically before any owner call; settled refusals/failures are not blockers.
   */
  async insertGuardedGewuWrite(
    owner: AssistantOwner,
    intent: PanelHumanOperationIntent,
    guard: GewuWriteGuard,
  ): Promise<
    | { readonly kind: "inserted"; readonly intent: PanelHumanOperationIntent; readonly supersededIds: readonly string[] }
    | { readonly kind: "existing"; readonly intent: PanelHumanOperationIntent; readonly supersededIds: readonly string[] }
    | { readonly kind: "blocked"; readonly intentId: string; readonly state: "in-flight" | "unknown" }
  > {
    const effect = JSON.stringify(guard.effectPayload);
    const lockKey = createHash("sha256").update(stableJson([
      owner.domainId, owner.userId, "gewu.writeOntology", guard.ontologyId, guard.action, guard.effectPayload,
    ])).digest("hex");
    const reason = JSON.stringify(guard.supersedeReason);
    const result = await transaction(async client => {
      await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [lockKey]);
      const { rows } = await client.query<{ id: string; intent: unknown }>(
        `SELECT id,intent FROM ${t("panel_operation_intents")}
         WHERE domain_id=$1 AND owner_id=$2
           AND intent->'operation'->>'handlerRef'='gewu.writeOntology'
           AND intent->'invalidated' IS NULL
           AND (
             intent->>'dispatched'='false'
             OR (${unsettledSql} AND intent->'writeResolution' IS NULL)
           )
           AND ${GEWU_WRITE_MATCH_SQL}
         ORDER BY id
         FOR UPDATE`,
        [owner.domainId, owner.userId, String(guard.ontologyId), guard.action, effect],
      );
      for (const row of rows) {
        const raw = row.intent && typeof row.intent === "object" ? row.intent as Record<string, unknown> : {};
        if (raw.invalidated) continue;
        if (raw.dispatched === true && raw.writeResolution === undefined) {
          if (raw.outcome === null || raw.outcome === undefined)
            return { kind: "blocked" as const, intentId: row.id, state: "in-flight" as const };
          if (unknownOutcome(raw.outcome))
            return { kind: "blocked" as const, intentId: row.id, state: "unknown" as const };
        }
      }
      const source = intent.source.kind === "agent-page" ? intent.source : null;
      const existing = rows.find(row => {
        const raw = row.intent && typeof row.intent === "object" ? row.intent as Record<string, unknown> : {};
        if (raw.dispatched !== false || raw.invalidated) return false;
        const candidate = raw.source && typeof raw.source === "object" ? raw.source as Record<string, unknown> : null;
        if (!source || !candidate || candidate.kind !== "agent-page") return false;
        return candidate.sessionId === source.sessionId && candidate.runId === source.runId;
      });
      let reused: PanelHumanOperationIntent | null = null;
      if (existing) {
        try {
          const parsed = readStoredPanelOperationIntent(existing.intent);
          if (parsed.kind === "current") reused = parsed.intent;
        } catch {
          // A malformed legacy pending row is still undispatched, so it is safe to
          // supersede below rather than silently reuse an unreadable intent.
        }
      }
      const invalidateIds = rows.map(row => row.id).filter(id => id !== reused?.intentId);
      if (invalidateIds.length) {
        await client.query(
          `UPDATE ${t("panel_operation_intents")}
           SET intent=jsonb_set(intent,'{invalidated}',$4::jsonb)
           WHERE domain_id=$1 AND owner_id=$2 AND id=ANY($3::uuid[])
             AND intent->>'dispatched'='false' AND intent->'invalidated' IS NULL`,
          [owner.domainId, owner.userId, invalidateIds, reason],
        );
      }
      if (reused) return { kind: "existing" as const, intent: reused, supersededIds: invalidateIds };
      await client.query(
        `INSERT INTO ${t("panel_operation_intents")} (domain_id,id,owner_id,question_id,intent)
         VALUES($1,$2,$3,$4,$5) ON CONFLICT(domain_id,id) DO NOTHING`,
        [owner.domainId, intent.intentId, owner.userId,
          intent.source.kind === "agent-page" ? intent.source.questionId : null, intent],
      );
      return { kind: "inserted" as const, intent, supersededIds: invalidateIds };
    });
    for (const id of result.kind === "blocked" ? [] : result.supersededIds) panelSecretStore.remove(owner, id);
    return result;
  },
  async recordWriteResolution(
    owner: AssistantOwner,
    id: string,
    resolution: NonNullable<PanelHumanOperationIntent["writeResolution"]>,
  ): Promise<boolean> {
    const result = await db().query(
      `UPDATE ${t("panel_operation_intents")}
       SET intent=jsonb_set(intent,'{writeResolution}',$4::jsonb)
       WHERE domain_id=$1 AND owner_id=$2 AND id=$3
         AND intent->'operation'->>'handlerRef'='gewu.writeOntology'
         AND intent->>'dispatched'='true'
         AND intent->'writeResolution' IS NULL
         AND ${GEWU_TERMINAL_UNKNOWN_SQL}
       RETURNING id`,
      [owner.domainId, owner.userId, id, JSON.stringify(resolution)],
    );
    return (result.rowCount ?? 0) > 0;
  },
  async findByAgentToolCall(owner: AssistantOwner, runId: string, toolCallId: string) {
    const row = (await db().query(
      `SELECT intent FROM ${t("panel_operation_intents")}
       WHERE domain_id=$1 AND owner_id=$2
         AND intent->'source'->>'kind'='agent-page'
         AND intent->'source'->>'runId'=$3
         AND intent->'source'->>'toolCallId'=$4
       LIMIT 1`,
      [owner.domainId, owner.userId, runId, toolCallId],
    )).rows[0];
    return row ? readStoredPanelOperationIntent(row.intent) : null;
  },
  async findAgentPageQuestion(owner: AssistantOwner, questionId: string) {
    const row = (await db().query(
      `SELECT intent FROM ${t("panel_operation_intents")}
       WHERE domain_id=$1 AND owner_id=$2 AND question_id=$3
         AND intent->'source'->>'kind'='agent-page'
       LIMIT 1`,
      [owner.domainId, owner.userId, questionId],
    )).rows[0];
    return row ? readStoredPanelOperationIntent(row.intent) : null;
  },
  async cancelIntent(owner: AssistantOwner, id: string, reason: { code: string; message: string }): Promise<boolean> {
    const result = await db().query(
      `UPDATE ${t("panel_operation_intents")}
       SET intent=jsonb_set(intent,'{invalidated}',$4::jsonb)
       WHERE domain_id=$1 AND owner_id=$2 AND id=$3
         AND intent->>'dispatched'='false'
         AND intent->'invalidated' IS NULL
       RETURNING id`,
      [owner.domainId, owner.userId, id, JSON.stringify(reason)],
    );
    if (result.rowCount) panelSecretStore.remove(owner, id);
    return (result.rowCount ?? 0) > 0;
  },
  async cancelPendingAgentPageQuestion(
    owner: AssistantOwner,
    questionId: string,
    reason: { code: string; message: string },
  ): Promise<{ intentId: string; intent?: PanelOperationIntent } | null> {
    const row = (await db().query<{ id: string; intent?: unknown }>(
      `UPDATE ${t("panel_operation_intents")}
       SET intent=jsonb_set(intent,'{invalidated}',$4::jsonb)
       WHERE domain_id=$1 AND owner_id=$2 AND question_id=$3
         AND intent->'source'->>'kind'='agent-page'
         AND intent->>'dispatched'='false'
         AND intent->'invalidated' IS NULL
       RETURNING id, intent`,
      [owner.domainId, owner.userId, questionId, JSON.stringify(reason)],
    )).rows[0];
    if (!row) return null;
    panelSecretStore.remove(owner, row.id);
    if (row.intent === undefined) return { intentId: row.id };
    const parsed = readStoredPanelOperationIntent(row.intent);
    return parsed.kind === "current" ? { intentId: row.id, intent: parsed.intent } : { intentId: row.id };
  },
  async invalidatePendingMatchingIntents(
    owner: AssistantOwner,
    excludeIntentId: string,
    match: { handlerRef: string; matchInputValues: Readonly<Record<string, unknown>> },
    reason: { code: string; message: string },
  ): Promise<PanelOperationIntent[]> {
    const { rows } = await db().query<{ id: string; intent: unknown }>(
      `UPDATE ${t("panel_operation_intents")}
       SET intent=jsonb_set(intent,'{invalidated}',$6::jsonb)
       WHERE domain_id=$1 AND owner_id=$2 AND id<>$3
         AND intent->'source'->>'kind'='agent-page'
         AND question_id IS NOT NULL
         AND intent->>'dispatched'='false'
         AND intent->'invalidated' IS NULL
         AND intent->'operation'->>'handlerRef'=$4
         AND intent->'call'->'input'->'values' @> $5::jsonb
       RETURNING id, intent`,
      [owner.domainId, owner.userId, excludeIntentId, match.handlerRef, JSON.stringify(match.matchInputValues), JSON.stringify(reason)],
    );
    const settled: PanelOperationIntent[] = [];
    for (const row of rows) {
      panelSecretStore.remove(owner, row.id);
      const parsed = readStoredPanelOperationIntent(row.intent);
      if (parsed.kind === "current") settled.push(parsed.intent);
    }
    return settled;
  },
  async invalidatePendingObjectWrites(
    owner: AssistantOwner,
    excludeIntentId: string,
    objects: readonly PanelObjectIdentity[],
    reason: { code: string; message: string },
  ): Promise<void> {
    const targets = objects.map(({ objectType, primaryKey }) => ({ target: { kind: "object", objectType, primaryKey } }));
    const { rows } = await db().query<{ id: string }>(
      `UPDATE ${t("panel_operation_intents")}
       SET intent=jsonb_set(intent,'{invalidated}',$5::jsonb)
       WHERE domain_id=$1 AND owner_id=$2 AND id<>$3
         AND intent->'source'->>'kind'='agent-page'
         AND question_id IS NOT NULL
         AND intent->>'dispatched'='false'
         AND intent->'invalidated' IS NULL
         AND EXISTS (
           SELECT 1 FROM jsonb_array_elements($4::jsonb) AS affected(call)
           WHERE intent->'call' @> affected.call
              OR intent->'calls' @> jsonb_build_array(affected.call)
         )
       RETURNING id`,
      [owner.domainId, owner.userId, excludeIntentId, JSON.stringify(targets), JSON.stringify(reason)],
    );
    for (const { id } of rows) panelSecretStore.remove(owner, id);
  },
  async claim(owner: AssistantOwner, intent: PanelOperationIntent) {
    return (await db().query(`UPDATE ${t("panel_operation_intents")} SET intent=$4::jsonb WHERE domain_id=$1 AND owner_id=$2 AND id=$3 AND intent->>'dispatched'='false' AND intent->'invalidated' IS NULL RETURNING id`, [owner.domainId,owner.userId,intent.intentId,{...intent,dispatched:true}])).rowCount !== 0;
  },
  async outcome(owner: AssistantOwner, id: string, outcome: PanelOperationOutcome) {
    await db().query(`UPDATE ${t("panel_operation_intents")} SET intent=jsonb_set(intent,'{outcome}',$4::jsonb) WHERE domain_id=$1 AND owner_id=$2 AND id=$3`, [owner.domainId,owner.userId,id,JSON.stringify(outcome)]);
  },
  async setGewuPublishProgress(owner: AssistantOwner, id: string, progress: unknown): Promise<boolean> {
    const result = await db().query(
      `UPDATE ${t("panel_operation_intents")}
       SET intent=jsonb_set(intent,'{gewuPublishProgress}',$4::jsonb)
       WHERE domain_id=$1 AND owner_id=$2 AND id=$3
         AND intent->'operation'->>'handlerRef'='gewu.publishPlatformOntology'
         AND intent->>'dispatched'='true' AND intent->'invalidated' IS NULL
       RETURNING id`,
      [owner.domainId, owner.userId, id, JSON.stringify(progress)],
    );
    return (result.rowCount ?? 0) > 0;
  },
  /**
   * Atomically claims execution for one confirmed publication plan. The advisory
   * lock is domain-scoped for this handler, so different plan hashes racing for
   * the same ontology cannot both pass. Actual in-flight conflicts are scoped
   * to the target project/ontology. JSONB outcome/progress presence checks use
   * real JSON null semantics: missing keys and JSON null are both unset.
   */
  async claimGewuPublishExecution(
    owner: AssistantOwner,
    id: string,
    planHash: string,
    progress: unknown,
  ): Promise<boolean> {
    const lockKey = createHash("sha256").update(stableJson([
      owner.domainId, "gewu.publishPlatformOntology",
    ])).digest("hex");
    return transaction(async client => {
      await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1,0))", [lockKey]);
      const target = await client.query<{ id: string; intent: unknown }>(
        `SELECT id,intent FROM ${t("panel_operation_intents")}
         WHERE domain_id=$1 AND owner_id=$2 AND id=$3
         FOR UPDATE`,
        [owner.domainId, owner.userId, id],
      );
      const targetRow = target.rows[0];
      if (!targetRow) return false;
      const targetIntent = targetRow.intent && typeof targetRow.intent === "object"
        ? targetRow.intent as {
          dispatched?: unknown; invalidated?: unknown; outcome?: unknown;
          operation?: { handlerRef?: unknown };
          basis?: { planHash?: unknown; projectId?: unknown; ontologyId?: unknown };
          gewuPublishProgress?: unknown;
        }
        : null;
      if (!targetIntent || targetIntent.dispatched !== true || targetIntent.invalidated != null ||
          targetIntent.operation?.handlerRef !== "gewu.publishPlatformOntology" ||
          targetIntent.basis?.planHash !== planHash ||
          (targetIntent.outcome !== undefined && targetIntent.outcome !== null) ||
          (targetIntent.gewuPublishProgress !== undefined && targetIntent.gewuPublishProgress !== null)) {
        return false;
      }
      const projectId = Number(targetIntent.basis?.projectId);
      const ontologyId = Number(targetIntent.basis?.ontologyId);
      if (!Number.isSafeInteger(projectId) || projectId <= 0 ||
          !Number.isSafeInteger(ontologyId) || ontologyId <= 0) return false;
      const { rows } = await client.query<{ id: string; intent: unknown }>(
        `SELECT id,intent FROM ${t("panel_operation_intents")}
         WHERE domain_id=$1
           AND intent->'operation'->>'handlerRef'='gewu.publishPlatformOntology'
           AND intent->'basis'->>'projectId'=$2
           AND intent->'basis'->>'ontologyId'=$3
           AND intent->>'dispatched'='true' AND intent->'invalidated' IS NULL
           AND id<>$4
           AND (intent->'outcome' IS NULL OR intent->'outcome' = 'null'::jsonb)
           AND (
             intent->'gewuPublishProgress'->>'status'='running'
             OR (
               (intent->'gewuPublishProgress' IS NULL OR intent->'gewuPublishProgress' = 'null'::jsonb)
               AND (intent->'basis'->'publishPlan' IS NULL OR intent->'basis'->'publishPlan' = 'null'::jsonb)
             )
           )
         FOR UPDATE`,
        [owner.domainId, String(projectId), String(ontologyId), id],
      );
      if (rows.length) return false;
      const updated = await client.query(
        `UPDATE ${t("panel_operation_intents")}
         SET intent=jsonb_set(intent,'{gewuPublishProgress}',$5::jsonb)
         WHERE domain_id=$1 AND owner_id=$2 AND id=$3
           AND intent->'operation'->>'handlerRef'='gewu.publishPlatformOntology'
           AND intent->'basis'->>'planHash'=$4
           AND intent->>'dispatched'='true' AND intent->'invalidated' IS NULL
           AND (intent->'outcome' IS NULL OR intent->'outcome' = 'null'::jsonb)
           AND (intent->'gewuPublishProgress' IS NULL OR intent->'gewuPublishProgress' = 'null'::jsonb)
         RETURNING id`,
        [owner.domainId, owner.userId, id, planHash, JSON.stringify(progress)],
      );
      return (updated.rowCount ?? 0) > 0;
    });
  },
  async settings(owner: AssistantOwner, root: AgentSessionRef) {
    const row = (await db().query(`SELECT confirm_before_execute FROM ${t("panel_operation_settings")} WHERE domain_id=$1 AND owner_id=$2 AND provider_id=$3 AND session_id=$4`, [owner.domainId,owner.userId,root.providerId,root.sessionId])).rows[0];
    return {rootSession:root,confirmBeforeExecute:row ? row.confirm_before_execute as boolean : true};
  },
  async setSettings(owner: AssistantOwner, root: AgentSessionRef, confirm: boolean) {
    await db().query(`INSERT INTO ${t("panel_operation_settings")} AS settings (domain_id,owner_id,provider_id,session_id,confirm_before_execute) VALUES($1,$2,$3,$4,$5) ON CONFLICT(domain_id,provider_id,session_id) DO UPDATE SET confirm_before_execute=EXCLUDED.confirm_before_execute WHERE settings.owner_id=EXCLUDED.owner_id`, [owner.domainId,owner.userId,root.providerId,root.sessionId,confirm]);
    return this.settings(owner,root);
  },
};
