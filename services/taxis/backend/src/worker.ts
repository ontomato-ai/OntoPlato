import type pg from "pg";
import { z } from "zod";
import { transaction } from "./database.js";
import { execute } from "./engine.js";
import { Refusal, type Result } from "./contracts.js";
import { liveInputs } from "./dispatch.js";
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

const receipt = z.discriminatedUnion("state", [
  z.object({ state: z.literal("running"), ref: z.string().min(1) }),
  z.object({ state: z.literal("succeeded"), result: z.unknown() }),
  z.object({ state: z.literal("failed"), reason: z.string().max(120) }),
]);
type Response = z.infer<typeof receipt>;
export interface AgentAdapter {
  submit(job: Job): Promise<Response>;
  status(ref: string, job: Job): Promise<Response>;
}
export type Registry = Map<string, AgentAdapter>;

// The gateway owns the remote protocol. Endpoints are operator configuration, never plan data.
export function httpAdapters(settings: string): Registry {
  const profiles = z
    .record(z.object({ url: z.string().url(), token: z.string().min(1) }))
    .parse(JSON.parse(settings || "{}"));
  const registry: Registry = new Map();
  for (const [name, { url, token }] of Object.entries(profiles)) {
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
    registry.set(name, { submit: (job) => request(job), status: (ref, job) => request(job, ref) });
  }
  return registry;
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
    );
  }
  async due() {
    const due = await this.pool
      .query(`SELECT t.id,a.project_id FROM timer t JOIN assignment a ON a.id=t.assignment_id
      WHERE t.status='pending' AND t.due_at<=now() ORDER BY t.due_at LIMIT 25`);
    for (const timer of due.rows) await this.internal(timer.project_id, "CheckDue", { timerId: timer.id });
    return due.rowCount;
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
    const finish = async (state: string, error?: string, ref?: string) => {
      await transaction(this.pool, async (db) => {
        const p = await loadProject(db, e.project_id, {
          actor: "taxis-worker",
          domain: this.domain,
          system: true,
        });
        const saved = await db.query(
          `UPDATE outbox SET status=$3,last_error=$4,lease_token=NULL,lease_until=NULL,
          next_attempt_at=now()+make_interval(secs=>least(120,attempts*2))
          WHERE id=$1 AND lease_token=$2 AND status='leased' AND lease_until>clock_timestamp() RETURNING id`,
          [claim.id, claim.lease_token, state, error],
        );
        if (!saved.rowCount) return;
        const executionState = state === "pending" ? (ref ? "running" : "queued") : state;
        await db.query(
          `UPDATE execution SET status=$2,external_ref=coalesce($3,external_ref),updated_at=now()
          WHERE id=$1 AND status NOT IN ('succeeded','cancelled')`,
          [e.id, executionState, ref],
        );
        if (state === "unknown" || state === "failed") {
          const issueId = await p.openIssue("execution_" + state + ":" + e.id, e.assignment_id);
          if (issueId) {
            await db.query("UPDATE project SET rev=rev+1 WHERE id=$1", [p.id]);
            await db.query(
              `INSERT INTO domain_event(project_id,rev,ordinal,command_id,actor_id,event_type,detail)
              VALUES ($1,$2,0,$3,'taxis-worker','IssueOpened',$4)`,
              [p.id, p.row.rev + 1, claim.lease_token, { issueId, executionId: e.id }],
            );
          }
        }
      });
    };
    try {
      const allowed = await transaction(this.pool, async (db) => {
        const p = await loadProject(db, e.project_id, {
          actor: e.actor_id,
          domain: this.domain,
          system: true,
        });
        const roles =
          e.kind === "plan"
            ? ["owner", "pm"]
            : e.kind === "review"
              ? ["owner", "reviewer", "pm"]
              : ["worker", "owner", "pm"];
        if (!(await p.binding(e.actor_id, roles))) return false;
        if (e.assignment_id) {
          const valid = await db.query(
            `SELECT 1 FROM assignment WHERE id=$1 AND status NOT IN ('revoked','closed')`,
            [e.assignment_id],
          );
          if (!valid.rowCount || !(await liveInputs(p, e.assignment_id))) return false;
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
        await finish("cancelled", "STALE_EXECUTION");
        return true;
      }
      const adapter = this.adapters.get(e.adapter);
      if (!adapter) {
        await finish("failed", "ADAPTER_UNAVAILABLE");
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
      await finish(
        invalid || claim.attempts >= 5 ? "unknown" : "pending",
        invalid ? "RESULT_REFUSED" : "TRANSPORT_UNCERTAIN",
        e.external_ref,
      );
    }
    return true;
  }
}
