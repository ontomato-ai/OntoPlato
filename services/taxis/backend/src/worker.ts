import { channelAdapter, workflowAdapter } from "./platform.js";
import { react } from "./autonomy.js";
import { obsoleteDecision } from "./management.js";
import { checkAssistant, parseProfiles, resolveProfile, type Profiles } from "./resources.js";
import { hermesAdapter } from "./hermes.js";
import type pg from "pg";
import { z } from "zod";
import { transaction } from "./database.js";
import { execute } from "./engine.js";
import { Refusal, type Result } from "./contracts.js";
import { effectHolds, liveInputs } from "./dispatch.js";
import { loadProject } from "./project.js";

export type Job = {
  executionId: string;
  operationKey: string;
  projectId: string;
  kind: Result["kind"];
  domain: string;
  actor: string;
  agentRef: string;
  context: Record<string, unknown>;
};

const executionRoles: Record<Job["kind"], string[]> = {
  draft: ["worker", "owner", "pm"],
  message: ["owner", "pm", "worker", "reviewer", "coordinator"],
  steer: ["pm"],
  plan: ["owner", "pm"],
  review: ["owner", "reviewer", "pm"],
  work: ["worker", "owner", "pm"],
};

const receipt = z.discriminatedUnion("state", [
  z.object({ state: z.literal("running"), ref: z.string().min(1) }),
  z.object({ state: z.literal("succeeded"), result: z.unknown() }),
  z.object({ state: z.literal("failed"), reason: z.string().max(120) }),
]);
type Response = z.infer<typeof receipt>;
export interface AgentAdapter {
  replaySafe?: boolean;
  workflow?: boolean;
  cancel?(ref: string, operationKey: string): Promise<"cancelled" | "terminal" | "pending">;
  submit(job: Job): Promise<Response>;
  status(ref: string, job: Job): Promise<Response>;
}
export type Registry = Map<string, AgentAdapter> & { profiles?: Profiles };

// The gateway owns the remote protocol. Endpoints are operator configuration, never plan data.
export function httpAdapters(settings: string, site?: Parameters<typeof parseProfiles>[1]): Registry {
  const profiles = parseProfiles(settings, site);
  const registry: Registry = new Map();
  registry.profiles = profiles;
  for (const [name, profile] of Object.entries(profiles.configured)) registry.set(name, adapterFor(profile));
  return registry;
}

function adapterFor(profile: Profiles["configured"][string]): AgentAdapter {
  if (profile.protocol === "ontoplato") return channelAdapter(profile);
  if (profile.protocol === "praxis") return workflowAdapter(profile);
  if (profile.protocol === "hermes") return hermesAdapter(profile);
  const { url, token } = profile;
  const base = url.replace(/\/$/, "");
  async function request(job: Job, ref?: string) {
    const path = ref ? "/runs/" + encodeURIComponent(ref) : "/runs";
    const response = await fetch(base + path, {
      method: ref ? "GET" : "POST",
      redirect: "error",
      signal: AbortSignal.timeout(15000),
      headers: {
        authorization: "Bearer " + token,
        "content-type": "application/json",
        "idempotency-key": job.operationKey,
      },
      body: ref ? undefined : JSON.stringify(job),
    });
    if (!response.ok) throw new Error("Executor unavailable");
    return receipt.parse(await response.json());
  }
  return { submit: (job) => request(job), status: (ref, job) => request(job, ref) };
}

export class Worker {
  constructor(
    readonly pool: pg.Pool,
    readonly domain: string,
    readonly adapters: Registry,
  ) {}
  private async internal(projectId: string, commandName: string, payload: object) {
    return execute(
      this.pool,
      { actor: "taxis-worker", system: true, domain: this.domain },
      { schemaVersion: 1, commandName, commandId: crypto.randomUUID(), projectId, payload },
      this.adapters.profiles,
    );
  }
  async due() {
    const due = await this.pool
      .query(`SELECT t.id,a.project_id FROM timer t JOIN assignment a ON a.id=t.assignment_id
      WHERE t.status='pending' AND t.due_at<=now() ORDER BY t.due_at LIMIT 25`);
    for (const timer of due.rows) await this.internal(timer.project_id, "CheckDue", { timerId: timer.id });
    const wake = await this.pool
      .query(`SELECT a.project_id FROM autonomy a JOIN project p ON p.id=a.project_id
      WHERE p.status IN ('planning','active') AND a.policy->>'enabled'='true'
      AND (a.risk_at<=now() OR a.follow_up_at<=now() OR a.expiry_at<=now())
      ORDER BY least(a.risk_at,a.follow_up_at,a.expiry_at),a.project_id LIMIT 25`);
    for (const item of wake.rows) await this.internal(item.project_id, "WakePM", {});
    await this.cancelOne();
    return due.rowCount;
  }

