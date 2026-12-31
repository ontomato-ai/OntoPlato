import type pg from "pg";
import {
  commands,
  internalCommands,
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
import { advance, effectHolds, revoke } from "./dispatch.js";
import { checkDue, coordinate, evaluate, observe } from "./coordination.js";
import { join, coordinateProjects, apply, reserve, settle, period, contribute } from "./program.js";
import { control, applyPlan, configure, react, reassign, requestPlan, steer, wake } from "./autonomy.js";
import { obsoleteDecision } from "./management.js";
import { consume } from "./triggers.js";
import { requireAssistant, resolveProfile, verifyTarget, type Profiles } from "./resources.js";
import { setProfile } from "./staffing.js";
import { ask, answer } from "./messages.js";
import { requestDraft } from "./drafts.js";

async function receive(p: Project, data: Payload<"ReceiveResult">) {
  requireThat(p.identity.system, "SYSTEM_ONLY", 403);
  const execution = (
    await p.db.query(
      `SELECT e.*,b.actor_id,b.adapter,b.agent_ref,b.retired_at,a.round,a.status AS assignment_status,
      EXISTS(SELECT 1 FROM issue WHERE effect_execution_id=e.id AND effect_outcome IS NOT NULL) AS reconciled,
      EXISTS(SELECT 1 FROM work_message WHERE in_reply_to=(e.context->>'messageId')::uuid) AS answered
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
  const settings = execution.context.policyId ? await control(p) : undefined;
  const outdated =
    (r.kind === "plan" || r.kind === "steer") && (await obsoleteDecision(p, execution.context));
  const stale =
    (execution.context.policyId && settings?.policy_id !== execution.context.policyId) ||
    (r.kind === "message" && execution.answered) ||
    execution.retired_at ||
    execution.reconciled ||
    execution.status === "cancelled" ||
    ["closed", "revoked"].includes(execution.assignment_status) ||
    ["closed", "terminated"].includes(p.row.status) ||
    outdated;
  if (
    outdated &&
    settings &&
    settings.policy_id === execution.context.policyId &&
    !execution.retired_at &&
    execution.status !== "cancelled"
  ) {
    p.emit("DecisionOutdated", { executionId: execution.id, policyId: settings.policy_id });
  }
  const disposition = stale ? "historical" : "applied";
  if (stale && r.kind === "work" && execution.status !== "cancelled" && !execution.reconciled) {
    await p.verifyEffect(execution.assignment_id, execution.id);
  }
  const worker = new Project(
    p.db,
    p.row,
    { actor: execution.actor_id, domain: p.identity.domain },
    p.profiles,
  );
  let result: object = {};
  if (!stale) {
    requireThat(
      p.row.status === "active" || (r.kind === "plan" && p.row.status === "planning"),
      "PROJECT_NOT_ACTIVE",
    );
    // A grant may be withdrawn while a remote submission or poll is in flight.
    if (r.kind === "draft" && p.profiles)
      await requireAssistant(worker, { adapter: execution.adapter, agentRef: execution.agent_ref });
    else if (p.profiles)
      await resolveProfile(
        p.db,
        p.profiles,
        { adapter: execution.adapter, agentRef: execution.agent_ref },
        p.id,
        execution.actor_id,
        true,
      );
    if (settings) await worker.authorize("pm");
    if (r.kind === "plan") {
      result = await applyPlan(worker, { plan: r.plan }, settings);
    } else if (r.kind === "steer") {
      requireThat(settings, "AUTONOMY_DISABLED");
      result = await steer(worker, r, execution.id, settings);
    } else if (r.kind === "message") {
      requireThat(r.messageId === execution.context.messageId, "WRONG_MESSAGE");
      result = await answer(worker, r);
    } else if (r.kind === "work") {
      await p.db.query(
        `UPDATE issue SET status='closed', resolution='Original result received'
         WHERE effect_execution_id=$1 AND status='open'`,
        [execution.id],
      );
      const ref = { assignmentId: execution.assignment_id, round: execution.round };
      if (execution.assignment_status === "issued") await acknowledge(worker, ref, true);
      if ("ask" in r) result = await ask(worker, { ...ref, ...r.ask }, execution.id);
      else if ("blocker" in r)
        result = { issueId: await worker.openIssue(r.blocker, ref.assignmentId, execution.id) };
      else if ("outputs" in r) {
        const delivered = [];
        for (const output of r.outputs) delivered.push(await submit(worker, { ...ref, ...output }, true));
        result = { delivered };
      } else result = await submit(worker, { ...ref, ...r }, true);
    } else if (r.kind === "draft") {
      // A private suggestion is only stored on the execution, never applied as work.
      const a = await current(worker, execution.assignment_id, execution.round);
      requireThat(
        a.actor_id === worker.actor && ["acknowledged", "in_progress"].includes(a.status),
        "STALE_ASSIGNMENT",
      );
      result = { draftId: execution.id };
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
  if (name === "ConsumeTrigger") return consume(p, payload(name));
  if (name === "WakePM") return wake(p);
  if (name === "CheckDue") return checkDue(p, payload(name).timerId);
  if (name === "ResolveIssue" && p.row.status === "terminated") {
    const data = payload(name);
    requireThat(data.effect, "PROJECT_ENDED");
    return coordinate(p, data);
  }
  requireThat(!["closed", "terminated"].includes(p.row.status), "PROJECT_ENDED");
  if (p.row.status === "paused") {
    requireThat(
      [
        "SetAutonomy",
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
    case "AskMember":
      return ask(p, payload(name));
    case "ReplyMessage":
      return answer(p, payload(name));
    case "SetMemberProfile": {
      const saved = await setProfile(p, payload(name));
      await advance(p);
      return saved;
    }
    case "SetAutonomy":
      return configure(p, payload(name));
    case "RetryExecution": {
      await p.authorize("owner");
      const data = payload(name);
      const old = (
        await p.db.query(
          `SELECT e.*,r.actor_id,r.adapter,r.agent_ref,a.work_id,a.round FROM execution e JOIN runtime_binding r ON r.id=e.runtime_id
        LEFT JOIN assignment a ON a.id=e.assignment_id
        WHERE e.id=$1 AND e.project_id=$2 AND e.kind<>'draft' AND e.status IN ('failed','unknown') AND r.retired_at IS NULL
        AND (e.assignment_id IS NULL OR (a.status NOT IN ('revoked','closed') AND (e.kind<>'work' OR a.status<>'submitted')))
        FOR UPDATE OF e`,
          [data.executionId, p.id],
        )
      ).rows[0];
      requireThat(old, "INVALID_EXECUTION");
      if (old.kind === "work") {
        await current(p, old.assignment_id, old.round);
        if (p.profiles)
          await resolveProfile(
            p.db,
            p.profiles,
            { adapter: old.adapter, agentRef: old.agent_ref },
            p.id,
            old.actor_id,
            true,
          );
        const holds = await effectHolds(p);
        const hold = holds(old.work_id, old.context.contract.effectKey ?? old.context.contract.key);
        if (hold) {
          requireThat(
            hold.effect_outcome !== "occurred" && hold.execution_id === old.id,
            "VERIFY_EXTERNAL_EFFECT",
          );
          if (!hold.effect_outcome && (!old.external_ref || old.status === "failed")) {
            // Preserve the existing owner confirmation path for unmarked work.
            requireThat(!hold.explicit && data.confirmedNoEffect, "VERIFY_EXTERNAL_EFFECT");
            await p.db.query(
              "UPDATE issue SET status='closed',resolution=$2 WHERE effect_execution_id=$1 AND status='open'",
              [old.id, data.reason],
            );
          }
        }
      }
      if (old.context.policyId)
        requireThat((await control(p))?.policy_id === old.context.policyId, "POLICY_CHANGED");
      let executionId = old.id;
      if (old.status === "failed") {
        requireThat(data.confirmedNoEffect, "VERIFY_EXTERNAL_EFFECT");
        await p.db.query("UPDATE execution SET status='cancelled' WHERE id=$1", [old.id]);
        executionId = await p.queue(old.kind, old.actor_id, old.context, old.assignment_id);
      } else {
        requireThat(old.external_ref || data.confirmedNoEffect, "VERIFY_EXTERNAL_EFFECT");
        await p.db.query(
          "UPDATE execution SET status=CASE WHEN external_ref IS NULL THEN 'queued' ELSE 'running' END WHERE id=$1",
          [old.id],
        );
        await p.db.query(
          "UPDATE outbox SET status='pending',next_attempt_at=now(),attempts=0,last_error=NULL WHERE execution_id=$1",
          [old.id],
        );
      }
      await p.decision("execution", old.id, "retry", data.reason);
      return { executionId };
    }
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
    case "RequestDraft":
      return requestDraft(p, payload(name));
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
    case "EscalateIssue":
    case "ResolveIssue":
      return coordinate(p, payload(name));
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
      const role = await p.authorize("owner", "pm");
      if (role.role !== "owner" && (await control(p))) throw new Refusal("OWNER_REQUIRED", 403);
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
      const role = await p.authorize("owner", "pm");
      if (role.role !== "owner" && (await control(p))) throw new Refusal("OWNER_REQUIRED", 403);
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
    case "ReassignWork":
      return reassign(p, payload(name));
    case "RequestPlan":
      return requestPlan(p, payload(name));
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
      const binding = payload(name);
      const { actor } = binding;
      requireThat(await p.binding(actor, ["owner", "pm", "worker", "reviewer"]), "INVALID_RUNTIME_ACTOR");
      if ("adapter" in binding) {
        if (p.profiles) await verifyTarget(p.db, p.profiles, binding, p.id, actor);
        const current = await p.db.query(
          `SELECT id FROM runtime_binding WHERE project_id=$1 AND actor_id=$2 AND adapter=$3
            AND agent_ref=$4 AND assignment_id IS NULL AND retired_at IS NULL`,
          [p.id, actor, binding.adapter, binding.agentRef],
        );
        if (current.rowCount) return { bindingId: current.rows[0].id };
      }
      await p.db.query(
        "UPDATE runtime_binding SET retired_at=now() WHERE project_id=$1 AND actor_id=$2 AND retired_at IS NULL AND assignment_id IS NULL",
        [p.id, actor],
      );
      if ("mode" in binding) {
        p.emit("RuntimeChanged", { bindingId: null, actor, mode: "manual" });
        return { bindingId: null };
      }
      const { adapter, agentRef } = binding;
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
      const receipt: Record<string, unknown> = { status };
      if (status === "paused") {
        const active = await p.db.query(
          "SELECT count(*)::int AS count FROM assignment WHERE project_id=$1 AND status NOT IN ('revoked','closed')",
          [p.id],
        );
        const executions = await p.db.query(
          `SELECT count(*)::int AS count FROM execution WHERE project_id=$1 AND kind<>'draft'
           AND status IN ('queued','running','waiting_input','unknown')`,
          [p.id],
        );
        receipt.activeAssignments = active.rows[0].count;
        receipt.continuingExecutions = executions.rows[0].count;
      }
      if (status === "active") {
        const planned = await p.db.query(
          "SELECT count(*)::int AS count FROM work WHERE project_id=$1 AND status='planned'",
          [p.id],
        );
        receipt.resumePendingWork = planned.rows[0].count;
      }
      if (status === "terminated") {
        const active = await p.db.query(
          "SELECT id FROM assignment WHERE project_id=$1 AND status NOT IN ('revoked','closed')",
          [p.id],
        );
        const completed = await p.db.query(
          "SELECT count(*)::int AS count FROM work WHERE project_id=$1 AND status='fulfilled'",
          [p.id],
        );
        let cancellationRequests = 0;
        let verificationIssues = 0;
        for (const a of active.rows) {
          const revoked = await revoke(p, a.id, "Project terminated");
          cancellationRequests += revoked.cancellationRequests;
          verificationIssues += revoked.verificationIssues;
        }
        const cancelled = await p.db.query(
          "UPDATE work SET status='cancelled' WHERE project_id=$1 AND status NOT IN ('fulfilled','cancelled')",
          [p.id],
        );
        receipt.revokedAssignments = active.rowCount ?? 0;
        receipt.cancelledWork = cancelled.rowCount ?? 0;
        receipt.completedWork = completed.rows[0].count;
        receipt.cancellationRequests = cancellationRequests;
        receipt.verificationIssues = verificationIssues;
      }
      await p.db.query("UPDATE project SET status=$2 WHERE id=$1", [p.id, status]);
      p.row.status = status;
      p.emit(
        status === "active" ? "ProjectResumed" : status === "paused" ? "ProjectPaused" : "ProjectTerminated",
        data,
      );
      await advance(p);
      return receipt;
    }
    default:
      throw new Refusal("UNKNOWN_COMMAND", 422);
  }
}

export async function execute(pool: pg.Pool, identity: Identity, input: unknown, profiles?: Profiles) {
  const cmd = envelope.parse(input);
  requireThat(Object.hasOwn(commands, cmd.commandName), "UNKNOWN_COMMAND", 422);
  requireThat(Boolean(identity.system) === internalCommands.has(cmd.commandName), "INVALID_SOURCE", 403);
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
      p = await loadProject(db, cmd.projectId, identity, true, profiles);
      if (!identity.system) requireThat(cmd.expectedRevision === p.row.rev, "STALE_REVISION");
      result = await handle(p, cmd);
    }
    await react(p);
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
