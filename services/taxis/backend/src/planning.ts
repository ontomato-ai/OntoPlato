import {
  commands,
  digest,
  requireThat,
  validatePlan,
  type Plan,
  type CandidatePlan,
  type Payload,
} from "./contracts.js";
import { qualified, roster, staff } from "./staffing.js";
import { verifyTarget } from "./resources.js";
import { advance, revoke } from "./dispatch.js";
import type { Project } from "./project.js";

async function editDraft(p: Project, data: Extract<Payload<"SavePlanDraft">, { edit: unknown }>) {
  const row = (
    await p.db.query(
      `SELECT specification FROM plan_version WHERE project_id=$1 AND id=$2
    AND draft_revision=$3 AND status='draft'`,
      [p.id, data.draftId, data.draftRevision],
    )
  ).rows[0];
  requireThat(row, "STALE_DRAFT");
  const plan: CandidatePlan = row.specification;
  const edit = data.edit;
  if (edit.kind === "addTask") {
    requireThat(!plan.tasks.some((t) => t.key === edit.task.key), "DUPLICATE_WORK_KEY", 422);
    plan.tasks.push(edit.task);
  } else {
    const target = plan.tasks.find((t) => t.key === edit.key);
    requireThat(target, "UNKNOWN_WORK", 422);
    if (edit.kind === "changeAssignee") target.assignee = edit.actor;
    else {
      const slot = edit.kind === "removeInput" ? edit.slot : edit.input.slot;
      target.inputs = target.inputs.filter((i) => i.slot !== slot);
      if (edit.kind === "setInput") target.inputs.push(edit.input);
    }
  }
  const parsed = commands.SavePlanDraft.parse({ plan });
  requireThat("plan" in parsed, "INVALID_PLAN", 422);
  return parsed.plan;
}

export async function saveDraft(p: Project, data: Payload<"SavePlanDraft">) {
  await p.authorize("owner", "pm");
  const { draftId, draftRevision } = data;
  const plan = await staff(p, "plan" in data ? data.plan : await editDraft(p, data));
  const hash = digest(plan);
  const result = draftId
    ? await p.db.query(
        `UPDATE plan_version SET draft_revision=draft_revision+1,specification=$1,content_digest=$2,
      base_revision=$3 WHERE id=$4 AND draft_revision=$5 AND status='draft' AND project_id=$6 AND base_plan_id IS NOT DISTINCT FROM $7
      RETURNING id,draft_revision`,
        [plan, hash, p.row.rev, draftId, draftRevision, p.id, p.row.active_plan_id],
      )
    : await p.db.query(
        `INSERT INTO plan_version(project_id,plan_no,base_plan_id,base_revision,specification,content_digest,proposer_id)
      SELECT $1,coalesce(max(plan_no),0)+1,$2,$3,$4,$5,$6 FROM plan_version WHERE project_id=$1 RETURNING id,draft_revision`,
        [p.id, p.row.active_plan_id, p.row.rev, plan, hash, p.actor],
      );
  const saved = result.rows[0];
  requireThat(saved, "STALE_DRAFT");
  p.emit("PlanDraftSaved", { planId: saved.id });
  return { draftId: saved.id, draftRevision: saved.draft_revision, contentDigest: hash };
}

async function checkDiff(p: Project, plan: Plan) {
  validatePlan(plan);
  const existing = await p.db.query(
    `SELECT n.id,n.work_id,w.work_key,c.digest,s.id AS assignment_id
     FROM plan_work n JOIN work w ON n.work_id=w.id JOIN work_contract c ON n.contract_id=c.id
     LEFT JOIN assignment s ON s.work_id=w.id AND s.status NOT IN ('revoked','closed')
     WHERE n.plan_version_id=$1`,
    [p.row.active_plan_id],
  );
  const changes = new Map(plan.changes.map((row) => [row.key, row]));
  const next = new Map(plan.tasks.map((t) => [t.key, t]));
  for (const old of existing.rows) {
    const change = changes.get(old.work_key);
    const proposed = next.get(old.work_key);
    requireThat(change, "MISSING_DISPOSITION", 422, old.work_key);
    requireThat((change.action === "withdraw") === !proposed, "INVALID_DISPOSITION", 422, old.work_key);
    if (change.action === "inherit")
      requireThat(old.digest === digest(proposed), "CONTRACT_CHANGED", 422, old.work_key);
  }
  requireThat(existing.rows.length === changes.size, "UNKNOWN_DISPOSITION", 422);
  // Replacing an upstream work invalidates inherited consumers, even if their local text matches.
  const members = await roster(p);
  for (const t of plan.tasks) {
    if (changes.get(t.key)?.action === "inherit") {
      requireThat(
        t.inputs.every((i) => !i.from || changes.get(i.from)?.action === "inherit"),
        "UPSTREAM_CHANGED",
        422,
        t.key,
      );
    }
    requireThat(
      qualified(
        members.find((m) => m.actor === t.assignee),
        t,
      ),
      "UNKNOWN_ASSIGNEE",
      422,
      t.key,
    );
    if (p.profiles && t.execution && "adapter" in t.execution && changes.get(t.key)?.action !== "inherit")
      await verifyTarget(p.db, p.profiles, t.execution, p.id, t.assignee, t);
    requireThat(await p.binding(t.reviewer, ["owner", "pm", "reviewer"]), "UNKNOWN_REVIEWER", 422, t.key);
  }
  return existing.rows;
}

