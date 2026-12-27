import type pg from "pg";
import {
  commands,
  digest,
  envelope,
  requireThat,
  Refusal,
  type Command,
  type Identity,
  type Payload,
  type Name,
} from "./contracts.js";
import { transaction } from "./database.js";
import { create, loadProject, Project } from "./project.js";
import { saveDraft, propose, decidePlan } from "./planning.js";
import { current, acknowledge, submit, review, revokeDecision } from "./delivery.js";
import { advance, revoke } from "./dispatch.js";
import { checkDue, coordinate, evaluate, observe } from "./coordination.js";
import { join, coordinateProjects, apply, reserve, settle, period, contribute } from "./program.js";

async function receive(p: Project, data: Payload<"ReceiveResult">) {
  requireThat(p.identity.system, "SYSTEM_ONLY", 403);
  const execution = (
    await p.db.query(
      `SELECT e.*,b.actor_id,b.retired_at,a.round,a.status AS assignment_status
    FROM execution e JOIN runtime_binding b ON b.id=e.runtime_id
    LEFT JOIN assignment a ON e.assignment_id=a.id WHERE e.project_id=$1 AND e.id=$2 FOR UPDATE OF e`,
      [p.id, data.executionId],
    )
  ).rows[0];
  requireThat(execution, "EXECUTION_NOT_FOUND", 404);
  const hash = digest(data.result);
  const seen = await p.db.query("SELECT digest FROM inbox WHERE execution_id=$1", [execution.id]);
  if (seen.rowCount) {
    requireThat(seen.rows[0].digest === hash, "RESULT_CONFLICT");
    return { disposition: "duplicate" };
  }
  if (data.leaseToken) {
    const lease = await p.db.query(
      `SELECT id FROM outbox WHERE execution_id=$1 AND lease_token=$2
      AND status='leased' AND lease_until>clock_timestamp() FOR UPDATE`,
      [execution.id, data.leaseToken],
    );
    requireThat(lease.rowCount || execution.status === "cancelled", "LEASE_LOST");
  }
  const r = data.result;
  requireThat(execution.kind === r.kind, "WRONG_RESULT_TYPE", 422);
  const stale =
    execution.retired_at ||
    execution.status === "cancelled" ||
    ["closed", "revoked"].includes(execution.assignment_status) ||
    ["closed", "terminated"].includes(p.row.status) ||
    (r.kind === "plan" && execution.context.basePlanId !== p.row.active_plan_id);
  const disposition = stale ? "historical" : "applied";
  const worker = new Project(p.db, p.row, { actor: execution.actor_id, domain: p.identity.domain });
  let result: object = {};
  if (!stale) {
    requireThat(
      p.row.status === "active" || (r.kind === "plan" && p.row.status === "planning"),
      "PROJECT_NOT_ACTIVE",
    );
    if (r.kind === "plan") {
      result = await saveDraft(worker, { plan: r.plan });
    } else if (r.kind === "work") {
      const ref = { assignmentId: execution.assignment_id, round: execution.round };
      if (execution.assignment_status === "issued") await acknowledge(worker, ref, true);
      result = await submit(worker, { ...ref, item: r.item, contentRef: r.contentRef, digest: r.digest });
    } else {
      requireThat(r.revisionId === execution.context.revisionId, "WRONG_REVIEW_TARGET");
      result = await review(
        worker,
        { revisionId: r.revisionId, reason: r.reason, purpose: execution.context.purpose, evidenceIds: [] },
        r.outcome === "accepted",
      );
    }
    p.events.push(...worker.events);
  }
  await p.db.query("INSERT INTO inbox(execution_id,digest,disposition) VALUES($1,$2,$3)", [
    execution.id,
    hash,
    disposition,
  ]);
  await p.db.query(
    `UPDATE execution SET status=CASE WHEN $2 THEN 'cancelled' ELSE 'succeeded' END,
    result=$3,updated_at=now() WHERE id=$1`,
    [execution.id, Boolean(stale), r],
  );
  await p.db.query(
    "UPDATE outbox SET status='done',lease_token=NULL,lease_until=NULL WHERE execution_id=$1",
    [execution.id],
  );
  p.emit("ExecutionObserved", { executionId: execution.id, actor: execution.actor_id, disposition });
  return { ...result, disposition };
}

