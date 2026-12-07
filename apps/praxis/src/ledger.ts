import crypto from "node:crypto";
import type { Db } from "./db.js";
import { DomainRegistry, quoteSchema } from "./registry.js";
import type {
  AssignmentRequest,
  Decider,
  InvocationMode,
  RunRecord,
  RunEventRecord,
  RunStatus,
  RunTemplate,
  StepRecord,
  StepActorPolicy,
  StepStatus,
  CaseRecord,
} from "./types.js";

interface RunInput {
  templateRef: string;
  templateHash: string;
  schemaRef?: string | null;
  requester: string;
  executor?: string | null;
  goalText?: string | null;
  triggerRef?: string | null;
  triggerKey?: string | null;
  parentRunId?: string | null;
  branchId?: string;
  actsOn?: Array<{ targetClass: string; targetId: string }>;
}

interface StepInput {
  id: string;
  ordinal: number;
  stepRef: string;
  decider: Decider;
  status: StepStatus;
  capabilityRef?: string | null;
  capabilityHash?: string | null;
  executor?: string | null;
  assignee?: string | null;
  assignedTo?: string | null;
  actorPolicy?: StepActorPolicy;
  invocationMode?: InvocationMode;
  input?: Record<string, unknown>;
  inputBindings?: Record<string, string>;
  locked?: string[];
  caseScoped?: boolean;
  dependsOn?: string[];
}

/** What a decision must satisfy before it is recorded. Checked under the step's row lock. */
export interface DecisionSubject {
  stepRef: string;
  assignee: string | null;
  assignedTo: string | null;
  requester: string;
}

export interface DecisionCheck {
  ok: boolean;
  reason?: string;
  /** How the verdict was reached; recorded so a degraded allow is distinguishable from a real one. */
  mode?: string;
}

export type DecisionVerifier = (subject: DecisionSubject) => DecisionCheck;

/**
 * An identity that may not decide this step.
 *
 * Distinct from a plain error because the ledger records it: the caller gets a refusal, and the
 * run's event log gets a row saying who tried.
 */
export class DecisionRefused extends Error {
  constructor(
    readonly stepId: string,
    readonly runId: string,
    readonly decider: string,
    readonly reason: string,
    readonly mode?: string,
  ) {
    super(`Not eligible to decide: ${reason}`);
    this.name = "DecisionRefused";
  }
}

/** One step plus the run facts a caller needs to reason about it. */
export interface StepWithRun extends StepRecord {
  runRequester: string;
  runTemplateRef: string;
  runTemplateVersion: number | null;
}

const iso = (value: unknown): string | null =>
  value instanceof Date ? value.toISOString() : value == null ? null : String(value);

/**
 * The Run Ledger, one schema per Ontomato domain.
 *
 * Every query is schema-qualified: the schema is the isolation boundary, so a wrong id fails
 * instead of silently reading another domain's rows. Writes target the underscore-prefixed base
 * tables; the clean-named views exist only for Ontomato's ontology.
 */
export class Ledger {
  private readonly domains: DomainRegistry;

  constructor(private readonly db: Db) {
    this.domains = new DomainRegistry(db);
  }

  get registry(): DomainRegistry {
    return this.domains;
  }

  /** A base table in one domain's schema. Never interpolates an unvalidated name. */
  private t(schema: string, table: string): string {
    return `${quoteSchema(schema)}."${table}"`;
  }

  private async tx<T>(work: (client: import("pg").PoolClient) => Promise<T>): Promise<T> {
    const client = await this.db.connect();
    try {
      await client.query("BEGIN");
      const result = await work(client);
      await client.query("COMMIT");
      return result;
    } catch (error) {
      await client.query("ROLLBACK");
      throw error;
    } finally {
      client.release();
    }
  }

  private async appendEvent(
    client: import("pg").PoolClient,
    schema: string,
    runId: string,
    stepId: string | null,
    kind: string,
    payload: unknown,
  ): Promise<void> {
    // Serialise the per-run sequence without a table lock on every event.
    await client.query("SELECT pg_advisory_xact_lock(hashtext($1))", [runId]);
    await client.query(
      `INSERT INTO ${this.t(schema, "_run_event")} (run_id, step_id, seq, kind, payload)
       SELECT $1, $2, COALESCE(MAX(seq), 0) + 1, $3, $4::jsonb
         FROM ${this.t(schema, "_run_event")} WHERE run_id = $1`,
      [runId, stepId, kind, JSON.stringify(payload ?? {})],
    );
  }

