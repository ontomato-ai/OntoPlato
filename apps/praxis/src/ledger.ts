import crypto from "node:crypto";
import { samePrincipal } from "./assignment.js";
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
  NodeInstanceRecord,
  NodeStatus,
  NodeTransitionRecord,
  WorkItemRecord,
  WorkItemStatus,
  AgentExecutionRequest,
  AgentMailboxItem,
  AgentQuestionInteraction,
} from "./types.js";
import type { WorkflowModel, TaskNode } from "./workflow-model.js";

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
  runtimeInputs?: Record<string, unknown>;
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

export interface WorkItemDecisionSubject {
  workItemId: string;
  workKey: string;
  nodeId: string;
  actor: string | null;
  requester: string;
}

export type WorkItemDecisionVerifier = (subject: WorkItemDecisionSubject) => DecisionCheck;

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

  private async withAdvisoryLock<T>(key: string, work: () => Promise<T>): Promise<T> {
    const client = await this.db.connect();
    try {
      await client.query("SELECT pg_advisory_lock(hashtextextended($1,2))", [key]);
      try {
        return await work();
      } finally {
        await client.query("SELECT pg_advisory_unlock(hashtextextended($1,2))", [key]);
      }
    } finally {
      client.release();
    }
  }

  async withRunLock<T>(runId: string, work: () => Promise<T>): Promise<T> {
    return this.withAdvisoryLock(runId, work);
  }

  /**
   * Serialise ordinary Run admission for one workflow target across Praxis instances.
   *
   * A request ID lets one business target have many independent starts. Callers without
   * a request ID retain the existing target-based retry coordinate.
   */
  async withRunStartLock<T>(
    domainId: string,
    workflowId: string,
    target: { targetClass: string; targetId: string; requestId?: string },
    work: () => Promise<T>,
  ): Promise<T> {
    const key = JSON.stringify([
      "run-start",
      domainId,
      workflowId,
      target.targetClass,
      target.targetId,
      ...(target.requestId ? [target.requestId] : []),
    ]);
    return this.withAdvisoryLock(key, work);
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

  private async insertNodeInstance(
    client: import("pg").PoolClient,
    schema: string,
    runId: string,
    node: TaskNode,
    round: number,
    status: NodeStatus,
    input: Record<string, unknown>,
  ): Promise<string> {
    const id = crypto.randomUUID();
    await client.query(
      `INSERT INTO ${this.t(schema, "_node_instance")}
         (id, run_id, node_id, round, status, capability_ref, performer,
          completion_policy, join_policy, input, started_at)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8::jsonb,$9,$10::jsonb,
               CASE WHEN $5 = 'ready' THEN now() ELSE NULL END)`,
      [
        id,
        runId,
        node.id,
        round,
        status,
        node.capability,
        node.performer,
        JSON.stringify(node.completionPolicy),
        node.joinPolicy ?? (node.actor?.expansion.kind === "actors" ? "all" : "all"),
        JSON.stringify(input),
      ],
    );
    await this.appendEvent(client, schema, runId, id, "node.created", {
      nodeId: node.id,
      round,
      status,
    });
    return id;
  }

  async createRun(
    domainId: string,
    input: RunInput,
    template: RunTemplate,
    runId: string = crypto.randomUUID(),
  ): Promise<string> {
    const schema = await this.domains.schemaForDomain(domainId);
    const model = template.model ?? null;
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
            trigger_ref, trigger_key, parent_run_id, branch_id, acts_on_class, acts_on_id, acts_on_refs,
            template_version, model, runtime_inputs)
         VALUES ($1,$2,$3,$4,'pending',$5,$6,$7,$8,$9,$10,$11,$12,$13,$14::jsonb,$15,$16::jsonb,$17::jsonb)`,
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
          model ? JSON.stringify(model) : null,
          JSON.stringify(input.runtimeInputs ?? {}),
        ],
      );

      const byRef = new Map(steps.map((step) => [step.stepRef, step]));
      if (!model) {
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
      }

      // The control plane answers "which schema owns this run/step" without scanning domains.
      await client.query(
        "INSERT INTO control.run_index (run_id, domain_id) VALUES ($1,$2)",
        [runId, domainId],
      );
      if (steps.length > 0) {
        await client.query(
          `INSERT INTO control.step_index (step_id, run_id, domain_id)
           SELECT unnest($1::uuid[]), $2, $3`,
          [steps.map((step) => step.id), runId, domainId],
        );
      }

      let currentStep: string | null = steps[0]?.stepRef ?? null;
      if (model) {
        const start = model.nodes.find((node) => node.id === model.startNode);
        if (!start) throw new Error(`Workflow ${model.ref} has no start node`);
        currentStep = start.id;
        await this.insertNodeInstance(client, schema, runId, start, 1, "ready", {});
      }

      // A non-temporary workflow can still contain case-scoped steps. Those steps need the same
      // run-local carrier so Praxis can bind the concrete assignee and sign one-step execution.
      const caseScoped =
        template.temporary ||
        template.steps.some((step) => step.caseScoped === true) ||
        model?.nodes.some((node) => node.caseScoped === true) === true;
      if (caseScoped) {
        await client.query(
          `INSERT INTO ${this.t(schema, "_case")}
             (run_id, workflow_id, form_schema, payload, status, current_step, requester)
           VALUES ($1,$2,$3::jsonb,$4::jsonb,'open',$5,$6)`,
          [
            runId,
            template.ref,
            JSON.stringify(template.caseFormSchema ?? {}),
            JSON.stringify({}),
            currentStep,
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

  async getRun(runId: string, domainId?: string): Promise<RunRecord | null> {
    // Only an unknown run is "not found"; a database failure must surface, not look like a 404.
    let schema: string;
    try {
      schema = domainId === undefined
        ? await this.domains.schemaForRun(runId)
        : await this.domains.schemaForDomain(domainId);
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
    const nodes = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_node_instance")}
        WHERE run_id = $1
        ORDER BY created_at, node_id, round`,
      [runId],
    );
    const workItems = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_work_item")}
        WHERE run_id = $1
        ORDER BY created_at, work_key`,
      [runId],
    );
    const agentInteractions = await this.db.query(
      `SELECT work_item_id, session_id, agent_run_id, question
         FROM ${this.t(schema, "_agent_execution_request")}
        WHERE run_id = $1 AND status = 'waiting_input'`,
      [runId],
    );
    const interactionByWorkItem = new Map<string, AgentQuestionInteraction>();
    for (const row of agentInteractions.rows) {
      interactionByWorkItem.set(
        String(row.work_item_id),
        agentQuestionInteraction(row.question, row.session_id, row.agent_run_id),
      );
    }
    const transitions = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_node_transition")}
        WHERE run_id = $1
        ORDER BY created_at`,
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
      model: (r.model ?? null) as WorkflowModel | null,
      runtimeInputs: r.runtime_inputs ?? {},
      nodes: nodes.rows.map((row) => ({
        id: row.id,
        runId: row.run_id,
        nodeId: row.node_id,
        round: Number(row.round),
        status: row.status,
        capabilityRef: row.capability_ref,
        performer: row.performer,
        completionPolicy: row.completion_policy,
        joinPolicy: row.join_policy,
        input: row.input ?? {},
        output: row.output,
        outcome: row.outcome ?? null,
        error: row.error ?? null,
        startedAt: iso(row.started_at),
        endedAt: iso(row.ended_at),
      })) satisfies NodeInstanceRecord[],
      workItems: workItems.rows.map((row) => ({
        id: row.id,
        runId: row.run_id,
        nodeInstanceId: row.node_instance_id,
        nodeId: row.node_id,
        key: row.work_key,
        status: row.status,
        performer: row.performer,
        actor: row.actor ?? null,
        itemKey: row.item_key ?? null,
        outcomeKey: row.outcome_key ?? null,
        input: row.input ?? {},
        decision: row.decision ?? null,
        output: row.output,
        error: row.error ?? null,
        interaction: interactionByWorkItem.get(String(row.id)) ?? null,
        attempt: Number(row.attempt),
        expiresAt: iso(row.expires_at),
        createdAt: iso(row.created_at)!,
        updatedAt: iso(row.updated_at)!,
        completedAt: iso(row.completed_at),
      })) satisfies WorkItemRecord[],
      transitions: transitions.rows.map((row) => ({
        id: row.id,
        runId: row.run_id,
        fromInstanceId: row.from_instance_id,
        fromNodeId: row.from_node_id,
        toNodeId: row.to_node_id,
        outcome: row.outcome,
        status: row.status,
        createdAt: iso(row.created_at)!,
      })) satisfies NodeTransitionRecord[],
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
      SET background_state='queued', background_credential=$2,
          background_lease=NULL, background_lease_until=NULL
      WHERE id=$1 AND status NOT IN ('completed','failed','cancelled')`, [runId, credential]);
  }

  async claimBackground(domainId: string, lease: string): Promise<{ id: string; credential: string } | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async client => {
      const rows = await client.query(`SELECT id, background_credential FROM ${this.t(schema, "_workflow_run")}
        WHERE status NOT IN ('completed','failed','cancelled')
          AND (background_state='queued' OR (background_state='running' AND background_lease_until < now()))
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
    filter: {
      status?: string;
      workflowId?: string;
      requester?: string;
      targetClass?: string;
      targetId?: string;
      requestId?: string;
      limit?: number;
    },
  ): Promise<
    Array<
      Pick<
        RunRecord,
        | "id"
        | "templateRef"
        | "templateVersion"
        | "status"
        | "requester"
        | "error"
        | "endedAt"
        | "createdAt"
        | "updatedAt"
      >
    >
  > {
    const schema = await this.domains.schemaForDomain(domainId);
    const where: string[] = [];
    const params: unknown[] = [];
    if (filter.status) {
      params.push(filter.status);
      where.push(`r.status = $${params.length}`);
    }
    if (filter.workflowId) {
      params.push(`workflow:${filter.workflowId}`);
      where.push(`r.template_ref = $${params.length}`);
    }
    if (filter.requester) {
      params.push(filter.requester.trim().toLowerCase());
      where.push(`LOWER(TRIM(r.requester)) = $${params.length}`);
    }
    if (filter.targetClass && filter.targetId) {
      params.push(filter.targetClass, filter.targetId);
      where.push(
        `(r.acts_on_class = $${params.length - 1} AND r.acts_on_id = $${params.length})`,
      );
    }
    if (filter.requestId) {
      params.push(filter.requestId);
      // Use only inputs frozen at start. A legacy Case payload may have been edited after start.
      where.push(`r.trigger_ref IS NULL AND r.trigger_key IS NULL AND
        COALESCE(r.runtime_inputs->>'startRequestId',
                 r.runtime_inputs->'nodeInputs'->(r.model->>'startNode')->>'request_id')
          = $${params.length}`);
    }
    params.push(Math.min(Number(filter.limit ?? 50), 200));
    const sql = `SELECT r.id, r.template_ref, r.template_version, r.status, r.requester,
                        r.error, r.ended_at, r.created_at, r.updated_at
                   FROM ${this.t(schema, "_workflow_run")} r
                  ${where.length ? `WHERE ${where.join(" AND ")}` : ""}
                  ORDER BY r.created_at DESC
                  LIMIT $${params.length}`;
    const result = await this.db.query(sql, params);
    return result.rows.map((row) => ({
      id: row.id,
      templateRef: row.template_ref,
      templateVersion: row.template_version ?? null,
      status: row.status,
      requester: row.requester,
      error: row.error ?? null,
      endedAt: iso(row.ended_at),
      createdAt: iso(row.created_at)!,
      updatedAt: iso(row.updated_at)!,
    }));
  }

  async countActiveWorkflowRuns(domainId: string, workflowId: string): Promise<number> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `SELECT COUNT(*)::int AS count
         FROM ${this.t(schema, "_workflow_run")}
        WHERE template_ref = $1
          AND status NOT IN ('completed','failed','cancelled')`,
      [`workflow:${workflowId}`],
    );
    return Number(result.rows[0]?.count ?? 0);
  }

  async listActiveWorkflowRunIds(
    domainId: string,
    workflowId: string,
    options: { supersededByVersion?: number } = {},
  ): Promise<string[]> {
    const schema = await this.domains.schemaForDomain(domainId);
    const params: unknown[] = [`workflow:${workflowId}`];
    let versionFilter = "";
    if (options.supersededByVersion !== undefined) {
      params.push(options.supersededByVersion);
      versionFilter = ` AND (template_version IS NULL OR template_version < $${params.length})`;
    }
    const result = await this.db.query(
      `SELECT id::text AS id
         FROM ${this.t(schema, "_workflow_run")}
        WHERE template_ref = $1
          AND status NOT IN ('completed','failed','cancelled')${versionFilter}
        ORDER BY created_at ASC`,
      params,
    );
    return result.rows.map((row) => String(row.id));
  }

  async getWorkItem(runId: string, workItemId: string): Promise<WorkItemRecord | null> {
    const run = await this.getRun(runId);
    return run?.workItems.find((item) => item.id === workItemId) ?? null;
  }

  async dueWaitRuns(
    domainId: string,
    now: Date,
    limit = 100,
  ): Promise<string[]> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `SELECT DISTINCT n.run_id::text AS run_id
         FROM ${this.t(schema, "_node_instance")} n
         JOIN ${this.t(schema, "_workflow_run")} r ON r.id = n.run_id
         LEFT JOIN ${this.t(schema, "_work_item")} w
           ON w.node_instance_id = n.id
          AND n.status IN ('running','waiting','routing')
          AND w.expires_at IS NOT NULL
          AND w.expires_at <= $1
          AND w.status IN ('available','assigned','ready')
        WHERE r.status NOT IN ('completed','failed','cancelled')
          AND (
            (
              n.status = 'waiting'
              AND n.input ? 'wakeAt'
              AND (n.input->>'wakeAt') ~ '^\\d{4}-\\d{2}-\\d{2}T'
              AND (n.input->>'wakeAt')::timestamptz <= $1
            )
            OR w.id IS NOT NULL
          )
        ORDER BY run_id
        LIMIT $2`,
      [now.toISOString(), Math.max(1, Math.min(limit, 500))],
    );
    return result.rows.map((row) => String(row.run_id));
  }

  /**
   * Enter a node, reusing its still-open activation. A completed node is entered
   * again in the next round, which is how rejected work is returned for rework.
   */
  async enterNode(
    runId: string,
    node: TaskNode,
    input: Record<string, unknown> = {},
    status: NodeStatus = "pending",
  ): Promise<string> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const open = await client.query(
        `SELECT id FROM ${this.t(schema, "_node_instance")}
          WHERE run_id = $1 AND node_id = $2
            AND status NOT IN ('completed','skipped','failed','cancelled')
          ORDER BY round DESC
          LIMIT 1
          FOR UPDATE`,
        [runId, node.id],
      );
      if (open.rowCount) return String(open.rows[0].id);
      const latest = await client.query(
        `SELECT COALESCE(MAX(round), 0) AS round
           FROM ${this.t(schema, "_node_instance")}
          WHERE run_id = $1 AND node_id = $2`,
        [runId, node.id],
      );
      return this.insertNodeInstance(
        client,
        schema,
        runId,
        node,
        Number(latest.rows[0]?.round ?? 0) + 1,
        status,
        input,
      );
    });
  }

  async setNodeStatus(
    runId: string,
    nodeInstanceId: string,
    status: NodeStatus,
    change: {
      input?: Record<string, unknown>;
      output?: unknown;
      outcome?: "approved" | "rejected" | "timed_out" | null;
      error?: string | null;
    } = {},
  ): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      await client.query(
        `UPDATE ${this.t(schema, "_node_instance")}
            SET status = $2,
                input = COALESCE($3::jsonb, input),
                output = CASE WHEN $4::boolean THEN $5::jsonb ELSE output END,
                outcome = COALESCE($6, outcome),
                error = $7,
                started_at = CASE WHEN $2 IN ('running','waiting','routing') THEN COALESCE(started_at, now()) ELSE started_at END,
                ended_at = CASE WHEN $2 IN ('completed','skipped','failed','cancelled') THEN now() ELSE ended_at END,
                updated_at = now()
          WHERE id = $1 AND run_id = $8`,
        [
          nodeInstanceId,
          status,
          change.input === undefined ? null : JSON.stringify(change.input),
          change.output !== undefined,
          JSON.stringify(change.output ?? null),
          change.outcome ?? null,
          change.error ?? null,
          runId,
        ],
      );
      await this.appendEvent(client, schema, runId, nodeInstanceId, `node.${status}`, {
        outcome: change.outcome ?? null,
        error: change.error ?? null,
      });
    });
  }

  async addWorkItems(
    runId: string,
    nodeInstanceId: string,
    items: Array<{
      key: string;
      nodeId: string;
      performer: "human" | "service" | "agent";
      actor: string | null;
      itemKey?: string;
      outcomeKey?: string;
      input?: Record<string, unknown>;
      status?: WorkItemStatus;
      expiresAt?: string | null;
    }>,
  ): Promise<void> {
    if (items.length === 0) return;
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      for (const item of items) {
        await client.query(
          `INSERT INTO ${this.t(schema, "_work_item")}
             (id, run_id, node_instance_id, work_key, node_id, status, performer,
              actor, item_key, outcome_key, input, expires_at)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb,$12)
           ON CONFLICT (node_instance_id, work_key) DO NOTHING`,
          [
            crypto.randomUUID(),
            runId,
            nodeInstanceId,
            item.key,
            item.nodeId,
            item.status ?? (item.actor ? "assigned" : "available"),
            item.performer,
            item.actor,
            item.itemKey ?? null,
            item.outcomeKey ?? null,
            JSON.stringify(item.input ?? {}),
            item.expiresAt ?? null,
          ],
        );
      }
      await this.appendEvent(client, schema, runId, nodeInstanceId, "work-items.materialized", {
        count: items.length,
      });
    });
  }

  async assignWorkItem(
    runId: string,
    workItemId: string,
    actor: string,
    assignedBy: string,
  ): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      const updated = await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET actor = $2, status = 'assigned', updated_at = now()
          WHERE id = $1 AND run_id = $3 AND status = 'available'
          RETURNING node_instance_id`,
        [workItemId, actor, runId],
      );
      if (updated.rowCount !== 1) throw new Error("Work item is no longer available");
      await this.appendEvent(client, schema, runId, updated.rows[0].node_instance_id, "work-item.assigned", {
        workItemId,
        actor,
        assignedBy,
      });
    });
  }

  async claimWorkItem(runId: string, workItemId: string, actor: string): Promise<boolean> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const updated = await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET actor = $2, status = 'assigned', updated_at = now()
          WHERE id = $1 AND run_id = $3 AND status = 'available'
          RETURNING node_instance_id`,
        [workItemId, actor, runId],
      );
      if (!updated.rowCount) return false;
      await this.appendEvent(client, schema, runId, updated.rows[0].node_instance_id, "work-item.claimed", {
        workItemId,
        actor,
      });
      return true;
    });
  }

  /** Interrupted retries must hold withRunLock through admission, after the previous tick exits. */
  async recordWorkItemDecision(
    runId: string,
    workItemId: string,
    decider: string,
    verdict: "approve" | "reject",
    comment: string | null,
    verify?: WorkItemDecisionVerifier,
    retryInterrupted = false,
  ): Promise<"submitted" | "unchanged"> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const selected = await client.query(
        `SELECT w.*, r.requester, r.status AS run_status, n.status AS node_status
           FROM ${this.t(schema, "_work_item")} w
           JOIN ${this.t(schema, "_workflow_run")} r ON r.id = w.run_id
           JOIN ${this.t(schema, "_node_instance")} n ON n.id = w.node_instance_id
          WHERE w.id = $1 AND w.run_id = $2
          FOR UPDATE OF w`,
        [workItemId, runId],
      );
      if (!selected.rowCount) throw new Error("Work item not found");
      const row = selected.rows[0];
      if (!retryInterrupted && !["available", "assigned", "ready"].includes(row.status)) {
        throw new Error(`Work item is ${row.status}, not open for decision`);
      }
      if (verify) {
        const check = verify({
          workItemId,
          workKey: row.work_key,
          nodeId: row.node_id,
          actor: row.actor ?? null,
          requester: row.requester,
        });
        if (!check.ok) throw new Error(`Not eligible to decide: ${check.reason ?? "unknown reason"}`);
      }
      if (retryInterrupted) {
        const decision = row.decision;
        if (!row.actor || !samePrincipal(row.actor, decider) ||
            !decision || !samePrincipal(decision.decider, decider)) {
          throw new Error("Not eligible to decide: only the original actor and decider may retry");
        }
        if (decision.verdict !== verdict || (decision.comment ?? null) !== comment) {
          throw new Error("Interrupted retry must preserve the original verdict and comment");
        }
        if (["completed", "rejected"].includes(row.status)) return "unchanged";
        if (["completed", "failed", "cancelled"].includes(row.run_status) ||
            !["waiting", "running", "routing"].includes(row.node_status)) {
          throw new Error("Cannot retry a work item outside an active run and node");
        }
        if (row.performer !== "human" || !["running", "submitted"].includes(row.status)) {
          throw new Error(`Work item is ${row.status}, not an interrupted human decision`);
        }
        if (row.status === "submitted") return "submitted";
        // The downstream Action may have committed before its receipt was lost. Replay is explicit.
        await client.query(
          `UPDATE ${this.t(schema, "_work_item")}
              SET status = 'submitted', updated_at = now()
            WHERE id = $1`,
          [workItemId],
        );
        await this.appendEvent(client, schema, runId, row.node_instance_id, "work-item.retry-requested", {
          workItemId,
          decider,
          previousStatus: row.status,
          previousAttempt: row.attempt,
        });
        return "submitted";
      }
      await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'submitted', decision = $2::jsonb, actor = COALESCE(actor, $3), updated_at = now()
          WHERE id = $1`,
        [workItemId, JSON.stringify({ verdict, decider, comment }), decider],
      );
      await this.appendEvent(client, schema, runId, row.node_instance_id, "work-item.decided", {
        workItemId,
        decider,
        verdict,
        comment,
      });
      return "submitted";
    });
  }

  async beginWorkItem(
    runId: string,
    workItemId: string,
    allowedStatuses: WorkItemStatus[],
  ): Promise<boolean> {
    const schema = await this.domains.schemaForRun(runId);
    const result = await this.db.query(
      `UPDATE ${this.t(schema, "_work_item")}
          SET status = 'running', attempt = attempt + 1, updated_at = now()
        WHERE id = $1 AND run_id = $2 AND status = ANY($3::text[])`,
      [workItemId, runId, allowedStatuses],
    );
    return result.rowCount === 1;
  }

  async parkWorkItem(runId: string, workItemId: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      const item = await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'waiting_input', error = NULL, updated_at = now()
          WHERE id = $1 AND run_id = $2
            AND status NOT IN ('completed','rejected','timed_out','failed','cancelled')
          RETURNING node_instance_id`,
        [workItemId, runId],
      );
      const nodeInstanceId = item.rows[0]?.node_instance_id;
      if (!nodeInstanceId) return;
      await client.query(
        `UPDATE ${this.t(schema, "_node_instance")}
            SET status = 'waiting', updated_at = now()
          WHERE id = $1 AND status = 'routing'`,
        [nodeInstanceId],
      );
      await this.appendEvent(client, schema, runId, nodeInstanceId, "work_item.waiting_input", {
        workItemId,
      });
    });
  }

  async finishWorkItem(
    runId: string,
    workItemId: string,
    output: unknown,
  ): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) =>
      this.finishWorkItemInTransaction(client, schema, runId, workItemId, output));
  }

  private async finishWorkItemInTransaction(
    client: import("pg").PoolClient,
    schema: string,
    runId: string,
    workItemId: string,
    output: unknown,
  ): Promise<void> {
    const selected = await client.query(
      `SELECT node_instance_id, work_key, decision
         FROM ${this.t(schema, "_work_item")}
        WHERE id = $1 AND run_id = $2
        FOR UPDATE`,
      [workItemId, runId],
    );
    if (!selected.rowCount) throw new Error("Work item not found");
    const row = selected.rows[0];
    const rejected = row.decision?.verdict === "reject";
    await client.query(
      `UPDATE ${this.t(schema, "_work_item")}
          SET status = $2, output = $3::jsonb, error = CASE WHEN $2 = 'rejected' THEN $4 ELSE NULL END,
              updated_at = now(), completed_at = now()
        WHERE id = $1`,
      [
        workItemId,
        rejected ? "rejected" : "completed",
        JSON.stringify(output ?? null),
        rejected ? "Rejected by work item decision" : null,
      ],
    );
    await client.query(
      `INSERT INTO ${this.t(schema, "_artifact")}
         (id, run_id, node_instance_id, work_item_id, artifact_key, payload)
       VALUES ($1,$2,$3,$4,$5,$6::jsonb)
       ON CONFLICT (work_item_id) DO UPDATE SET payload = EXCLUDED.payload`,
      [
        crypto.randomUUID(),
        runId,
        row.node_instance_id,
        workItemId,
        row.work_key,
        JSON.stringify(output ?? null),
      ],
    );
    await this.appendEvent(client, schema, runId, row.node_instance_id, "work-item.completed", {
      workItemId,
      rejected,
      output,
    });
  }

  async failWorkItem(runId: string, workItemId: string, error: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      const result = await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'failed', error = $2, updated_at = now(), completed_at = now()
          WHERE id = $1 AND run_id = $3
            AND status NOT IN ('completed','rejected','timed_out','failed','cancelled')
          RETURNING node_instance_id`,
        [workItemId, error, runId],
      );
      if (result.rowCount) {
        await this.appendEvent(client, schema, runId, result.rows[0].node_instance_id, "work-item.failed", {
          workItemId,
          error,
        });
      }
    });
  }

  /**
   * Close unhandled WorkItems with a system-generated timeout result. The
   * engine then routes the owning node with outcome `timed_out`.
   */
  async expireWorkItems(
    runId: string,
    nodeInstanceId: string,
    workItemIds: readonly string[],
    expiredAt: Date = new Date(),
  ): Promise<string[]> {
    if (workItemIds.length === 0) return [];
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const output = {
        outcome: "timed_out",
        expiresAt: expiredAt.toISOString(),
        reason: "Work item expired before it was handled",
      };
      const result = await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'timed_out',
                output = $4::jsonb,
                error = $5,
                updated_at = $6,
                completed_at = $6
          WHERE run_id = $1
            AND node_instance_id = $2
            AND id = ANY($3::uuid[])
            AND status IN ('available','assigned','ready')
          RETURNING id, work_key`,
        [
          runId,
          nodeInstanceId,
          workItemIds,
          JSON.stringify(output),
          output.reason,
          expiredAt.toISOString(),
        ],
      );
      for (const row of result.rows) {
        await client.query(
          `INSERT INTO ${this.t(schema, "_artifact")}
             (id, run_id, node_instance_id, work_item_id, artifact_key, payload)
           VALUES ($1,$2,$3,$4,$5,$6::jsonb)
           ON CONFLICT (work_item_id) DO UPDATE SET payload = EXCLUDED.payload`,
          [
            crypto.randomUUID(),
            runId,
            nodeInstanceId,
            row.id,
            row.work_key,
            JSON.stringify(output),
          ],
        );
      }
      const timedOut = result.rows.map((row) => String(row.id));
      if (timedOut.length > 0) {
        await this.appendEvent(client, schema, runId, nodeInstanceId, "work-items.timed_out", {
          workItemIds: timedOut,
          expiresAt: expiredAt.toISOString(),
        });
      }
      return timedOut;
    });
  }

  async cancelOpenWorkItems(
    runId: string,
    nodeInstanceId: string,
    keepWorkItemIds: readonly string[] = [],
  ): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'cancelled', updated_at = now(), completed_at = now()
          WHERE run_id = $1 AND node_instance_id = $2
            AND status NOT IN ('completed','rejected','timed_out','failed','cancelled')
            AND NOT (id = ANY($3::uuid[]))`,
        [runId, nodeInstanceId, keepWorkItemIds],
      );
      await this.appendEvent(client, schema, runId, nodeInstanceId, "work-items.cancelled", {
        keepWorkItemIds,
      });
    });
  }

  async recordTransition(
    runId: string,
    fromInstanceId: string,
    fromNodeId: string,
    toNodeId: string,
    outcome: string,
    status: "active" | "dead",
  ): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.db.query(
      `INSERT INTO ${this.t(schema, "_node_transition")}
         (id, run_id, from_instance_id, from_node_id, to_node_id, outcome, status)
       VALUES ($1,$2,$3,$4,$5,$6,$7)
       ON CONFLICT (from_instance_id, to_node_id, outcome)
       DO UPDATE SET status = EXCLUDED.status`,
      [crypto.randomUUID(), runId, fromInstanceId, fromNodeId, toNodeId, outcome, status],
    );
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

  async queueAgentExecution(
    runId: string,
    nodeInstanceId: string,
    workItemId: string,
    agent: { id: string; instruction: string; outputMode?: "text" | "json"; timeoutMs?: number },
  ): Promise<string | null> {
    const schema = await this.domains.schemaForRun(runId);
    return this.tx(async (client) => {
      const inserted = await client.query(
        `INSERT INTO ${this.t(schema, "_agent_execution_request")}
           (id, run_id, node_instance_id, work_item_id, agent_id, instruction, output_mode, timeout_ms)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8)
         ON CONFLICT (work_item_id) DO NOTHING
         RETURNING id`,
        [
          crypto.randomUUID(),
          runId,
          nodeInstanceId,
          workItemId,
          agent.id,
          agent.instruction,
          agent.outputMode ?? "text",
          Math.max(1_000, Math.min(agent.timeoutMs ?? 90_000, 30 * 60_000)),
        ],
      );
      if (inserted.rowCount === 0) return null;
      await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'ready', updated_at = now()
          WHERE id = $1 AND run_id = $2
            AND status IN ('assigned','available','ready')`,
        [workItemId, runId],
      );
      await this.appendEvent(client, schema, runId, nodeInstanceId, "agent.queued", {
        workItemId,
        agentId: agent.id,
      });
      return String(inserted.rows[0].id);
    });
  }

  async claimAgentExecution(domainId: string): Promise<AgentExecutionRequest | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const selected = await client.query(
        `SELECT a.*, n.node_id
           FROM ${this.t(schema, "_agent_execution_request")} a
           JOIN ${this.t(schema, "_node_instance")} n ON n.id = a.node_instance_id
          WHERE a.status = 'pending' OR (a.status = 'running' AND a.lease_until < now())
          ORDER BY a.created_at
          FOR UPDATE SKIP LOCKED
          LIMIT 1`,
      );
      if (!selected.rowCount) return null;
      const row = selected.rows[0];
      await client.query(
        `UPDATE ${this.t(schema, "_agent_execution_request")}
            SET status = 'running', attempt = attempt + 1,
                lease_until = now() + interval '3 minutes', updated_at = now()
          WHERE id = $1`,
        [row.id],
      );
      return {
        id: String(row.id),
        runId: String(row.run_id),
        nodeInstanceId: String(row.node_instance_id),
        nodeId: String(row.node_id),
        workItemId: String(row.work_item_id),
        agentId: String(row.agent_id),
        status: "running",
        attempt: Number(row.attempt) + 1,
        sessionId: row.session_id ?? null,
        agentRunId: row.agent_run_id ?? null,
        question: row.question ?? null,
        result: row.result ?? null,
        error: row.error ?? null,
      };
    });
  }

  async waitingAgentExecutions(
    domainId: string,
    limit = 100,
  ): Promise<AgentExecutionRequest[]> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `SELECT a.*, n.node_id
         FROM ${this.t(schema, "_agent_execution_request")} a
         JOIN ${this.t(schema, "_node_instance")} n ON n.id = a.node_instance_id
        WHERE a.status = 'waiting_input'
        ORDER BY a.updated_at, a.created_at
        LIMIT $1`,
      [Math.max(1, Math.min(limit, 500))],
    );
    return result.rows.map((row) => ({
      id: String(row.id),
      runId: String(row.run_id),
      nodeInstanceId: String(row.node_instance_id),
      nodeId: String(row.node_id),
      workItemId: String(row.work_item_id),
      agentId: String(row.agent_id),
      status: String(row.status) as AgentExecutionRequest["status"],
      attempt: Number(row.attempt),
      sessionId: row.session_id ?? null,
      agentRunId: row.agent_run_id ?? null,
      question: row.question ?? null,
      result: row.result ?? null,
      error: row.error ?? null,
    }));
  }

  async refreshWaitingAgentExecution(
    domainId: string,
    requestId: string,
    waiting: {
      sessionId: string;
      agentRunId: string | null;
      question: unknown;
    },
  ): Promise<boolean> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `UPDATE ${this.t(schema, "_agent_execution_request")}
          SET session_id = $2, agent_run_id = $3, question = $4::jsonb,
              updated_at = now()
        WHERE id = $1 AND status = 'waiting_input'
          AND (
            session_id IS DISTINCT FROM $2
            OR agent_run_id IS DISTINCT FROM $3
            OR question IS DISTINCT FROM $4::jsonb
          )`,
      [requestId, waiting.sessionId, waiting.agentRunId, JSON.stringify(waiting.question ?? null)],
    );
    return result.rowCount === 1;
  }

  async completeWaitingAgentExecution(
    domainId: string,
    requestId: string,
    result: {
      sessionId: string;
      agentRunId: string;
      output: unknown;
    },
  ): Promise<{ runId: string; workItemId: string } | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const completed = await client.query(
        `UPDATE ${this.t(schema, "_agent_execution_request")} a
            SET status = 'completed', session_id = $2, agent_run_id = $3,
                result = $4::jsonb, question = NULL, error = NULL,
                lease_until = NULL, updated_at = now()
          WHERE a.id = $1 AND a.status = 'waiting_input'
            AND EXISTS (
              SELECT 1 FROM ${this.t(schema, "_work_item")} w
               WHERE w.id = a.work_item_id AND w.run_id = a.run_id
                 AND w.status = 'waiting_input'
            )
          RETURNING a.run_id, a.work_item_id`,
        [
          requestId,
          result.sessionId,
          result.agentRunId,
          JSON.stringify(result.output ?? null),
        ],
      );
      if (!completed.rowCount) return null;
      const runId = String(completed.rows[0].run_id);
      const workItemId = String(completed.rows[0].work_item_id);
      await this.finishWorkItemInTransaction(
        client,
        schema,
        runId,
        workItemId,
        result.output,
      );
      return { runId, workItemId };
    });
  }

  async failWaitingAgentExecution(
    domainId: string,
    requestId: string,
    error: string,
  ): Promise<{ runId: string; workItemId: string } | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const failed = await client.query(
        `UPDATE ${this.t(schema, "_agent_execution_request")}
            SET status = 'failed', error = $2, question = NULL,
                lease_until = NULL, updated_at = now()
          WHERE id = $1 AND status = 'waiting_input'
          RETURNING run_id, work_item_id`,
        [requestId, error],
      );
      if (!failed.rowCount) return null;
      const runId = String(failed.rows[0].run_id);
      const workItemId = String(failed.rows[0].work_item_id);
      const item = await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'failed', error = $2, updated_at = now(), completed_at = now()
          WHERE id = $1 AND run_id = $3
            AND status NOT IN ('completed','rejected','timed_out','failed','cancelled')
          RETURNING node_instance_id`,
        [workItemId, error, runId],
      );
      if (item.rowCount) {
        await this.appendEvent(
          client,
          schema,
          runId,
          item.rows[0].node_instance_id,
          "work-item.failed",
          { workItemId, error },
        );
      }
      return { runId, workItemId };
    });
  }

  async completeAgentExecution(
    domainId: string,
    requestId: string,
    result: {
      sessionId: string;
      agentRunId: string;
      output: unknown;
    },
  ): Promise<void> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_execution_request")}
          SET status = 'completed', session_id = $2, agent_run_id = $3,
              result = $4::jsonb, lease_until = NULL, updated_at = now()
        WHERE id = $1 AND status = 'running'`,
      [requestId, result.sessionId, result.agentRunId, JSON.stringify(result.output ?? null)],
    );
  }

  async parkAgentExecution(
    domainId: string,
    requestId: string,
    waiting: {
      sessionId: string;
      agentRunId: string;
      question: unknown;
    },
  ): Promise<void> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_execution_request")}
          SET status = 'waiting_input', session_id = $2, agent_run_id = $3,
              question = $4::jsonb, lease_until = NULL, updated_at = now()
        WHERE id = $1 AND status = 'running'`,
      [requestId, waiting.sessionId, waiting.agentRunId, JSON.stringify(waiting.question ?? null)],
    );
  }

  async resumeAgentExecution(
    domainId: string,
    requestId: string,
  ): Promise<boolean> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `UPDATE ${this.t(schema, "_agent_execution_request")}
          SET status = 'running', question = NULL, lease_until = now() + interval '3 minutes',
              updated_at = now()
        WHERE id = $1 AND status = 'waiting_input'`,
      [requestId],
    );
    return result.rowCount === 1;
  }

  async agentExecutionForWorkItem(
    runId: string,
    workItemId: string,
  ): Promise<AgentExecutionRequest | null> {
    const schema = await this.domains.schemaForRun(runId);
    const result = await this.db.query(
      `SELECT a.*, n.node_id
         FROM ${this.t(schema, "_agent_execution_request")} a
         JOIN ${this.t(schema, "_node_instance")} n ON n.id = a.node_instance_id
        WHERE a.run_id = $1 AND a.work_item_id = $2`,
      [runId, workItemId],
    );
    if (result.rowCount === 0) return null;
    const row = result.rows[0];
    return {
      id: row.id,
      runId: row.run_id,
      nodeInstanceId: row.node_instance_id,
      nodeId: row.node_id,
      workItemId: row.work_item_id,
      agentId: row.agent_id,
      status: row.status,
      attempt: Number(row.attempt),
      sessionId: row.session_id ?? null,
      agentRunId: row.agent_run_id ?? null,
      question: row.question ?? null,
      result: row.result ?? null,
      error: row.error ?? null,
    };
  }

  async failAgentExecution(domainId: string, requestId: string, error: string): Promise<void> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_execution_request")}
          SET status = 'failed', error = $2, lease_until = NULL, updated_at = now()
        WHERE id = $1 AND status IN ('pending','running')`,
      [requestId, error],
    );
  }

  async createAgentMailboxItem(
    domainId: string,
    input: {
      idempotencyKey: string;
      agentId: string;
      instruction: string;
      outputMode?: "text" | "json";
      timeoutMs?: number;
      sourceKind?: string;
      sourceRef?: string | null;
      executeAs?: string | null;
      onBehalfOf?: string | null;
      input?: Record<string, unknown>;
    },
    id: string = crypto.randomUUID(),
    register?: (id: string) => Promise<void>,
  ): Promise<AgentMailboxItem> {
    const schema = await this.domains.schemaForDomain(domainId);
    const byKey = `SELECT * FROM ${this.t(schema, "_agent_mailbox_item")} WHERE idempotency_key = $1`;
    if (register) {
      const found = await this.db.query(byKey, [input.idempotencyKey]);
      if (found.rowCount) return mapAgentMailboxItem(found.rows[0]);
      await register(id);
    }
    await this.db.query(
      `INSERT INTO ${this.t(schema, "_agent_mailbox_item")}
         (id, idempotency_key, agent_id, instruction, output_mode, timeout_ms,
          source_kind, source_ref, execute_as, on_behalf_of, input)
       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb)
       ON CONFLICT (idempotency_key) DO NOTHING`,
      [
        id,
        input.idempotencyKey,
        input.agentId,
        input.instruction,
        input.outputMode ?? "text",
        Math.max(1_000, Math.min(input.timeoutMs ?? 90_000, 30 * 60_000)),
        input.sourceKind ?? "external",
        input.sourceRef ?? null,
        input.executeAs ?? null,
        input.onBehalfOf ?? null,
        JSON.stringify(input.input ?? {}),
      ],
    );
    const found = await this.db.query(byKey, [input.idempotencyKey]);
    return mapAgentMailboxItem(found.rows[0]);
  }

  async getAgentMailboxItem(
    domainId: string,
    itemId: string,
  ): Promise<AgentMailboxItem | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `SELECT * FROM ${this.t(schema, "_agent_mailbox_item")} WHERE id = $1`,
      [itemId],
    );
    return result.rowCount ? mapAgentMailboxItem(result.rows[0]) : null;
  }

  async claimAgentMailboxItem(domainId: string): Promise<AgentMailboxItem | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const selected = await client.query(
        `SELECT * FROM ${this.t(schema, "_agent_mailbox_item")}
          WHERE status = 'pending' OR (status = 'running' AND lease_until < now())
          ORDER BY created_at
          FOR UPDATE SKIP LOCKED
          LIMIT 1`,
      );
      if (!selected.rowCount) return null;
      const row = selected.rows[0];
      const updated = await client.query(
        `UPDATE ${this.t(schema, "_agent_mailbox_item")}
            SET status = 'running', attempt = attempt + 1,
                lease_until = now() + interval '3 minutes', updated_at = now()
          WHERE id = $1
          RETURNING *`,
        [row.id],
      );
      return mapAgentMailboxItem(updated.rows[0]);
    });
  }

  async parkAgentMailboxItem(
    domainId: string,
    itemId: string,
    waiting: { sessionId: string; agentRunId: string; question: unknown },
  ): Promise<void> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_mailbox_item")}
          SET status = 'waiting_input', session_id = $2, agent_run_id = $3,
              question = $4::jsonb, lease_until = NULL, updated_at = now()
        WHERE id = $1 AND status = 'running'`,
      [itemId, waiting.sessionId, waiting.agentRunId, JSON.stringify(waiting.question ?? null)],
    );
  }

  async resumeAgentMailboxItem(domainId: string, itemId: string): Promise<boolean> {
    const schema = await this.domains.schemaForDomain(domainId);
    const result = await this.db.query(
      `UPDATE ${this.t(schema, "_agent_mailbox_item")}
          SET status = 'running', question = NULL,
              lease_until = now() + interval '3 minutes', updated_at = now()
        WHERE id = $1 AND status = 'waiting_input'`,
      [itemId],
    );
    return result.rowCount === 1;
  }

  async completeAgentMailboxItem(
    domainId: string,
    itemId: string,
    result: { sessionId: string; agentRunId: string; output: unknown },
  ): Promise<void> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_mailbox_item")}
          SET status = 'completed', session_id = $2, agent_run_id = $3,
              result = $4::jsonb, question = NULL, lease_until = NULL,
              updated_at = now(), completed_at = now()
        WHERE id = $1 AND status = 'running'`,
      [itemId, result.sessionId, result.agentRunId, JSON.stringify(result.output ?? null)],
    );
  }

  async failAgentMailboxItem(domainId: string, itemId: string, error: string): Promise<void> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_mailbox_item")}
          SET status = 'failed', error = $2, lease_until = NULL,
              updated_at = now(), completed_at = now()
        WHERE id = $1 AND status IN ('pending','running','waiting_input')`,
      [itemId, error],
    );
  }

  async cancelAgentMailboxItem(
    domainId: string,
    itemId: string,
    reason: string | null = null,
  ): Promise<AgentMailboxItem | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_mailbox_item")}
          SET status = 'cancelled', error = COALESCE($2, error),
              lease_until = NULL, updated_at = now(), completed_at = now()
        WHERE id = $1 AND status IN ('pending','running','waiting_input')`,
      [itemId, reason],
    );
    return await this.getAgentMailboxItem(domainId, itemId);
  }

  async retryAgentMailboxItem(
    domainId: string,
    itemId: string,
  ): Promise<AgentMailboxItem | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    await this.db.query(
      `UPDATE ${this.t(schema, "_agent_mailbox_item")}
          SET status = 'pending', error = NULL, question = NULL, result = NULL,
              session_id = NULL, agent_run_id = NULL, lease_until = NULL,
              completed_at = NULL, updated_at = now()
        WHERE id = $1 AND status IN ('failed','cancelled')`,
      [itemId],
    );
    return await this.getAgentMailboxItem(domainId, itemId);
  }

  async claimAgentAssignment(domainId: string): Promise<AssignmentRequest | null> {
    const schema = await this.domains.schemaForDomain(domainId);
    return this.tx(async (client) => {
      const selected = await client.query(
        `SELECT a.*
           FROM ${this.t(schema, "_assignment_request")} a
           JOIN ${this.t(schema, "_workflow_run")} r ON r.id = a.run_id
          WHERE r.status NOT IN ('completed','failed','cancelled')
            AND (a.status = 'pending' OR (a.status = 'running' AND a.lease_until < now()))
          ORDER BY a.created_at
          FOR UPDATE OF a SKIP LOCKED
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
      const updated = await client.query(
        `UPDATE ${this.t(schema, "_workflow_run")}
            SET status = $2,
                started_at = CASE WHEN $2 = 'running' THEN COALESCE(started_at, now()) ELSE started_at END,
                ended_at = CASE WHEN $2 IN ('completed','failed','cancelled') THEN now() ELSE ended_at END,
                updated_at = now()
          WHERE id = $1
            AND status NOT IN ('completed','failed','cancelled')`,
        [runId, status],
      );
      if ((updated.rowCount ?? 0) === 0) return;
      await this.appendEvent(client, schema, runId, null, "run.status", { status });
    });
  }

  async cancelRun(
    runId: string,
    reason: string | null = null,
    details?: Record<string, unknown>,
  ): Promise<RunRecord> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      const current = await client.query(
        `SELECT status FROM ${this.t(schema, "_workflow_run")} WHERE id = $1 FOR UPDATE`,
        [runId],
      );
      if (current.rowCount === 0) throw new Error("Run not found");
      if (["completed", "failed", "cancelled"].includes(String(current.rows[0].status))) return;

      await client.query(
        `UPDATE ${this.t(schema, "_workflow_run")}
            SET status = 'cancelled', error = COALESCE($2, error),
                ended_at = now(), updated_at = now(),
                background_state = CASE WHEN background_state IS NOT NULL THEN 'finished' ELSE NULL END,
                background_credential = NULL,
                background_lease = NULL,
                background_lease_until = NULL
          WHERE id = $1`,
        [runId, reason],
      );
      await client.query(
        `UPDATE ${this.t(schema, "_node_instance")}
            SET status = 'cancelled', error = COALESCE($2, error),
                ended_at = now(), updated_at = now()
          WHERE run_id = $1
            AND status NOT IN ('completed','skipped','failed','cancelled')`,
        [runId, reason],
      );
      await client.query(
        `UPDATE ${this.t(schema, "_work_item")}
            SET status = 'cancelled', error = COALESCE($2, error),
                updated_at = now(), completed_at = now()
          WHERE run_id = $1
            AND status NOT IN ('completed','rejected','timed_out','failed','cancelled')`,
        [runId, reason],
      );
      await client.query(
        `UPDATE ${this.t(schema, "_agent_execution_request")}
            SET status = 'cancelled', error = COALESCE($2, error),
                lease_until = NULL, updated_at = now()
          WHERE run_id = $1
            AND status IN ('pending','running','waiting_input')`,
        [runId, reason],
      );
      await client.query(
        `UPDATE ${this.t(schema, "_step_run")}
            SET status = 'skipped', error = COALESCE($2, error),
                ended_at = now()
          WHERE run_id = $1
            AND status NOT IN ('done','failed','skipped')`,
        [runId, reason],
      );
      await client.query(
        `UPDATE ${this.t(schema, "_assignment_request")}
            SET status = 'failed', error = COALESCE($2, error),
                lease_until = NULL, updated_at = now()
          WHERE run_id = $1
            AND status IN ('pending','running')`,
        [runId, reason],
      );
      await client.query(
        `UPDATE ${this.t(schema, "_case")}
            SET status = 'cancelled', updated_at = now()
          WHERE run_id = $1 AND status = 'open'`,
        [runId],
      );
      await this.appendEvent(client, schema, runId, null, "run.cancelled", {
        ...(details ?? {}),
        reason,
      });
    });
    const run = await this.getRun(runId);
    if (!run) throw new Error("Run not found");
    return run;
  }

  /** Mark a run failed for a reason that outlives its steps (for example a rejected decision). */
  async failRun(runId: string, error: string): Promise<void> {
    const schema = await this.domains.schemaForRun(runId);
    await this.tx(async (client) => {
      const updated = await client.query(
        `UPDATE ${this.t(schema, "_workflow_run")}
            SET status = 'failed', error = $2, ended_at = now(), updated_at = now()
          WHERE id = $1
            AND status NOT IN ('completed','failed','cancelled')`,
        [runId, error],
      );
      if ((updated.rowCount ?? 0) === 0) return;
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

function agentQuestionInteraction(
  question: unknown,
  sessionId: unknown,
  agentRunId: unknown,
): AgentQuestionInteraction {
  const value = question !== null && typeof question === "object"
    ? question as Record<string, unknown>
    : {};
  return {
    kind: "agentQuestion",
    sessionId: typeof sessionId === "string" ? sessionId : null,
    agentRunId: typeof agentRunId === "string" ? agentRunId : null,
    question: {
      requestId: typeof value.requestId === "string" ? value.requestId : null,
      message: typeof value.message === "string" && value.message.trim()
        ? value.message
        : "Agent requested human input",
      defaultAssumption: typeof value.defaultAssumption === "string"
        ? value.defaultAssumption
        : null,
      options: Array.isArray(value.options) ? value.options : [],
    },
  };
}

function mapAgentMailboxItem(row: Record<string, any>): AgentMailboxItem {
  return {
    id: String(row.id),
    idempotencyKey: String(row.idempotency_key),
    agentId: String(row.agent_id),
    instruction: String(row.instruction),
    outputMode: row.output_mode === "json" ? "json" : "text",
    timeoutMs: Number(row.timeout_ms),
    sourceKind: String(row.source_kind),
    sourceRef: row.source_ref ?? null,
    executeAs: row.execute_as ?? null,
    onBehalfOf: row.on_behalf_of ?? null,
    input: row.input ?? {},
    status: row.status,
    attempt: Number(row.attempt),
    sessionId: row.session_id ?? null,
    agentRunId: row.agent_run_id ?? null,
    question: row.question ?? null,
    result: row.result ?? null,
    error: row.error ?? null,
    createdAt: iso(row.created_at)!,
    updatedAt: iso(row.updated_at)!,
    completedAt: iso(row.completed_at),
  };
}