async function handle(p: Project, cmd: Command): Promise<object> {
  const payload = <K extends Name>(name: K) => commands[name].parse(cmd.payload) as Payload<K>;
  const name = cmd.commandName;
  if (name === "ReceiveResult") return receive(p, payload(name));
  if (name === "CheckDue") return checkDue(p, payload(name).timerId);
  requireThat(!["closed", "terminated"].includes(p.row.status), "PROJECT_ENDED");
  if (p.row.status === "paused") {
    requireThat(
      [
        "ResumeProject",
        "TerminateProject",
        "RevokeRole",
        "RevokeDecision",
        "RecordObservation",
        "ResolveIssue",
      ].includes(name),
      "PROJECT_PAUSED",
    );
  }
  switch (name) {
    case "SavePlanDraft":
      return saveDraft(p, payload(name));
    case "ProposePlan":
      return propose(p, payload(name));
    case "RejectPlan": {
      const data = payload(name);
      return decidePlan(p, data, data.reason);
    }
    case "ApprovePlan":
      return decidePlan(p, payload(name));
    case "AcknowledgeAssignment":
    case "StartWork":
      return acknowledge(p, payload(name), name === "StartWork");
    case "SubmitDeliverable":
      return submit(p, payload(name));
    case "RequestRework":
    case "AcceptWork":
      return review(p, payload(name), name === "AcceptWork");
    case "RevokeDecision":
      return revokeDecision(p, payload(name));
    case "RecordObservation":
      return observe(p, payload(name));
    case "EvaluateGoal":
      return evaluate(p, payload(name).periodKey);
    case "CloseProject": {
      payload(name);
      return evaluate(p, "once", true);
    }
    case "EscalateIssue": {
      const data = payload(name);
      return coordinate(p, data.issueId, data.reason, data.target);
    }
    case "ResolveIssue": {
      const data = payload(name);
      return coordinate(p, data.issueId, data.resolution);
    }
    case "RecordFeedback":
    case "ReportBlocker": {
      const data = payload(name);
      const a = await current(p, data.assignmentId, data.round);
      requireThat(a.actor_id === p.actor, "FORBIDDEN", 403);
      if ("message" in data) {
        p.emit("FeedbackRecorded", data);
        return { assignmentId: a.id };
      }
      return { issueId: await p.openIssue(data.reason, a.id) };
    }
    case "WithdrawAssignment": {
      await p.authorize("owner", "pm");
      const data = payload(name);
      const row = await p.db.query(
        "SELECT work_id FROM assignment WHERE project_id=$1 AND id=$2 AND round=$3",
        [p.id, data.assignmentId, data.round],
      );
      requireThat(row.rowCount, "STALE_ASSIGNMENT");
      await revoke(p, data.assignmentId, data.reason);
      await p.db.query("UPDATE work SET held=true WHERE id=$1", [row.rows[0].work_id]);
      await p.decision("withdraw", data.assignmentId, "revoked", data.reason);
      return { workId: row.rows[0].work_id };
    }
    case "DelegateWork": {
      await p.authorize("owner", "pm");
      const data = payload(name);
      const row = await p.db.query(
        "UPDATE work SET held=false WHERE project_id=$1 AND id=$2 AND status='planned'",
        [p.id, data.workId],
      );
      requireThat(row.rowCount, "WORK_NOT_PLANNED");
      await p.decision("delegate", data.workId, data.actor, data.reason);
      await advance(p, data);
      return { workId: data.workId };
    }
    case "ReassignWork": {
      await p.authorize("owner", "pm");
      const data = payload(name);
      const a = (
        await p.db.query("SELECT * FROM assignment WHERE project_id=$1 AND id=$2 AND round=$3", [
          p.id,
          data.assignmentId,
          data.round,
        ])
      ).rows[0];
      requireThat(a, "STALE_ASSIGNMENT");
      if (a.status === "revoked") {
        const pending = await p.db.query(
          `SELECT w.id FROM work w WHERE w.id=$1 AND w.status='planned'
          AND NOT EXISTS (SELECT 1 FROM assignment WHERE work_id=w.id AND round>$2)`,
          [a.work_id, a.round],
        );
        requireThat(pending.rowCount, "STALE_ASSIGNMENT");
      } else await revoke(p, a.id, data.reason);
      await p.db.query("UPDATE work SET held=false WHERE id=$1", [a.work_id]);
      await p.decision("reassign", a.id, data.actor, data.reason);
      await advance(p, { workId: a.work_id, actor: data.actor });
      return { workId: a.work_id };
    }
    case "RequestPlan": {
      await p.authorize("owner", "pm");
      const data = payload(name);
      requireThat(await p.binding(data.pm, ["owner", "pm"]), "INVALID_PLANNER");
      const goal = (
        await p.db.query("SELECT objective,kind,due_at FROM goal WHERE project_id=$1 AND active", [p.id])
      ).rows[0];
      const activePlan = await p.db.query(
        "SELECT specification FROM plan_version WHERE id=$1 AND project_id=$2",
        [p.row.active_plan_id, p.id],
      );
      const progress = await p.db.query(
        `SELECT w.work_key,w.status,a.id AS assignment_id,a.round,a.actor_id,a.status AS assignment_status,
          coalesce((SELECT jsonb_agg(jsonb_build_object('slot',i.slot_key,'revisionId',i.revision_id,
            'acceptanceId',i.acceptance_id,'evidenceId',i.evidence_id) ORDER BY i.slot_key)
            FROM input_binding i WHERE i.assignment_id=a.id),'[]') AS inputs
        FROM work w JOIN plan_work n ON n.work_id=w.id LEFT JOIN assignment a ON a.work_id=w.id
        AND a.status NOT IN ('revoked','closed') WHERE n.plan_version_id=$1 ORDER BY w.work_key`,
        [p.row.active_plan_id],
      );
      const priorDecisions = await p.db.query(
        `SELECT id,kind,subject_id,verdict,decided_at FROM decision WHERE project_id=$1
          ORDER BY decided_at DESC,id LIMIT 100`,
        [p.id],
      );
      const executionId = await p.queue("plan", data.pm, {
        instruction: data.instruction,
        goal,
        basePlanId: p.row.active_plan_id,
        activePlan: activePlan.rows[0]?.specification,
        progress: progress.rows,
        recentDecisions: priorDecisions.rows,
      });
      requireThat(executionId, "RUNTIME_UNAVAILABLE");
      return { executionId };
    }
  }
  await p.authorize("owner");
  switch (name) {
    case "JoinProgram":
      return join(p, payload(name));
    case "CoordinateProjects":
      return coordinateProjects(p, payload(name));
    case "ApplyCoordination":
      return apply(p, payload(name));
    case "DefinePeriod":
      return period(p, payload(name));
    case "RecordContribution":
      return contribute(p, payload(name));
    case "RecordReservation":
      return reserve(p, payload(name));
    case "SettleReservation":
      return settle(p, payload(name));
    case "BindRole": {
      const result = await p.bind(payload(name));
      await advance(p);
      return result;
    }
    case "RevokeRole": {
      const { bindingId } = payload(name);
      const revoked = await p.db.query(
        `UPDATE role_binding SET revoked_at=now() WHERE project_id=$1 AND id=$2
        AND role<>'owner' AND revoked_at IS NULL RETURNING actor_id`,
        [p.id, bindingId],
      );
      requireThat(revoked.rowCount, "INVALID_BINDING");
      const active = await p.db.query(
        `SELECT id FROM assignment WHERE role_binding_id=$1 AND status NOT IN ('closed','revoked')`,
        [bindingId],
      );
      for (const row of active.rows) {
        await revoke(p, row.id, "Role revoked");
        await p.openIssue("role_revoked", row.id);
      }
      p.emit("RoleBindingChanged", { bindingId });
      await advance(p);
      return { bindingId };
    }
    case "SetRuntimeBinding": {
      const { actor, adapter, agentRef } = payload(name);
      requireThat(await p.binding(actor, ["owner", "pm", "worker", "reviewer"]), "INVALID_RUNTIME_ACTOR");
      await p.db.query(
        "UPDATE runtime_binding SET retired_at=now() WHERE project_id=$1 AND actor_id=$2 AND retired_at IS NULL",
        [p.id, actor],
      );
      const runtime = await p.db.query(
        "INSERT INTO runtime_binding(project_id,actor_id,adapter,agent_ref) VALUES($1,$2,$3,$4) RETURNING id",
        [p.id, actor, adapter, agentRef],
      );
      const bindingId = runtime.rows[0].id;
      p.emit("RuntimeChanged", { bindingId, actor, adapter });
      return { bindingId };
    }
    case "ReviseGoal": {
      const data = payload(name);
      const goalId = await p.addGoal(data.goal);
      await p.decision("goal_change", goalId, "approved", data.reason);
      p.emit("GoalRevised", { goalId });
      return { goalId };
    }
    case "PauseProject":
    case "ResumeProject":
    case "TerminateProject": {
      const data = payload(name);
      const status = name === "ResumeProject" ? "active" : name === "PauseProject" ? "paused" : "terminated";
      if (status === "active") requireThat(p.row.status === "paused", "INVALID_STATE");
      if (status === "paused") requireThat(p.row.status === "active", "INVALID_STATE");
      if (status === "terminated") {
        const active = await p.db.query(
          "SELECT id FROM assignment WHERE project_id=$1 AND status NOT IN ('revoked','closed')",
          [p.id],
        );
        for (const a of active.rows) await revoke(p, a.id, "Project terminated");
        await p.db.query("UPDATE work SET status='cancelled' WHERE project_id=$1 AND status<>'fulfilled'", [
          p.id,
        ]);
      }
      await p.db.query("UPDATE project SET status=$2 WHERE id=$1", [p.id, status]);
      p.row.status = status;
      p.emit(
        status === "active" ? "ProjectResumed" : status === "paused" ? "ProjectPaused" : "ProjectTerminated",
        data,
      );
      await advance(p);
      return { status };
    }
    default:
      throw new Refusal("UNKNOWN_COMMAND", 422);
  }
}