  async createRun(domainId: string, input: RunInput, template: RunTemplate): Promise<string> {
    const schema = await this.domains.schemaForDomain(domainId);
    const runId = crypto.randomUUID();
    const steps: StepInput[] = template.steps.map((step, index) => ({
      id: crypto.randomUUID(),
      ordinal: step.ordinal ?? index + 1,
      stepRef: step.id,
      decider: step.decider,
      status: step.dependsOn.length === 0 ? "ready" : "blocked",
      capabilityRef: step.capability ?? (step.skill ? `skill:${step.skill}` : null),
      capabilityHash: null,
      executor: step.executor ?? null,
      assignee: step.assignee ?? null,
      assignedTo: step.assignedTo ?? null,
      actorPolicy: step.actorPolicy,
      invocationMode: step.invocationMode,
      input: step.input ?? {},
      inputBindings: step.inputBindings ?? {},
      locked: step.locked ?? [],
      caseScoped: step.caseScoped === true,
      dependsOn: step.dependsOn,
    }));

    const primary = input.actsOn?.[0];
    const extra = (input.actsOn ?? []).slice(1);

    await this.tx(async (client) => {
      await client.query(
        `INSERT INTO ${this.t(schema, "_workflow_run")}
           (id, template_ref, template_hash, schema_ref, status, requester, executor, goal_text,
            trigger_ref, trigger_key, parent_run_id, branch_id, acts_on_class, acts_on_id, acts_on_refs, template_version)
         VALUES ($1,$2,$3,$4,'pending',$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::jsonb,$15)`,
        [
          runId,
          input.templateRef,
          input.templateHash,
          input.schemaRef ?? null,
          input.requester,
          input.executor ?? null,
          input.goalText ?? null,
          input.triggerRef ?? null,
          input.triggerKey ?? null,
          input.parentRunId ?? null,
          input.branchId ?? "main",
          primary?.targetClass ?? null,
          primary?.targetId ?? null,
          JSON.stringify(extra.map((item) => ({ targetClass: item.targetClass, targetId: item.targetId }))),
          template.version ?? null,
        ],
      );

      const byRef = new Map(steps.map((step) => [step.stepRef, step]));
      for (const step of steps) {
        await client.query(
          `INSERT INTO ${this.t(schema, "_step_run")}
             (id, run_id, ordinal, step_ref, decider, status, capability_ref, capability_hash,
              executor, assignee, assigned_to, actor_policy, invocation_mode,
              input, input_bindings, locked, case_scoped)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$13,$14::jsonb,$15::jsonb,$16::jsonb,$17)`,
          [
            step.id,
            runId,
            step.ordinal,
            step.stepRef,
            step.decider,
            step.status,
            step.capabilityRef ?? null,
            step.capabilityHash ?? null,
            step.executor ?? null,
            step.assignee ?? null,
            step.assignedTo ?? null,
            JSON.stringify(step.actorPolicy ?? { mode: "none" }),
            step.invocationMode ?? "manual",
            JSON.stringify(step.input ?? {}),
            JSON.stringify(step.inputBindings ?? {}),
            JSON.stringify(step.locked ?? []),
            step.caseScoped === true,
          ],
        );
      }

      for (const step of steps) {
        for (const dep of step.dependsOn ?? []) {
          const target = byRef.get(dep);
          if (!target) throw new Error(`Unknown dependency ${dep} in template ${template.ref}`);
          await client.query(
            `INSERT INTO ${this.t(schema, "_step_depends_on")} (step_id, depends_on_step_id) VALUES ($1,$2)`,
            [step.id, target.id],
          );
        }
      }

      // The control plane answers "which schema owns this run/step" without scanning domains.
      await client.query(
        "INSERT INTO control.run_index (run_id, domain_id) VALUES ($1,$2)",
        [runId, domainId],
      );
      await client.query(
        `INSERT INTO control.step_index (step_id, run_id, domain_id)
         SELECT unnest($1::uuid[]), $2, $3`,
        [steps.map((step) => step.id), runId, domainId],
      );

      // A non-temporary workflow can still contain case-scoped steps. Those steps need the same
      // run-local carrier so Praxis can bind the concrete assignee and sign one-step execution.
      if (template.temporary || template.steps.some((step) => step.caseScoped === true)) {
        await client.query(
          `INSERT INTO ${this.t(schema, "_case")}
             (run_id, workflow_id, form_schema, payload, status, current_step, requester)
           VALUES ($1,$2,$3::jsonb,$4::jsonb,'open',$5,$6)`,
          [
            runId,
            template.ref,
            JSON.stringify(template.caseFormSchema ?? {}),
            JSON.stringify({}),
            steps[0]?.stepRef ?? null,
            input.requester,
          ],
        );
        await this.appendEvent(client, schema, runId, null, "case.created", {
          workflowId: template.ref,
        });
      }

      await this.appendEvent(client, schema, runId, null, "run.created", {
        templateRef: template.ref,
        templateHash: template.hash,
        requester: input.requester,
      });
    });

    return runId;
  }

  private mapCase(row: Record<string, any>): CaseRecord {
    return {
      id: row.run_id,
      runId: row.run_id,
      workflowId: row.workflow_id,
      formSchema: row.form_schema ?? {},
      payload: row.payload ?? {},
      status: row.status,
      currentStep: row.current_step ?? null,
      requester: row.requester,
      assignee: row.assignee ?? null,
      actsOnRefs: row.acts_on_refs ?? [],
      createdAt: iso(row.created_at)!,
      updatedAt: iso(row.updated_at)!,
    };
  }

