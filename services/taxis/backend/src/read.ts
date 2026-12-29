import type pg from "pg";
import { zodToJsonSchema } from "zod-to-json-schema";
import { roster } from "./staffing.js";
import { internalCommands, results, commands, requireThat, type Identity } from "./contracts.js";
import { transaction } from "./database.js";
import { loadProject } from "./project.js";

const links = [
  ["graph_edge", "producer_plan_work_id", "graph", "使用上游成果"],
  ["graph_edge", "consumer_plan_work_id", "graph", "约束下游工作"],
  ["review", "assignment_id", "assignment", "验收委派"],
  ["message", "assignment_id", "assignment", "沟通委派"],
  ["member_profile", "project_id", "project", "参与项目"],
  ["graph", "plan_version_id", "plan_version", "属于计划版本"],
  ["graph", "work_id", "work", "描述工作"],
  ["platform_event", "project_id", "project", "归属项目"],
  ["platform_event", "evidence_id", "evidence", "登记事实"],
  ["project", "program_id", "program", "归属项目群"],
  ["goal_control", "id", "goal", "目标判据"],
  ["goal_period", "goal_id", "goal", "履行目标"],
  ["goal_contribution", "goal_id", "goal", "贡献目标"],
  ["role_binding", "project_id", "project", "任职于"],
  ["assignment", "role_binding_id", "role_binding", "委托任职人"],
  ["plan_work", "contract_id", "work_contract", "约定工作契约"],
  ["work_contract", "work_id", "work", "约定工作"],
  ["contract_item", "contract_id", "work_contract", "属于契约"],
  ["resource_reservation", "assignment_id", "assignment", "支持委派"],
  ["resource_reservation", "resource_ref_id", "external_ref", "占用资源"],
  ["coordination_item", "decision_id", "decision", "落实裁决"],
  ["coordination_item", "project_id", "project", "协调项目"],
  ["goal", "project_id", "project", "属于项目"],
  ["project_member", "project_id", "project", "参与项目"],
  ["plan_version", "project_id", "project", "安排项目"],
  ["work", "project_id", "project", "归属项目"],
  ["plan_work", "work_id", "work", "安排工作"],
  ["plan_work", "plan_version_id", "plan_version", "属于计划版本"],
  ["plan_work", "parent_plan_work_id", "plan_work", "隶属父项"],
  ["work_requirement", "consumer_plan_work_id", "plan_work", "约束下游工作"],
  ["work_requirement", "producer_plan_work_id", "plan_work", "要求上游工作"],
  ["assignment", "origin_plan_work_id", "plan_work", "履行计划项"],
  ["assignment", "work_id", "work", "履行工作"],
  ["execution", "assignment_id", "assignment", "执行委派"],
  ["deliverable_revision", "assignment_id", "assignment", "履行交付"],
  ["acceptance", "revision_id", "deliverable_revision", "核验成果"],
  ["acceptance", "id", "decision", "对应决定"],
  ["input_binding", "assignment_id", "assignment", "供给委派"],
  ["input_binding", "requirement_id", "work_requirement", "满足前置"],
  ["input_binding", "revision_id", "deliverable_revision", "使用版本"],
  ["input_binding", "acceptance_id", "acceptance", "依据验收"],
  ["input_binding", "evidence_id", "evidence", "使用证据"],
  ["evidence_binding", "decision_id", "decision", "支持决定"],
  ["evidence_binding", "evidence_id", "evidence", "引用证据"],
  ["plan_change_item", "from_plan_work_id", "plan_work", "调整原计划项"],
  ["plan_change_item", "to_plan_work_id", "plan_work", "采用新计划项"],
  ["plan_change_item", "decision_id", "decision", "依据变更决定"],
  ["issue", "assignment_id", "assignment", "涉及委派"],
  ["effect_review", "id", "issue", "核实事项"],
  ["effect_review", "execution_id", "execution", "核实执行"],
  ["effect_decision", "id", "issue", "已核实事项"],
  ["effect_decision", "execution_id", "execution", "原执行记录"],
  ["escalation", "issue_id", "issue", "升级问题"],
  ["goal_evaluation", "goal_id", "goal", "评估目标"],
  ["goal_evaluation", "decision_id", "decision", "依据核验决定"],
] as const;
const view = (table: string) => "taxis_" + table + "_v1";