export async function execute(pool: pg.Pool, identity: Identity, input: unknown) {
  const cmd = envelope.parse(input);
  requireThat(Object.hasOwn(commands, cmd.commandName), "UNKNOWN_COMMAND", 422);
  requireThat(
    Boolean(identity.system) === ["ReceiveResult", "CheckDue"].includes(cmd.commandName),
    "INVALID_SOURCE",
    403,
  );
  const hash = digest({ identity, cmd });
  return transaction(pool, async (db) => {
    await db.query("SELECT pg_advisory_xact_lock(hashtextextended($1,1))", [cmd.commandId]);
    const receipt = (await db.query("SELECT * FROM command_receipt WHERE command_id=$1", [cmd.commandId]))
      .rows[0];
    if (receipt) {
      requireThat(receipt.digest === hash, "COMMAND_CONFLICT");
      await loadProject(db, receipt.project_id, identity, false);
      return receipt.result;
    }
    let p: Project;
    let result: object;
    if (cmd.commandName === "CreateProject") {
      p = await create(db, identity, commands.CreateProject.parse(cmd.payload));
      result = {};
    } else {
      requireThat(cmd.projectId, "PROJECT_REQUIRED", 422);
      p = await loadProject(db, cmd.projectId, identity);
      if (!identity.system) requireThat(cmd.expectedRevision === p.row.rev, "STALE_REVISION");
      result = await handle(p, cmd);
    }
    const rev = p.row.rev + 1;
    await db.query("UPDATE project SET rev=$2 WHERE id=$1", [p.id, rev]);
    for (const [ordinal, event] of p.events.entries()) {
      await db.query(
        `INSERT INTO domain_event(project_id,rev,ordinal,command_id,actor_id,event_type,detail)
        VALUES($1,$2,$3,$4,$5,$6,$7)`,
        [p.id, rev, ordinal, cmd.commandId, p.actor, event.type, event.detail],
      );
    }
    const response = { ...result, commandId: cmd.commandId, projectId: p.id, revision: rev };
    await db.query(
      "INSERT INTO command_receipt(command_id,project_id,actor_id,digest,result) VALUES($1,$2,$3,$4,$5)",
      [cmd.commandId, p.id, p.actor, hash, response],
    );
    return response;
  });
}