export async function propose(p: Project, data: Payload<"ProposePlan">) {
  await p.authorize("pm", "owner");
  const row = (
    await p.db.query(
      `SELECT * FROM plan_version WHERE project_id=$1 AND id=$2
       AND draft_revision=$3 AND status='draft'`,
      [p.id, data.draftId, data.draftRevision],
    )
  ).rows[0];
  requireThat(row && row.base_plan_id === p.row.active_plan_id, "STALE_DRAFT");
  await checkDiff(p, row.specification);
  await p.db.query("UPDATE plan_version SET status='proposed',base_revision=$2 WHERE id=$1", [
    row.id,
    p.row.rev + 1,
  ]);
  p.emit("PlanProposed", { planId: row.id });
  return { planId: row.id, contentDigest: row.content_digest };
}

export async function decidePlan(p: Project, data: Payload<"ApprovePlan">, rejection?: string) {
  await p.authorize("owner");
  return activatePlan(p, data, undefined, rejection);
}

export async function activatePlan(
  p: Project,
  data: Payload<"ApprovePlan">,
  delegatedBy?: string,
  rejection?: string,
) {
  const row = (
    await p.db.query(`SELECT * FROM plan_version WHERE id=$1 AND project_id=$2 AND status='proposed'`, [
      data.planId,
      p.id,
    ])
  ).rows[0];
  requireThat(row && row.content_digest === data.contentDigest, "STALE_CANDIDATE");
  if (rejection) {
    await p.decision("plan", row.id, "rejected", rejection);
    await p.db.query("UPDATE plan_version SET status='rejected' WHERE id=$1", [row.id]);
    p.emit("PlanRejected", { planId: row.id });
    return { planId: row.id };
  }
  requireThat(
    row.base_plan_id === p.row.active_plan_id && row.base_revision === p.row.rev + (delegatedBy ? 1 : 0),
    "STALE_PLAN",
  );
  const plan: Plan = row.specification;
  const prior = await checkDiff(p, plan);
  const decisionId = await p.decision(
    "plan",
    row.id,
    "approved",
    delegatedBy ? "Delegated by policy " + delegatedBy : "Plan confirmed",
  );
  const ids = new Map<string, string>();
  const changes = new Map(plan.changes.map((c) => [c.key, c]));
  for (const t of plan.tasks) {
    const existing = prior.find((o) => o.work_key === t.key);
    const work = await p.db.query(
      `INSERT INTO work(project_id,work_key) VALUES($1,$2)
      ON CONFLICT(project_id,work_key) DO UPDATE SET work_key=excluded.work_key RETURNING id,status`,
      [p.id, t.key],
    );
    const workId = work.rows[0].id;
    requireThat(existing || work.rows[0].status === "planned", "WORK_KEY_RETIRED", 422, t.key);
    const contract = await p.db.query(
      `INSERT INTO work_contract(work_id,spec,digest) VALUES($1,$2,$3)
      ON CONFLICT(work_id,digest) DO UPDATE SET digest=excluded.digest RETURNING id`,
      [workId, t, digest(t)],
    );
    const contractId = contract.rows[0].id;
    await p.db.query(
      `INSERT INTO contract_item(contract_id,direction,item_key,purpose)
       SELECT $1::uuid,'input',entry->>'slot',entry->>'purpose' FROM jsonb_array_elements($2::jsonb) entry
       UNION ALL SELECT $1::uuid,'output',unnest($3::text[]),$4::text ON CONFLICT DO NOTHING`,
      [contractId, JSON.stringify(t.inputs), t.outputs, t.purpose],
    );
    const item = await p.db.query(
      `INSERT INTO plan_work(plan_version_id,work_id,contract_id,title,assignee,reviewer)
      VALUES($1,$2,$3,$4,$5,$6) RETURNING id`,
      [row.id, workId, contract.rows[0].id, t.title, t.assignee, t.reviewer],
    );
    ids.set(t.key, item.rows[0].id);
  }
  for (const t of plan.tasks) {
    if (t.parent)
      await p.db.query("UPDATE plan_work SET parent_plan_work_id=$1 WHERE id=$2", [
        ids.get(t.parent),
        ids.get(t.key),
      ]);
    for (const input of t.inputs) {
      await p.db.query(
        `INSERT INTO work_requirement(plan_version_id,consumer_plan_work_id,producer_plan_work_id,
        evidence_key,item_key,input_slot_key,purpose) VALUES($1,$2,$3,$4,$5,$6,$7)`,
        [
          row.id,
          ids.get(t.key),
          input.from ? ids.get(input.from) : null,
          input.evidenceKey,
          input.item,
          input.slot,
          input.purpose,
        ],
      );
    }
  }
  for (const old of prior) {
    const change = changes.get(old.work_key)!;
    await p.db.query(
      `INSERT INTO plan_change_item(plan_version_id,from_plan_work_id,to_plan_work_id,assignment_id,decision_id,disposition,reason)
      VALUES($1,$2,$3,$4,$5,$6,$7)`,
      [row.id, old.id, ids.get(old.work_key), old.assignment_id, decisionId, change.action, change.reason],
    );
    if (change.action === "inherit") continue;
    if (old.assignment_id) await revoke(p, old.assignment_id, change.reason);
    await p.db.query("UPDATE work SET status=$2, held=false WHERE id=$1", [
      old.work_id,
      change.action === "withdraw" ? "cancelled" : "planned",
    ]);
  }
  await p.db.query("UPDATE plan_version SET status='superseded' WHERE id=$1", [p.row.active_plan_id]);
  await p.db.query("UPDATE plan_version SET status='active',effective_at=now() WHERE id=$1", [row.id]);
  await p.db.query("UPDATE project SET active_plan_id=$2,status='active' WHERE id=$1", [p.id, row.id]);
  p.row.active_plan_id = row.id;
  p.row.status = "active";
  p.emit("PlanActivated", { planId: row.id });
  await advance(p);
  return { planId: row.id, decisionId };
}