  private async cancelOne() {
    const row = (
      await this.pool.query(`WITH target AS (
      SELECT c.execution_id FROM cancellation c WHERE state='pending' AND next_attempt_at<=now()
      ORDER BY next_attempt_at FOR UPDATE SKIP LOCKED LIMIT 1)
      UPDATE cancellation c SET attempts=attempts+1,next_attempt_at=now()+interval '45 seconds',lease_token=gen_random_uuid()
      FROM target t JOIN execution e ON t.execution_id=e.id JOIN runtime_binding r ON r.id=e.runtime_id
      WHERE c.execution_id=e.id RETURNING c.*,e.kind,e.external_ref,e.operation_key,e.project_id,r.adapter,r.agent_ref,r.actor_id`)
    ).rows[0];
    if (!row) return;
    let outcome = "pending";
    try {
      const adapter = await this.resolve(row, true);
      if (!adapter?.cancel) outcome = "unsupported";
      else if (row.external_ref) outcome = await adapter.cancel(row.external_ref, row.operation_key);
    } catch {
      outcome = "pending";
    }
    if (outcome === "pending" && row.attempts >= 8) outcome = "unknown";
    await this.pool.query(
      `UPDATE cancellation SET state=$2,outcome=$3,next_attempt_at=now()+interval '5 seconds'
      WHERE execution_id=$1 AND lease_token=$4`,
      [row.execution_id, outcome === "pending" ? "pending" : "done", outcome, row.lease_token],
    );
  }
  private async resolve(
    row: { adapter: string; agent_ref: string; project_id: string; actor_id: string; kind: Job["kind"] },
    cancelling = false,
  ) {
    if (!this.adapters.profiles) return this.adapters.get(row.adapter);
    const profile = await resolveProfile(
      this.pool,
      this.adapters.profiles,
      { adapter: row.adapter, agentRef: row.agent_ref },
      row.project_id,
      row.actor_id,
      true,
      cancelling,
    );
    if (row.kind === "draft") checkAssistant(this.adapters.profiles, profile);
    return adapterFor(profile);
  }
  private async claim() {
    return transaction(this.pool, async (db) => {
      const claim = await db.query(`WITH candidate AS (
        SELECT o.id FROM outbox o JOIN execution e ON o.execution_id=e.id
        JOIN project p ON p.id=e.project_id WHERE p.status IN ('planning','active')
        AND ((o.status='pending' AND o.next_attempt_at<=now()) OR (o.status='leased' AND o.lease_until<=now()))
        ORDER BY o.next_attempt_at FOR UPDATE OF o SKIP LOCKED LIMIT 1)
        UPDATE outbox o SET lease_token=gen_random_uuid(),lease_until=now()+interval '45 seconds',
          attempts=attempts+1,status='leased' FROM candidate WHERE o.id=candidate.id RETURNING o.*`);
      return claim.rows[0];
    });
  }