export async function catalogue(pool: pg.Pool) {
  const columns = await pool.query<{
    table_name: string;
    column_name: string;
    data_type: string;
  }>(`SELECT table_name,column_name,data_type
    FROM information_schema.columns WHERE table_schema=current_schema() AND table_name ~ '^taxis_[a-z_]+_v1$'
    ORDER BY table_name,ordinal_position`);
  const types: Record<string, string> = {
    "character varying": "varchar",
    text: "text",
    integer: "int",
    "timestamp with time zone": "timestamp",
  };
  const classList = Array.from(new Set(columns.rows.map((row) => row.table_name)));
  const classDefs = classList.map((name) => ({
    name,
    showName: name.slice(6, -3).replaceAll("_", " "),
    attrs: columns.rows
      .filter((r) => r.table_name === name)
      .map((r) => ({
        name: r.column_name,
        type: types[r.data_type],
        primaryKey: r.column_name === "id",
        enable: true,
      })),
  }));
  const relationshipDefs = Object.fromEntries(
    links.map(([from, field, to, desc]) => [
      view(from) + "_" + field + "_" + view(to),
      { fromClass: view(from), toClass: view(to), fromField: field, toField: "id", type: "fk", desc },
    ]),
  );
  const operations = Object.entries(commands).filter(([name]) => !internalCommands.has(name));
  const commandSchemas = Object.fromEntries(
    operations.map(([name, schema]) => [name, zodToJsonSchema(schema, { target: "jsonSchema7" })]),
  );
  return {
    schemaVersion: 1,
    classList,
    classDefs,
    relationshipDefs,
    commands: Object.keys(commandSchemas),
    commandSchemas,
    readers: [...Object.keys(readers), "MemberProfiles"],
    adapterProtocol: {
      version: 1,
      kinds: Object.keys(results),
      resultSchemas: Object.fromEntries(
        Object.entries(results).map(([kind, schema]) => [
          kind,
          zodToJsonSchema(schema, { target: "jsonSchema7" }),
        ]),
      ),
      idempotency: "operationKey",
      supports: ["submit", "status"],
      protocols: ["gateway", "hermes", "ontoplato", "praxis"],
    },
    commandPath: "/v1/commands",
    readerPath: "/v1/projects/{projectId}/{reader}",
  };
}