  async getCase(runId: string): Promise<CaseRecord | null> {
    const schema = await this.domains.schemaForRun(runId);
    const result = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_case")} WHERE run_id = $1`,
      [runId],
    );
    if (result.rowCount === 0) return null;
    return this.mapCase(result.rows[0]);
  }

  /** Submit or fill the Case. The actor is resolved by the caller, never accepted from the body. */
  async writeCase(
    runId: string,
    actor: string,
    payload: Record<string, unknown>,
    mode: "submit" | "fill",
  ): Promise<CaseRecord> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const row = await client.query(
        `SELECT * FROM ${this.t(schema, "_case")} WHERE run_id = $1 FOR UPDATE`,
        [runId],
      );
      if (row.rowCount === 0) throw new Error("Case not found");
      const current = row.rows[0];
      if (current.status !== "open") throw new Error(`Case is ${current.status}, not open`);
      if (mode === "submit" && actor !== current.requester)
        throw new Error("Only the requester may submit this Case");
      if (mode === "fill" && actor !== current.requester && actor !== current.assignee)
        throw new Error("Only the requester or the current assignee may fill this Case");
      const merged = { ...(current.payload ?? {}), ...payload };
      validateCasePayload(current.form_schema, merged);
      await client.query(
        `UPDATE ${this.t(schema, "_case")}
            SET payload = $2::jsonb, updated_at = now()
          WHERE run_id = $1`,
        [runId, JSON.stringify(merged)],
      );
      await this.appendEvent(
        client,
        schema,
        runId,
        null,
        mode === "submit" ? "case.submitted" : "case.filled",
        { actor, payload },
      );
      return this.mapCase({ ...current, payload: merged });
    });
  }

  async closeCase(runId: string, actor: string): Promise<CaseRecord> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const row = await client.query(
        `SELECT * FROM ${this.t(schema, "_case")} WHERE run_id = $1 FOR UPDATE`,
        [runId],
      );
      if (row.rowCount === 0) throw new Error("Case not found");
      const current = row.rows[0];
      if (current.status !== "open") throw new Error(`Case is ${current.status}, not open`);
      if (actor !== current.requester && actor !== current.assignee)
        throw new Error("Only the requester or the current assignee may close this Case");
      await client.query(
        `UPDATE ${this.t(schema, "_case")}
            SET status = 'closed', updated_at = now()
          WHERE run_id = $1`,
        [runId],
      );
      await this.appendEvent(client, schema, runId, null, "case.closed", { actor });
      return this.mapCase({ ...current, status: "closed" });
    });
  }

  /** Keep the Case's current step and concrete assignee in step with the ledger. */
  async updateCaseStep(runId: string, stepRef: string | null, assignee: string | null): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_case")}
          SET current_step = COALESCE($2, current_step),
              assignee = $3,
              updated_at = now()
        WHERE run_id = $1 AND status = 'open'`,
      [runId, stepRef, assignee],
    );
  }

  async getRun(runId: string): Promise<RunRecord | null> {
    // Only an unknown run is "not found"; a database failure must surface, not look like a 404.
    let schema: string;
    try {
      schema = await this.domains.schemaForRun(runId);
    } catch (error) {
      if (error instanceof Error && error.message.startsWith("Run not found")) return null;
      throw error;
    }

    const run = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_workflow_run")} WHERE id = $1`,
      [runId],
    );
    if (run.rowCount === 0) return null;

    const steps = await this.db.query(
      `SELECT s.*, COALESCE(array_agg(d.depends_on_step_id::text)
                FILTER (WHERE d.depends_on_step_id IS NOT NULL), '{}') AS depends_on
         FROM ${this.t(schema, "_step_run")} s
         LEFT JOIN ${this.t(schema, "_step_depends_on")} d ON d.step_id = s.id
        WHERE s.run_id = $1
        GROUP BY s.id
        ORDER BY s.ordinal`,
      [runId],
    );

    const byId = new Map<string, string>();
    for (const row of steps.rows) byId.set(row.id, row.step_ref);

    const events = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_run_event")} WHERE run_id = $1 ORDER BY seq`,
      [runId],
    );
    const r = run.rows[0];
    const actsOn: Array<{ targetClass: string; targetId: string }> = [];
    if (r.acts_on_class && r.acts_on_id) {
      actsOn.push({ targetClass: r.acts_on_class, targetId: r.acts_on_id });
    }
    for (const item of (r.acts_on_refs ?? []) as Array<{ targetClass: string; targetId: string }>) {
      actsOn.push(item);
    }

    return {
      id: r.id,
      templateRef: r.template_ref,
      templateHash: r.template_hash,
      templateVersion: r.template_version,
      schemaRef: r.schema_ref,
      status: r.status,
      error: r.error ?? null,
      requester: r.requester,
      executor: r.executor,
      goalText: r.goal_text,
      triggerRef: r.trigger_ref,
      triggerKey: r.trigger_key,
      parentRunId: r.parent_run_id,
      branchId: r.branch_id,
      startedAt: iso(r.started_at),
      endedAt: iso(r.ended_at),
      createdAt: iso(r.created_at)!,
      updatedAt: iso(r.updated_at)!,
      actsOn,
      steps: steps.rows.map((row) => ({
        id: row.id,
        runId: row.run_id,
        ordinal: row.ordinal,
        stepRef: row.step_ref,
        decider: row.decider,
        status: row.status,
        capabilityRef: row.capability_ref,
        capabilityHash: row.capability_hash,
        executor: row.executor,
        assignee: row.assignee,
        assignedTo: row.assigned_to ?? null,
        actorPolicy: row.actor_policy ?? { mode: "none" },
        invocationMode: row.invocation_mode ?? "manual",
        input: row.input ?? {},
        inputBindings: row.input_bindings ?? {},
        locked: row.locked ?? [],
        caseScoped: row.case_scoped === true,
        inputHash: row.input_hash,
        decision: row.decision ?? null,
        output: row.output,
        attempt: row.attempt,
        error: row.error,
        startedAt: iso(row.started_at),
        endedAt: iso(row.ended_at),
        dependsOn: (row.depends_on ?? []).map((id: string) => byId.get(id) ?? id),
      })) satisfies StepRecord[],
      events: events.rows.map((row) => ({
        id: Number(row.id),
        runId: row.run_id,
        stepId: row.step_id,
        seq: Number(row.seq),
        kind: row.kind,
        payload: row.payload,
        at: iso(row.at)!,
      })) satisfies RunEventRecord[],
    };
  }

  async scheduleBackground(runId: string, credential: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.db.query(`UPDATE ${this.t(schema, "_workflow_run")}
      SET background_state='queued', background_credential=$2
      WHERE id=$1 AND background_state IS NULL AND status='pending'`, [runId, credential]);
  }

  async claimBackground(domainId: string, lease: string): Promise<{ id: string; credential: string } | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async client => {
      const rows = await client.query(`SELECT id, background_credential FROM ${this.t(schema, "_workflow_run")}
        WHERE background_state='queued' OR (background_state='running' AND background_lease_until < now())
        ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1`);
      const row = rows.rows[0];
      if (!row) return null;
      await client.query(`UPDATE ${this.t(schema, "_workflow_run")} SET background_state='running',
        background_lease=$2, background_lease_until=now()+interval '90 seconds' WHERE id=$1`, [row.id, lease]);
      // Only an expired run lease reaches this reset; Action idempotency protects an interrupted retry.
      await client.query(`UPDATE ${this.t(schema, "_step_run")} SET status='ready'
        WHERE run_id=$1 AND status='running'`, [row.id]);
      return { id: String(row.id), credential: String(row.background_credential) };
    });
  }

  async renewBackground(runId: string, lease: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.db.query(`UPDATE ${this.t(schema, "_workflow_run")} SET background_lease_until=now()+interval '90 seconds'
      WHERE id=$1 AND background_lease=$2 AND background_state='running'`, [runId, lease]);
  }

  async finishBackground(runId: string, lease: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.db.query(`UPDATE ${this.t(schema, "_workflow_run")} SET background_state='finished',
      background_credential=NULL, background_lease=NULL, background_lease_until=NULL
      WHERE id=$1 AND background_lease=$2`, [runId, lease]);
  }

  async listRuns(
    domainId: string,
    filter: { status?: string; targetClass?: string; targetId?: string; limit?: number },
  ): Promise<Array<Pick<RunRecord, "id" | "templateRef" | "status" | "requester" | "createdAt" | "updatedAt">>> {
    const schema = await this.domains.schemaForDomain(domainId);
    const where: string[] = [];
    const params: unknown[] = [];
    if (filter.status) {
      params.push(filter.status);
      where.push(`r.status = $${params.length}`);
    }
    if (filter.targetClass && filter.targetId) {
      params.push(filter.targetClass, filter.targetId);
      where.push(
        `(r.acts_on_class = $${params.length - 1} AND r.acts_on_id = $${params.length})`,
      );
    }
    params.push(Math.min(Number(filter.limit ?? 50), 200));
    const sql = `SELECT r.id, r.template_ref, r.status, r.requester, r.created_at, r.updated_at
                   FROM ${this.t(schema, "_workflow_run")} r
                  ${where.length ? `WHERE ${where.join(" AND ")}` : ""}
                  ORDER BY r.created_at DESC
                  LIMIT $${params.length}`;
    const result = await this.db.query(sql, params);
    return result.rows.map((row) => ({
      id: row.id,
      templateRef: row.template_ref,
      status: row.status,
      requester: row.requester,
      createdAt: iso(row.created_at)!,
      updatedAt: iso(row.updated_at)!,
    }));
  }

  async claimStep(stepId: string): Promise<boolean> {
    const schema = await this.domains.schemaForStep(stepId);
    const result = await this.db.query(
      `UPDATE ${this.t(schema, "_step_run")}
          SET status = 'running', started_at = now(), attempt = attempt + 1
        WHERE id = $1 AND (status = 'ready' OR (decider = 'fixed' AND status = 'waiting'))`,
      [stepId],
    );
    return (result.rowCount ?? 0) === 1;
  }

  async finishStep(stepId: string, output: unknown): Promise<void> {
    const schema = await this.domains.schemaForStep(stepId);
    await this.tx(async (client) => {
      const row = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'done', output = $2::jsonb, ended_at = now()
          WHERE id = $1 RETURNING run_id`,
        [stepId, JSON.stringify(output ?? null)],
      );
      const runId = row.rows[0]?.run_id;
      if (runId) await this.appendEvent(client, schema, runId, stepId, "step.done", { output });
    });
  }

  /** A rejected decision ran its action; the step is still rejected, not done. */
  async rejectStep(stepId: string, output: unknown, error: string): Promise<void> {
    const schema = await this.domains.schemaForStep(stepId);
    await this.tx(async (client) => {
      const row = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'failed', output = $2::jsonb, error = $3, ended_at = now()
          WHERE id = $1 RETURNING run_id`,
        [stepId, JSON.stringify(output ?? null), error],
      );
      const runId = row.rows[0]?.run_id;
      if (runId) await this.appendEvent(client, schema, runId, stepId, "step.rejected", { error });
    });
  }

  async failStep(stepId: string, error: string): Promise<void> {
    const schema = await this.domains.schemaForStep(stepId);
    await this.tx(async (client) => {
      const row = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'failed', error = $2, ended_at = now()
          WHERE id = $1 RETURNING run_id`,
        [stepId, error],
      );
      const runId = row.rows[0]?.run_id;
      if (runId) await this.appendEvent(client, schema, runId, stepId, "step.failed", { error });
    });
  }

  async queueAgentAssignment(
    runId: string,
    stepId: string,
    policy: StepActorPolicy,
  ): Promise<string | null> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const inserted = await client.query(
        `INSERT INTO ${this.t(schema, "_assignment_request")}
           (id, run_id, step_id, policy)
         VALUES ($1,$2,$3,$4::jsonb)
         ON CONFLICT (step_id) DO NOTHING
         RETURNING id`,
        [crypto.randomUUID(), runId, stepId, JSON.stringify(policy)],
      );
      if (inserted.rowCount === 0) return null;
      const routed = await client.query(
        `UPDATE ${this.t(schema, "_step_run")} SET status = 'routing'
          WHERE id = $1 AND run_id = $2 AND status = 'ready'
          RETURNING id`,
        [stepId, runId],
      );
      if (routed.rowCount === 0) {
        throw new Error("Step is no longer ready for actor routing");
      }
      await this.appendEvent(client, schema, runId, stepId, "step.routing", {
        actorPolicy: policy,
      });
      return String(inserted.rows[0].id);
    });
  }

  async claimAgentAssignment(domainId: string): Promise<AssignmentRequest | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const selected = await client.query(
        `SELECT * FROM ${this.t(schema, "_assignment_request")}
          WHERE status = 'pending' OR (status = 'running' AND lease_until < now())
          ORDER BY created_at
          FOR UPDATE SKIP LOCKED
          LIMIT 1`,
      );
      if (selected.rowCount === 0) return null;
      const row = selected.rows[0];
      await client.query(
        `UPDATE ${this.t(schema, "_assignment_request")}
            SET status = 'running', attempt = attempt + 1,
                lease_until = now() + interval '3 minutes', updated_at = now()
          WHERE id = $1`,
        [row.id],
      );
      return {
        id: String(row.id),
        runId: String(row.run_id),
        stepId: String(row.step_id),
        policy: row.policy,
        status: "running",
        attempt: Number(row.attempt) + 1,
        proposal: row.proposal ?? null,
        error: row.error ?? null,
      };
    });
  }

  async completeAgentAssignment(
    domainId: string,
    requestId: string,
    principal: string,
    proposal: Record<string, unknown>,
    assignedBy: string,
  ): Promise<string> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const request = await client.query(
        `SELECT run_id, step_id FROM ${this.t(schema, "_assignment_request")}
          WHERE id = $1 AND status = 'running'
          FOR UPDATE`,
        [requestId],
      );
      if (request.rowCount === 0) throw new Error("Assignment request is no longer running");
      const runId = String(request.rows[0].run_id);
      const stepId = String(request.rows[0].step_id);
      const step = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET assigned_to = $2, status = 'waiting'
          WHERE id = $1 AND status = 'routing'
          RETURNING assignee`,
        [stepId, principal],
      );
      if (step.rowCount === 0) throw new Error("Step is no longer routing");
      await client.query(
        `UPDATE ${this.t(schema, "_assignment_request")}
            SET status = 'completed', proposal = $2::jsonb, error = NULL,
                lease_until = NULL, updated_at = now()
          WHERE id = $1`,
        [requestId, JSON.stringify(proposal)],
      );
      await this.appendEvent(client, schema, runId, stepId, "step.assigned", {
        principal,
        assignedBy,
        proposal,
      });
      await this.appendEvent(client, schema, runId, stepId, "step.waiting", {
        assignee: step.rows[0].assignee,
      });
      return runId;
    });
  }

  async failAgentAssignment(domainId: string, requestId: string, error: string): Promise<string> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const request = await client.query(
        `SELECT run_id, step_id FROM ${this.t(schema, "_assignment_request")}
          WHERE id = $1 AND status IN ('pending','running')
          FOR UPDATE`,
        [requestId],
      );
      if (request.rowCount === 0) throw new Error("Assignment request is no longer active");
      const runId = String(request.rows[0].run_id);
      const stepId = String(request.rows[0].step_id);
      const step = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'waiting', assigned_to = NULL
          WHERE id = $1 AND status = 'routing'
          RETURNING assignee`,
        [stepId],
      );
      if (step.rowCount === 0) throw new Error("Step is no longer routing");
      await client.query(
        `UPDATE ${this.t(schema, "_assignment_request")}
            SET status = 'failed', error = $2, lease_until = NULL, updated_at = now()
          WHERE id = $1`,
        [requestId, error],
      );
      await this.appendEvent(client, schema, runId, stepId, "assignment.failed", { error });
      await this.appendEvent(client, schema, runId, stepId, "step.waiting", {
        assignee: step.rows[0].assignee,
        fallback: "role-pool",
      });
      return runId;
    });
  }

  async waitStep(stepId: string, assignee: string | null): Promise<void> {
    const schema = await this.domains.schemaForStep(stepId);
    await this.tx(async (client) => {
      const row = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'waiting', assignee = COALESCE(assignee, $2)
          WHERE id = $1 AND status = 'ready' AND decision IS NULL
          RETURNING run_id`,
        [stepId, assignee],
      );
      const runId = row.rows[0]?.run_id;
      if (runId) await this.appendEvent(client, schema, runId, stepId, "step.waiting", { assignee });
    });
  }

  /**
   * Pause a fixed step whose executor is not currently present.
   *
   * Recording `status = 'waiting'` and `assigned_to = actor` lets both `GET /runs/:id` and the
   * waiting actor's `GET /inbox` show exactly whom the run is waiting for until they resume it
   * via `POST /runs/:id/tick`.
   */
  async waitFixedStep(stepId: string, actor: string): Promise<void> {
    const schema = await this.domains.schemaForStep(stepId);
    await this.tx(async (client) => {
      const row = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'waiting', assigned_to = $2
          WHERE id = $1 AND decider = 'fixed' AND status = 'ready'
          RETURNING run_id`,
        [stepId, actor],
      );
      const runId = row.rows[0]?.run_id;
      if (runId) {
        await this.appendEvent(client, schema, runId, stepId, "step.waiting", {
          actor,
          reason: "awaiting_actor_credential",
        });
      }
    });
  }

  /** Unblock steps whose dependencies are all done. Returns how many became ready. */
  async refreshReadiness(runId: string): Promise<number> {
    const schema = await this.domains.schemaForRun(runId);
    const result = await this.db.query(
      `UPDATE ${this.t(schema, "_step_run")} s SET status = 'ready'
        WHERE s.run_id = $1 AND s.status = 'blocked'
          AND NOT EXISTS (
            SELECT 1 FROM ${this.t(schema, "_step_depends_on")} d
              JOIN ${this.t(schema, "_step_run")} p ON p.id = d.depends_on_step_id
             WHERE d.step_id = s.id AND p.status <> 'done'
          )`,
      [runId],
    );
    return result.rowCount ?? 0;
  }

  async setRunStatus(runId: string, status: RunStatus): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      await client.query(
        `UPDATE ${this.t(schema, "_workflow_run")}
            SET status = $2,
                started_at = CASE WHEN $2 = 'running' THEN COALESCE(started_at, now()) ELSE started_at END,
                ended_at = CASE WHEN $2 IN ('completed','failed','cancelled') THEN now() ELSE ended_at END,
                updated_at = now()
          WHERE id = $1`,
        [runId, status],
      );
      await this.appendEvent(client, schema, runId, null, "run.status", { status });
    });
  }

  /** Mark a run failed for a reason that outlives its steps (for example a rejected decision). */
  async failRun(runId: string, error: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      await client.query(
        `UPDATE ${this.t(schema, "_workflow_run")}
            SET status = 'failed', error = $2, ended_at = now(), updated_at = now()
          WHERE id = $1`,
        [runId, error],
      );
      await this.appendEvent(client, schema, runId, null, "run.failed", { error });
    });
  }

  /** Bind the reference property once the creating step has produced the business object. */
  async bindActsOn(runId: string, target: { targetClass: string; targetId: string }): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      const updated = await client.query(
        `UPDATE ${this.t(schema, "_workflow_run")}
            SET acts_on_class = $2, acts_on_id = $3, updated_at = now()
          WHERE id = $1 AND acts_on_id IS NULL`,
        [runId, target.targetClass, target.targetId],
      );
      if (updated.rowCount !== 1) throw new Error("The workflow instance already has a target");
      await this.appendEvent(client, schema, runId, null, "run.acts_on", target);
    });
  }

  /**
   * Record a decision on a human step.
   *
   * The eligibility check runs inside the same transaction that takes the step's row lock, so the
   * identity that is checked is the identity that is recorded: verifying it beforehand would leave
   * a window in which the step could be reassigned or decided by someone else.
   */
  async decide(
    stepId: string,
    decider: string,
    verdict: "approve" | "reject",
    comment: string | null,
    verify?: DecisionVerifier,
  ): Promise<{ runId: string }> {
    const schema = await this.domains.schemaForStep(stepId);
    try {
      return await this.decideInSchema(schema, stepId, decider, verdict, comment, verify);
    } catch (error) {
      if (error instanceof DecisionRefused) {
        // The decision itself is rolled back; the attempt is not. Written from a fresh
        // transaction because the one that saw it is already gone.
        await this.recordRefusal(schema, error);
      }
      throw error;
    }
  }

  private async recordRefusal(schema: string, refusal: DecisionRefused): Promise<void> {
    await this.tx(async (client) => {
      await this.appendEvent(client, schema, refusal.runId, refusal.stepId, "step.refused", {
        decider: refusal.decider,
        reason: refusal.reason,
        mode: refusal.mode ?? null,
      });
    });
  }

  private async decideInSchema(
    schema: string,
    stepId: string,
    decider: string,
    verdict: "approve" | "reject",
    comment: string | null,
    verify?: DecisionVerifier,
  ): Promise<{ runId: string }> {
    return this.tx(async (client) => {
      const step = await client.query(
        `SELECT s.run_id, s.decider, s.status, s.step_ref, s.assignee, s.assigned_to,
                r.requester
           FROM ${this.t(schema, "_step_run")} s
           JOIN ${this.t(schema, "_workflow_run")} r ON r.id = s.run_id
          WHERE s.id = $1
            FOR UPDATE OF s`,
        [stepId],
      );
      if (step.rowCount === 0) throw new Error("Step not found");
      const row = step.rows[0];
      if (row.decider !== "human") throw new Error("Only a human step accepts a decision");
      if (row.status !== "waiting") throw new Error(`Step is ${row.status}, not waiting`);

      if (verify) {
        const check = verify({
          stepRef: row.step_ref,
          assignee: row.assignee ?? null,
          assignedTo: row.assigned_to ?? null,
          requester: row.requester,
        });
        if (!check.ok) {
          const reason = check.reason ?? "unknown reason";
          // Throwing rolls this transaction back, which is what must happen to the decision —
          // but an attempt by the wrong person is exactly what an auditor later asks about, so
          // it is written from a separate transaction after the rollback.
          throw new DecisionRefused(stepId, row.run_id, decider, reason, check.mode);
        }
      }

      await client.query(
        `INSERT INTO ${this.t(schema, "_approval_decision")}
           (id, run_id, step_id, decider, verdict, comment)
         VALUES ($1,$2,$3,$4,$5,$6)`,
        [crypto.randomUUID(), row.run_id, stepId, decider, verdict, comment],
      );

      // Both verdicts hand the decision back to the engine: it executes the action, which also
      // records a rejection on the business object, and only then closes the step.
      await client.query(
        `UPDATE ${this.t(schema, "_step_run")} SET status = 'ready', decision = $2::jsonb WHERE id = $1`,
        [stepId, JSON.stringify({ verdict, decider, comment })],
      );
      await this.appendEvent(
        client,
        schema,
        row.run_id,
        stepId,
        verdict === "approve" ? "step.approved" : "step.rejected",
        { decider, comment },
      );
      return { runId: row.run_id };
    });
  }

  /** One step, with the requester of its run: what an assignment or eligibility check needs. */
  async getStep(stepId: string): Promise<StepWithRun | null> {
    let schema: string;
    try {
      schema = await this.domains.schemaForStep(stepId);
    } catch (error) {
      if (error instanceof Error && error.message.startsWith("Step not found")) return null;
      throw error;
    }
    const result = await this.db.query(
      `SELECT s.*, r.requester, r.template_ref, r.template_version
         FROM ${this.t(schema, "_step_run")} s
         JOIN ${this.t(schema, "_workflow_run")} r ON r.id = s.run_id
        WHERE s.id = $1`,
      [stepId],
    );
    if (result.rowCount === 0) return null;
    const row = result.rows[0];
    return {
      id: row.id,
      runId: row.run_id,
      ordinal: row.ordinal,
      stepRef: row.step_ref,
      decider: row.decider,
      status: row.status,
      capabilityRef: row.capability_ref,
      capabilityHash: row.capability_hash,
      executor: row.executor,
      assignee: row.assignee,
      assignedTo: row.assigned_to ?? null,
      actorPolicy: row.actor_policy ?? { mode: "none" },
      invocationMode: row.invocation_mode ?? "manual",
      input: row.input ?? {},
      inputBindings: row.input_bindings ?? {},
      locked: row.locked ?? [],
      caseScoped: row.case_scoped === true,
      inputHash: row.input_hash,
      decision: row.decision ?? null,
      output: row.output,
      attempt: row.attempt,
      error: row.error,
      startedAt: iso(row.started_at),
      endedAt: iso(row.ended_at),
      dependsOn: [],
      runRequester: row.requester,
      runTemplateRef: row.template_ref,
      runTemplateVersion: row.template_version == null ? null : Number(row.template_version),
    };
  }

  /**
   * Pin a step to a principal, or clear the pin.
   *
   * Only a waiting step is reassignable: moving a step that is already executing would change who
   * is answerable for an action already taken. Clearing restores the declared pool, which is a
   * real state and not the absence of one.
   */
  async assignStep(
    stepId: string,
    principal: string | null,
    assignedBy: string | null,
  ): Promise<void> {
    const schema = await this.domains.schemaForStep(stepId);
    await this.tx(async (client) => {
      const result = await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET assigned_to = $2
          WHERE id = $1 AND status IN ('blocked','ready','routing','waiting')
          RETURNING run_id, status`,
        [stepId, principal],
      );
      if (result.rowCount === 0) {
        throw new Error(`Step ${stepId} is no longer waiting, so it cannot be reassigned`);
      }
      const runId = result.rows[0].run_id as string;
      await this.appendEvent(client, schema, runId, stepId, "step.assigned", {
        principal,
        assignedBy,
      });
    });
  }
}