  async once() {
    const claim = await this.claim();
    if (!claim) return false;
    const e = (
      await this.pool.query(
        `SELECT e.*,r.actor_id,r.agent_ref,r.adapter,r.retired_at
      FROM execution e JOIN runtime_binding r ON r.id=e.runtime_id WHERE e.id=$1`,
        [claim.execution_id],
      )
    ).rows[0];
    const guarded = e.kind === "work" && Boolean(e.context.contract?.effectKey);
    const finish = async (state: string, error?: string, ref?: string) => {
      await transaction(this.pool, async (db) => {
        const p = await loadProject(db, e.project_id, {
          actor: "taxis-worker",
          domain: this.domain,
          system: true,
        });
        const outdated = (e.kind === "plan" || e.kind === "steer") && (await obsoleteDecision(p, e.context));
        if (outdated) {
          state = "cancelled";
          error = "STALE_DECISION";
        }
        const saved = await db.query(
          `UPDATE outbox SET status=$3,last_error=$4,lease_token=NULL,lease_until=NULL,
          attempts=CASE WHEN $4::text IS NULL THEN 0 ELSE attempts END,
          next_attempt_at=now()+make_interval(secs=>least(120,attempts*2))
          WHERE id=$1 AND lease_token=$2 AND status='leased' AND lease_until>clock_timestamp() RETURNING id`,
          [claim.id, claim.lease_token, state, error],
        );
        if (!saved.rowCount) {
          // Revocation can win the race with admission by the provider.
          if (ref)
            await db.query(
              "UPDATE execution SET external_ref=$2 WHERE id=$1 AND status='cancelled' AND external_ref IS NULL",
              [e.id, ref],
            );
          return;
        }
        const executionState = state === "pending" ? (ref ? "running" : "queued") : state;
        await db.query(
          `UPDATE execution SET status=$2,external_ref=coalesce($3,external_ref),updated_at=now()
          WHERE id=$1 AND status NOT IN ('succeeded','cancelled')`,
          [e.id, executionState, ref],
        );
        if (outdated && ref) {
          await db.query("INSERT INTO cancellation(execution_id) VALUES ($1) ON CONFLICT DO NOTHING", [e.id]);
        }
        const uncertain =
          state === "unknown" ||
          (state === "cancelled" &&
            (e.external_ref || e.submit_started_at || claim.last_error === "TRANSPORT_UNCERTAIN")) ||
          (state === "failed" &&
            (e.external_ref || e.submit_started_at || (guarded && error === "EXECUTOR_REJECTED")));
        if (outdated && e.context.policyId) {
          p.emit("DecisionOutdated", { executionId: e.id, policyId: e.context.policyId });
        } else if (e.kind === "work" && e.assignment_id && uncertain) {
          await p.verifyEffect(e.assignment_id, e.id);
        } else if (e.kind !== "draft" && (state === "unknown" || state === "failed")) {
          await p.openIssue("execution_" + state + ":" + e.id, e.assignment_id);
        }
        if (p.events.length) {
          await react(p, !outdated && Boolean(e.context.policyId));
          await db.query("UPDATE project SET rev=rev+1 WHERE id=$1", [p.id]);
          for (const [i, event] of p.events.entries())
            await db.query(
              `INSERT INTO domain_event(project_id,rev,ordinal,command_id,actor_id,event_type,detail)
              VALUES($1,$2,$3,$4,'taxis-worker',$5,$6)`,
              [p.id, p.row.rev + 1, i, claim.lease_token, event.type, event.detail],
            );
        }
      });
    };
    let adapter: AgentAdapter | undefined;
    try {
      const allowed = await transaction(this.pool, async (db) => {
        const p = await loadProject(db, e.project_id, {
          actor: e.actor_id,
          domain: this.domain,
          system: true,
        });
        const roles = executionRoles[e.kind as Job["kind"]];
        if (!(await p.binding(e.actor_id, roles))) return false;
        if (e.context.policyId) {
          const current = await db.query(
            "SELECT 1 FROM autonomy WHERE project_id=$1 AND policy_id=$2 AND policy->>'enabled'='true'",
            [p.id, e.context.policyId],
          );
          if (!current.rowCount || !(await p.binding(e.actor_id, ["pm"]))) return false;
        }
        if ((e.kind === "plan" || e.kind === "steer") && (await obsoleteDecision(p, e.context))) return false;
        if (e.kind === "message") {
          const answered = await db.query("SELECT 1 FROM work_message WHERE in_reply_to=$1", [
            e.context.messageId,
          ]);
          if (answered.rowCount) return false;
        }
        if (e.assignment_id) {
          const valid = await db.query(
            `SELECT a.work_id FROM assignment a JOIN role_binding b ON b.id=a.role_binding_id
             WHERE a.id=$1 AND a.status NOT IN ('revoked','closed')
             AND ($2 <> 'draft' OR (a.status IN ('in_progress','acknowledged') AND b.revoked_at IS NULL
               AND (b.valid_until IS NULL OR b.valid_until>now())))`,
            [e.assignment_id, e.kind],
          );
          if (!valid.rowCount || !(await liveInputs(p, e.assignment_id))) return false;
          if (e.kind === "work" && !e.external_ref) {
            const key = e.context.contract?.effectKey ?? e.context.contract?.key;
            const holds = await effectHolds(p);
            if (holds(valid.rows[0].work_id, key)) return false;
          }
        }
        const active = await db.query(
          `SELECT 1 FROM outbox o JOIN execution e ON e.id=o.execution_id
          JOIN runtime_binding r ON e.runtime_id=r.id WHERE o.id=$1 AND o.lease_token=$2
          AND o.lease_until>clock_timestamp() AND e.status IN ('queued','running') AND r.retired_at IS NULL`,
          [claim.id, claim.lease_token],
        );
        if (p.row.status === "paused") return "paused";
        return Boolean(active.rowCount) && ["active", "planning"].includes(p.row.status);
      });
      if (allowed === "paused") {
        await finish("pending", "PROJECT_PAUSED", e.external_ref);
        return true;
      }
      if (!allowed) {
        await finish("cancelled", "STALE_EXECUTION", e.external_ref);
        return true;
      }
      try {
        adapter = await this.resolve(e);
      } catch (error) {
        if (!(error instanceof Refusal)) throw error;
        await finish(e.external_ref ? "unknown" : "failed", error.code, e.external_ref);
        return true;
      }
      if (!adapter) {
        await finish("failed", "ADAPTER_UNAVAILABLE", e.external_ref);
        return true;
      }
      if (Boolean(adapter.workflow) !== Boolean(e.kind === "work" && e.context.contract?.workflow)) {
        await finish("failed", "EXECUTOR_KIND_MISMATCH");
        return true;
      }
      if (guarded && !e.external_ref) {
        // Commit before calling the provider. Lease expiry cannot prove the request was never sent.
        const started = await this.pool.query(
          `UPDATE execution e SET submit_started_at=clock_timestamp() FROM outbox o
           WHERE e.id=$1 AND e.status='queued' AND e.submit_started_at IS NULL
             AND o.execution_id=e.id AND o.status='leased' AND o.lease_token=$2 AND o.lease_until>clock_timestamp()`,
          [e.id, claim.lease_token],
        );
        if (!started.rowCount) {
          await finish("unknown", "CHECK_ADMISSION");
          return true;
        }
      } else if (!e.external_ref && adapter.replaySafe === false && claim.attempts > 1) {
        await finish("unknown", "CHECK_ADMISSION");
        return true;
      }
      const job: Job = {
        executionId: e.id,
        operationKey: e.operation_key,
        projectId: e.project_id,
        kind: e.kind,
        domain: this.domain,
        actor: e.actor_id,
        agentRef: e.agent_ref,
        context: e.context,
      };
      const result = e.external_ref ? await adapter.status(e.external_ref, job) : await adapter.submit(job);
      if (result.state === "running") {
        if (e.external_ref && result.ref !== e.external_ref) throw new Refusal("RUN_MISMATCH");
        await finish("pending", undefined, result.ref);
      } else if (result.state === "failed") {
        await finish("failed", "EXECUTOR_REJECTED");
      } else {
        await this.internal(e.project_id, "ReceiveResult", {
          executionId: e.id,
          leaseToken: claim.lease_token,
          result: result.result,
        });
      }
    } catch (error) {
      if (error instanceof Refusal && error.code === "LEASE_LOST") return true;
      const invalid = error instanceof Refusal || error instanceof z.ZodError;
      const unsafe = !e.external_ref && (guarded || adapter?.replaySafe === false);
      await finish(
        unsafe || invalid || claim.attempts >= 5 ? "unknown" : "pending",
        invalid ? "RESULT_REFUSED" : "TRANSPORT_UNCERTAIN",
        e.external_ref,
      );
    }
    return true;
  }
}