const readers = {
  EffectDecisions: "SELECT * FROM taxis_effect_decision_v1 WHERE project_id=$1 ORDER BY decided_at DESC,id",
  EffectReviews: "SELECT * FROM taxis_effect_review_v1 WHERE project_id=$1 ORDER BY review_due_at,id",
  Autonomy: `SELECT policy_id,policy,remaining,added,risk_at,follow_up_at,expiry_at,review_actor,review_reason,review_condition,wait_count,pending FROM autonomy WHERE project_id=$1`,
  ExecutionQueue: `SELECT e.id,e.kind,e.status,e.assignment_id,r.actor_id,e.external_ref,e.updated_at,
    o.last_error,c.state AS cancellation,c.outcome,
    CASE WHEN e.kind='steer' THEN e.result END AS recommendation
    FROM execution e JOIN runtime_binding r ON r.id=e.runtime_id JOIN outbox o ON o.execution_id=e.id
    LEFT JOIN cancellation c ON c.execution_id=e.id WHERE e.project_id=$1 AND e.kind<>'draft' ORDER BY e.updated_at DESC`,
  Messages: `SELECT m.id,m.assignment_id,m.in_reply_to,m.sender,m.recipient,m.topic,m.body,m.sent_at,
    (m.needs_reply AND a.status NOT IN ('closed','revoked') AND NOT EXISTS
      (SELECT 1 FROM work_message n WHERE n.in_reply_to=m.id)) AS pending
    FROM work_message m JOIN assignment a ON a.id=m.assignment_id WHERE a.project_id=$1
    AND $2 IN (m.sender,m.recipient) ORDER BY m.sent_at`,
  MyDeliverables: `SELECT d.id,d.content_ref,d.content,d.digest,d.item_key,d.revision_no,d.submitted_at
    FROM deliverable_revision d JOIN assignment a ON d.assignment_id=a.id
    WHERE a.project_id=$1 AND d.submitted_by=$2 ORDER BY d.submitted_at DESC`,
  CoordinationItems: `SELECT id,decision_id,instruction,expected_revision,status,resolution FROM coordination_item WHERE project_id=$1`,
  GoalProgress: `SELECT g.id,g.objective,g.kind,g.due_at,g.revision,g.criterion,g.late_policy,g.evidence_key,g.target_quantity,g.unit,e.period_key,e.verdict,e.on_time,e.created_at
    FROM goal g LEFT JOIN LATERAL (SELECT DISTINCT ON (period_key) * FROM goal_evaluation WHERE goal_id=g.id
      ORDER BY period_key,created_at DESC) e ON true WHERE g.project_id=$1 AND g.active`,
  PlanImpact: `SELECT v.id,v.plan_no,v.base_plan_id,v.base_revision,v.draft_revision,v.status,v.content_digest,v.specification,
      coalesce((SELECT jsonb_agg(jsonb_build_object('workKey',w.work_key,'status',w.status,'assignmentId',a.id,
        'round',a.round,'actor',a.actor_id) ORDER BY w.work_key) FROM plan_work n
        JOIN work w ON w.id=n.work_id LEFT JOIN assignment a ON a.work_id=w.id AND a.status NOT IN ('revoked','closed')
        WHERE n.plan_version_id=v.base_plan_id),'[]') AS baseline_work
    FROM plan_version v WHERE v.project_id=$1 ORDER BY plan_no DESC`,
  WorkReadiness: `SELECT w.id AS work_id,w.work_key,w.status,n.id AS plan_work_id,n.title,
      CASE WHEN w.held THEN 'unsatisfied' ELSE r.verdict END AS verdict,
      CASE WHEN w.held THEN ARRAY['withdrawn'] ELSE r.reasons END AS reasons
    FROM work w JOIN project p ON p.id=w.project_id JOIN plan_work n ON n.work_id=w.id AND n.plan_version_id=p.active_plan_id
    LEFT JOIN readiness r ON r.plan_work_id=n.id WHERE p.id=$1 ORDER BY w.work_key`,
  MyAssignments: `SELECT a.id,a.round,a.status,w.work_key,n.title,a.accept_by,a.due_at,c.spec->'outputs' AS outputs,
    coalesce((SELECT jsonb_agg(jsonb_build_object('slot',i.slot_key,'revisionId',i.revision_id,
        'acceptanceId',i.acceptance_id,'evidenceId',i.evidence_id,'contentRef',d.content_ref,'content',d.content,'digest',d.digest))
       FROM input_binding i LEFT JOIN deliverable_revision d ON d.id=i.revision_id WHERE i.assignment_id=a.id),'[]') AS inputs
    FROM assignment a JOIN role_binding b ON b.id=a.role_binding_id JOIN work w ON w.id=a.work_id
    JOIN plan_work n ON n.id=a.origin_plan_work_id JOIN work_contract c ON c.id=a.contract_id
    WHERE a.project_id=$1 AND a.actor_id=$2 AND a.status NOT IN ('revoked','closed')
      AND b.revoked_at IS NULL AND (b.valid_until IS NULL OR b.valid_until>now())
      AND inputs_valid(a.id) ORDER BY a.issued_at`,
  ReviewQueue: `SELECT d.id,d.item_key,d.revision_no,d.content_ref,d.content,d.digest,d.submitted_by,a.id AS assignment_id,w.work_key,c.spec->>'purpose' AS purpose
    FROM deliverable_revision d JOIN assignment a ON d.assignment_id=a.id JOIN work w ON w.id=a.work_id
    JOIN plan_work n ON a.origin_plan_work_id=n.id JOIN work_contract c ON c.id=a.contract_id
    WHERE a.project_id=$1 AND n.reviewer=$2 AND a.status NOT IN ('revoked','closed') AND inputs_valid(a.id)
      AND NOT EXISTS (SELECT 1 FROM acceptance ac WHERE ac.revision_id=d.id) ORDER BY d.submitted_at`,
  CoordinationQueue: `SELECT id,assignment_id,reason,owner_id,status FROM issue WHERE project_id=$1 AND status='open' ORDER BY created_at`,
  DecisionHistory: `SELECT * FROM taxis_decision_v1 WHERE project_id=$1 ORDER BY decided_at`,
};

export async function read(pool: pg.Pool, identity: Identity, projectId: string, name: string) {
  requireThat(name === "MemberProfiles" || Object.hasOwn(readers, name), "UNKNOWN_READER", 404);
  return transaction(pool, async (db) => {
    await db.query("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY");
    const p = await loadProject(db, projectId, identity, false);
    if (name === "EffectDecisions") await p.authorize("owner");
    if (name === "CoordinationQueue" || name === "CoordinationItems" || name === "EffectReviews")
      await p.authorize("owner", "coordinator", "pm");
    if (["PlanImpact", "Autonomy", "ExecutionQueue", "MemberProfiles"].includes(name))
      await p.authorize("owner", "pm");
    if (name === "ReviewQueue") await p.authorize("owner", "pm", "reviewer");
    const params = ["MyAssignments", "ReviewQueue", "Messages", "MyDeliverables"].includes(name)
      ? [projectId, identity.actor]
      : [projectId];
    const result =
      name === "MemberProfiles"
        ? { rows: await roster(p) }
        : await db.query(readers[name as keyof typeof readers], params);
    return {
      projectId,
      revision: p.row.rev,
      status: p.row.status,
      activePlanId: p.row.active_plan_id,
      rows: result.rows,
    };
  });
}

export async function projects(pool: pg.Pool, actor: string) {
  return (
    await pool.query(
      `SELECT p.* FROM taxis_project_v1 p WHERE EXISTS
    (SELECT 1 FROM taxis_project_member_v1 m WHERE m.project_id=p.id AND m.actor_id=$1)
    ORDER BY p.created_at DESC,p.id`,
      [actor],
    )
  ).rows;
}