/**
 * The Case form schema is a deliberately small JSON-Schema subset. It exists to stop a step from
 * accepting a value the process cannot act on; it is not a general form engine.
 */
function validateCasePayload(schema: unknown, payload: Record<string, unknown>): void {
  if (!schema || typeof schema !== "object") return;
  const root = schema as Record<string, any>;
  const properties = (root.properties ?? {}) as Record<string, any>;
  for (const key of (root.required ?? []) as string[]) {
    if (payload[key] === undefined || payload[key] === null || payload[key] === "") {
      throw new Error(`Case payload is missing required field: ${key}`);
    }
  }
  for (const [key, value] of Object.entries(payload)) {
    const definition = properties[key];
    if (definition) validateCaseValue(key, value, definition);
  }
}

function validateCaseValue(key: string, value: unknown, definition: Record<string, any>): void {
  if (value === undefined || value === null) return;
  if (Array.isArray(definition.enum) && !definition.enum.includes(value)) {
    throw new Error(`Case payload field ${key} must be one of: ${definition.enum.join(", ")}`);
  }
  if (definition.const !== undefined && value !== definition.const) {
    throw new Error(`Case payload field ${key} must be ${JSON.stringify(definition.const)}`);
  }
  switch (definition.type) {
    case "string":
      if (typeof value !== "string") throw new Error(`Case payload field ${key} must be a string`);
      if (typeof definition.minLength === "number" && value.length < definition.minLength)
        throw new Error(`Case payload field ${key} is shorter than ${definition.minLength}`);
      if (typeof definition.maxLength === "number" && value.length > definition.maxLength)
        throw new Error(`Case payload field ${key} is longer than ${definition.maxLength}`);
      break;
    case "integer":
      if (typeof value !== "number" || !Number.isInteger(value))
        throw new Error(`Case payload field ${key} must be an integer`);
      break;
    case "number":
      if (typeof value !== "number" || Number.isNaN(value))
        throw new Error(`Case payload field ${key} must be a number`);
      break;
    case "boolean":
      if (typeof value !== "boolean") throw new Error(`Case payload field ${key} must be a boolean`);
      break;
    case "array":
      if (!Array.isArray(value)) throw new Error(`Case payload field ${key} must be an array`);
      break;
    case "object":
      if (typeof value !== "object" || Array.isArray(value))
        throw new Error(`Case payload field ${key} must be an object`);
      break;
  }
  if (typeof value === "number") {
    if (typeof definition.minimum === "number" && value < definition.minimum)
      throw new Error(`Case payload field ${key} is below ${definition.minimum}`);
    if (typeof definition.maximum === "number" && value > definition.maximum)
      throw new Error(`Case payload field ${key} is above ${definition.maximum}`);
  }
}
