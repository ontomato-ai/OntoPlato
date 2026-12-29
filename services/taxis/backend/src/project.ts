import { requireThat, type Identity, type Payload, type Result, type Task } from "./contracts.js";
import { roster } from "./staffing.js";
import type { Profiles } from "./resources.js";
import type { Db } from "./database.js";

export type ProjectRow = {
  id: string;
  owner_id: string;
  rev: number;
  status: string;
  active_plan_id: string | null;
};
export type Event = { type: string; detail: Record<string, unknown> };
export class Project {
  readonly events: Event[] = [];
  constructor(
    readonly db: Db,
    readonly row: ProjectRow,
    readonly identity: Identity,
    readonly profiles?: Profiles,
  ) {}
  get id() {
    return this.row.id;
  }
  get actor() {
    return this.identity.actor;
  }
  emit(type: string, detail: Record<string, unknown> = {}) {
    this.events.push({ type, detail });
  }
  async binding(actor: string, roles: string[]) {
    const result = await this.db.query<{ id: string; role: string }>(
      `SELECT id,role FROM role_binding
      WHERE project_id=$1 AND actor_id=$2 AND role=ANY($3) AND revoked_at IS NULL
      AND (valid_until IS NULL OR valid_until>clock_timestamp()) ORDER BY role LIMIT 1`,
      [this.id, actor, roles],
    );
    return result.rows[0];
  }
  async authorize(...roles: string[]) {
    const role = await this.binding(this.actor, roles);
    requireThat(role, "FORBIDDEN", 403);
    return role;
  }
  async decision(kind: string, subject: string, verdict: string, reason: string, rule = "1") {
    const res = await this.db.query<{ id: string }>(
      `INSERT INTO decision(project_id,kind,subject_id,verdict,reason,actor_id,rule_version)
      VALUES ($1,$2,$3,$4,$5,$6,$7) RETURNING id`,
      [this.id, kind, subject, verdict, reason, this.actor, rule],
    );
    return res.rows[0]!.id;
  }
  async openIssue(reason: string, assignmentId: string | null = null, resumeExecutionId?: string) {
    return this.recordIssue(reason, assignmentId, { resumeExecutionId });
  }
  async verifyEffect(assignmentId: string, executionId: string) {
    return this.recordIssue("verify_external_effect:" + executionId, assignmentId, {
      effectExecutionId: executionId,
    });
  }
  private async recordIssue(
    reason: string,
    assignmentId: string | null,
    { resumeExecutionId, effectExecutionId }: { resumeExecutionId?: string; effectExecutionId?: string },
  ) {
    const result = await this.db.query(
      `INSERT INTO issue(project_id,assignment_id,reason,owner_id,resume_execution_id,effect_execution_id)
      VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT DO NOTHING RETURNING id`,
      [this.id, assignmentId, reason, this.row.owner_id, resumeExecutionId, effectExecutionId],
    );
    if (result.rowCount) this.emit("IssueOpened", { issueId: result.rows[0].id, assignmentId, reason });
    return result.rows[0]?.id;
  }
  async bind(member: Payload<"BindRole">) {
    await this.db.query(
      `UPDATE role_binding SET revoked_at=now() WHERE project_id=$1 AND actor_id=$2 AND role=$3
        AND revoked_at IS NULL AND valid_until<=now()`,
      [this.id, member.actor, member.role],
    );
    const result = await this.db.query(
      `INSERT INTO role_binding(project_id,actor_id,role,valid_until)
      VALUES($1,$2,$3,$4) RETURNING id`,
      [this.id, member.actor, member.role, member.validUntil],
    );
    this.emit("RoleBindingChanged", { bindingId: result.rows[0].id });
    return { bindingId: result.rows[0].id };
  }
  async addGoal(goal: Payload<"ReviseGoal">["goal"]) {
    await this.db.query("UPDATE goal SET active=false WHERE project_id=$1 AND active", [this.id]);
    const res = await this.db.query(
      `INSERT INTO goal(project_id,objective,kind,evidence_key,due_at,revision,target_quantity,unit,criterion,late_policy)
      SELECT $1,$2,$3,$4,$5,coalesce(max(revision),0)+1,$6,$7,$8,$9 FROM goal WHERE project_id=$1 RETURNING id`,
      [
        this.id,
        goal.objective,
        goal.kind,
        goal.evidenceKey,
        goal.dueAt,
        goal.targetQuantity,
        goal.unit,
        goal.criterion,
        goal.latePolicy,
      ],
    );
    return res.rows[0].id as string;
  }
  async workRuntime(assignmentId: string, actor: string, task: Task) {
    const target = task.execution;
    if (target && "mode" in target) return null;
    if (target) {
      const saved = await this.db.query(
        `INSERT INTO runtime_binding(project_id,actor_id,adapter,agent_ref,assignment_id)
         VALUES ($1,$2,$3,$4,$5) RETURNING id`,
        [this.id, actor, target.adapter, target.agentRef, assignmentId],
      );
      return saved.rows[0].id as string;
    }
    return this.memberRuntime(actor);
  }
  private async memberRuntime(actor: string) {
    const runtime = await this.db.query(
      `SELECT id FROM runtime_binding WHERE project_id=$1 AND actor_id=$2 AND retired_at IS NULL
       AND assignment_id IS NULL`,
      [this.id, actor],
    );
    return runtime.rows[0]?.id as string | undefined;
  }
  async queue(
    kind: Exclude<Result["kind"], "draft">,
    actor: string,
    context: object,
    assignmentId?: string,
    issuedRuntime?: string | null,
  ) {
    let runtimeId = issuedRuntime;
    if (kind !== "work") runtimeId = await this.memberRuntime(actor);
    else if (runtimeId === undefined) {
      // Rework, continuations and retries must not switch to a newly selected member default.
      const previous = (
        await this.db.query(
          `SELECT r.id,r.retired_at FROM execution e JOIN runtime_binding r ON r.id=e.runtime_id
        WHERE e.assignment_id=$1 AND e.project_id=$2 AND r.actor_id=$3 AND e.kind='work' LIMIT 1`,
          [assignmentId, this.id, actor],
        )
      ).rows[0];
      if (previous?.retired_at) {
        await this.openIssue("work_runtime_retired", assignmentId);
        return null;
      }
      runtimeId = previous?.id;
    }
    if (!runtimeId) return null;
    const goal = (
      await this.db.query(
        "SELECT id,objective,kind,due_at,evidence_key,target_quantity,unit,revision,criterion,late_policy FROM goal WHERE project_id=$1 AND active",
        [this.id],
      )
    ).rows[0];
    const members = await roster(this);
    const organization =
      kind === "plan" || kind === "steer"
        ? members
        : members.map(({ actor, roles, skills }) => ({ actor, roles, skills }));
    return this.enqueue(kind, actor, runtimeId, { ...context, goal, organization }, assignmentId);
  }
  async enqueue(
    kind: Result["kind"],
    actor: string,
    runtimeId: string,
    context: object,
    assignmentId?: string,
  ) {
    const operationKey = crypto.randomUUID();
    const result = await this.db.query(
      `INSERT INTO execution(project_id,assignment_id,runtime_id,kind,operation_key,context)
      VALUES($1,$2,$3,$4,$5,$6) RETURNING id`,
      [this.id, assignmentId, runtimeId, kind, operationKey, context],
    );
    const executionId = result.rows[0].id as string;
    await this.db.query("INSERT INTO outbox(execution_id) VALUES($1)", [executionId]);
    this.emit("ExecutionQueued", { executionId, kind, actor });
    return executionId;
  }
}

export const memberRoles = ["owner", "pm", "worker", "reviewer", "observer", "coordinator"];

export async function create(db: Db, identity: Identity, data: Payload<"CreateProject">) {
  const result = await db.query<ProjectRow>(
    "INSERT INTO project(project_key,title,owner_id) VALUES($1,$2,$3) RETURNING *",
    [data.projectKey, data.title, identity.actor],
  );
  const project = new Project(db, result.rows[0]!, identity);
  await db.query("INSERT INTO role_binding(project_id,actor_id,role) VALUES($1,$2,'owner')", [
    project.id,
    identity.actor,
  ]);
  const goalId = await project.addGoal(data.goal);
  project.emit("ProjectCreated", { goalId });
  for (const member of data.members) await project.bind(member);
  return project;
}

export async function loadProject(db: Db, id: string, identity: Identity, lock = true, profiles?: Profiles) {
  const res = await db.query<ProjectRow>("SELECT * FROM project WHERE id=$1" + (lock ? " FOR UPDATE" : ""), [
    id,
  ]);
  const row = res.rows[0];
  requireThat(row, "PROJECT_NOT_FOUND", 404);
  const p = new Project(db, row, identity, profiles);
  if (!identity.system) await p.authorize(...memberRoles);
  return p;
}
