import crypto from "node:crypto";
import "dotenv/config";
import pg from "pg";
import type { TaskNode, WorkflowModel } from "../src/workflow-model.js";

type TestCredential = { loginCode: string; password: string };
type ActionFixture = {
  id: string;
  functionId: string;
  name: string;
  approvalMode: "auto" | "human";
  targetClass: "praxis_risk_case" | "praxis_task_order";
  classNames: string[];
  parameters: ActionParameter[];
  code: string;
};

type ActionParameter = {
  name: string;
  type: string;
  description: string;
  sample?: string;
};

const javaBase = (process.env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
const requestLanguage = process.env.ONTOMATO_LANGUAGE ?? "zh-CN";
const domainId = process.env.ONTOMATO_DOMAIN_ID;
if (!domainId) throw new Error("ONTOMATO_DOMAIN_ID is required");
const testCredentials = JSON.parse(
  process.env.ONTOMATO_PRINCIPAL_CREDENTIALS
    ?? process.env.E2E_PRINCIPAL_CREDENTIALS
    ?? "{}",
) as Record<string, TestCredential>;
const adminLoginCode = process.env.ONTOMATO_LOGIN_CODE ?? "univadmin";

function requireAdminCredential(): TestCredential {
  const credential = testCredentials[adminLoginCode]
    ?? Object.values(testCredentials).find((item) => item.loginCode === adminLoginCode);
  if (!credential?.password) {
    throw new Error(`No local test credential for ${adminLoginCode}`);
  }
  return credential;
}

const dataragUrl = process.env.WORKFLOW_DATABASE_URL
  ?? `postgresql://${process.env.POSTGRE_USER_NAME ?? "data_agent"}:${encodeURIComponent(
    process.env.POSTGRE_PASSWORD ?? "data_agent",
  )}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;
const businessUrl = process.env.BUSINESS_DATABASE_URL
  ?? "postgresql://data_agent:data_agent@127.0.0.1:5432/business";
const dataAgentUrl = process.env.DATABASE_URL
  ?? "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent";

if (!["127.0.0.1", "localhost", "::1"].includes(new URL(javaBase).hostname)
    && process.env.PRAXIS_ALLOW_REMOTE_BUSINESS_SEED !== "1") {
  throw new Error("Local business workflow seed only runs against a local Ontomato instance");
}

export const WORKFLOW_IDS = {
  taskOrder: "praxis_business_task_order",
  riskRoute: "praxis_scenario_guard",
} as const;

export const BUSINESS_CLASSES = {
  task: "praxis_task_order",
  taskStep: "praxis_task_order_step",
  risk: "praxis_risk_case",
} as const;

export const BUSINESS_OBJECTS = {
  taskHappy: "PRAXIS-TASK-HAPPY",
  taskApprovalRework: "PRAXIS-TASK-APPROVAL-REWORK",
  taskAcceptanceRework: "PRAXIS-TASK-ACCEPTANCE-REWORK",
  riskLow: "PRAXIS-RISK-LOW",
  riskHigh: "PRAXIS-RISK-HIGH",
  riskDefault: "PRAXIS-RISK-DEFAULT",
} as const;

export const PRAXIS_USERS = {
  requester: { id: "praxis_requester", loginCode: "praxis_requester", name: "Praxis 任务发起人", role: "PRAXIS_TASK_REQUESTER" },
  owner: { id: "praxis_owner", loginCode: "praxis_owner", name: "Praxis 任务负责人", role: "PRAXIS_TASK_OWNER" },
  pm: { id: "praxis_pm", loginCode: "praxis_pm", name: "Praxis 项目经理", role: "PRAXIS_TASK_PM" },
  requesterDept: { id: "praxis_requester_dept", loginCode: "praxis_requester_dept", name: "Praxis 下单人部门负责人", role: "PRAXIS_REQUESTER_DEPT" },
  ownerDept: { id: "praxis_owner_dept", loginCode: "praxis_owner_dept", name: "Praxis 负责人部门负责人", role: "PRAXIS_OWNER_DEPT" },
  riskReviewer: { id: "praxis_risk_reviewer", loginCode: "praxis_risk_reviewer", name: "Praxis 风险评估人", role: "PRAXIS_RISK_REVIEWER" },
  riskManual: { id: "praxis_risk_manual_reviewer", loginCode: "praxis_risk_manual_reviewer", name: "Praxis 风险复核人", role: "PRAXIS_RISK_MANUAL" },
} as const;

export const ACTION_IDS = {
  riskAssess: "praxis_real_risk_assess",
  riskAutoPass: "praxis_real_risk_auto_pass",
  riskManualReview: "praxis_real_risk_manual_review",
  taskCreate: "praxis_real_task_create",
  taskClarify: "praxis_real_task_clarify",
  taskDecision: "praxis_real_task_decision",
  taskStart: "praxis_real_task_start",
  taskExecute: "praxis_real_task_execute",
  taskService: "praxis_real_task_service",
} as const;

const PYTHON_HEADER = "# ontomato-python:2\nimport json\nfrom datetime import datetime, timezone\nfrom query_runtime import parameters as params, query, update, identity\n";

const PYTHON_HELPERS = `
def _required(name):
    value = str(params.get(name) or "").strip()
    if not value:
        raise ValueError(name + " required")
    return value

def _now():
    return datetime.now(timezone.utc).isoformat()

def _one(cls, fields, oid):
    dsl = {
        "problem": "read " + cls,
        "answer": {"steps": [{
            "graph": {"patterns": [{"objects": [{
                "idx": 0, "variable": "x", "class": cls,
                "conditions": {"properties": {"field": "id", "operator": "=", "value": oid}},
            }]}], "pattern_logic": "and"},
            "output": {
                "to_user": False,
                "fields": [{"as": f, "variable": "x", "field": f} for f in fields],
                "limit": {"offset": 0, "count": 1},
            },
        }]},
    }
    rows = query(dsl)
    return rows[0] if rows else None

def _rows(cls, fields, field, value):
    dsl = {
        "problem": "read " + cls,
        "answer": {"steps": [{
            "graph": {"patterns": [{"objects": [{
                "idx": 0, "variable": "x", "class": cls,
                "conditions": {"properties": {"field": field, "operator": "=", "value": value}},
            }]}], "pattern_logic": "and"},
            "output": {
                "to_user": False,
                "fields": [{"as": f, "variable": "x", "field": f} for f in fields],
            },
        }]},
    }
    return query(dsl)

def _update_one(cls, oid, values):
    update(cls, values, {"field": "id", "operator": "=", "value": oid})
`;

function attributes(spec: Array<[string, "varchar" | "text" | "int", string, boolean?]>): Array<Record<string, unknown>> {
  return spec.map(([name, type, showName, primaryKey]) => ({
    showName,
    enable: true,
    bizzKey: primaryKey !== true,
    name,
    type,
    desc: showName,
    primaryKey: primaryKey === true,
  }));
}

const classDefs = [
  {
    classToCard: false,
    showName: "Praxis 任务工单",
    name: BUSINESS_CLASSES.task,
    instanceToCard: false,
    desc: "任务工单主流程的真实业务对象，由 Praxis Action 读写。",
    inStarChart: true,
    attrs: attributes([
      ["id", "varchar", "任务工单 ID", true],
      ["title", "varchar", "任务简称"],
      ["requirement", "text", "任务要求"],
      ["requester", "varchar", "下单人"],
      ["owner", "varchar", "计划负责人"],
      ["project_manager", "varchar", "项目经理"],
      ["requester_dept_head", "varchar", "下单人部门负责人"],
      ["owner_dept_head", "varchar", "负责人部门负责人"],
      ["budget", "int", "项目可用预算"],
      ["cost_estimate", "int", "成本评估"],
      ["resource_type", "varchar", "资源类型"],
      ["planned_finish_at", "varchar", "计划完成时间"],
      ["actual_finish_at", "varchar", "实际完成时间"],
      ["status", "varchar", "任务状态"],
      ["current_stage", "varchar", "当前阶段"],
      ["rejection_stage", "varchar", "最近退回阶段"],
      ["completion_note", "text", "完成说明"],
      ["artifact_url", "text", "资料地址"],
      ["locked", "int", "完成锁定标记"],
      ["created_at", "varchar", "创建时间"],
      ["updated_at", "varchar", "更新时间"],
    ]),
  },
  {
    classToCard: false,
    showName: "Praxis 任务工单阶段",
    name: BUSINESS_CLASSES.taskStep,
    instanceToCard: false,
    desc: "任务工单每次审批或验收的独立业务记录。",
    inStarChart: true,
    attrs: attributes([
      ["id", "varchar", "阶段记录 ID", true],
      ["task_id", "varchar", "任务工单 ID"],
      ["stage", "varchar", "审批或验收阶段"],
      ["status", "varchar", "阶段状态"],
      ["decider", "varchar", "办理人"],
      ["comment", "text", "办理意见"],
      ["updated_at", "varchar", "更新时间"],
    ]),
  },
  {
    classToCard: false,
    showName: "Praxis 风险评估单",
    name: BUSINESS_CLASSES.risk,
    instanceToCard: false,
    desc: "声明式条件路由示例的真实业务对象。",
    inStarChart: true,
    attrs: attributes([
      ["id", "varchar", "评估单 ID", true],
      ["title", "varchar", "评估主题"],
      ["risk_level", "varchar", "风险级别"],
      ["status", "varchar", "当前状态"],
      ["review_note", "text", "评估意见"],
      ["decision_note", "text", "复核意见"],
      ["updated_at", "varchar", "更新时间"],
    ]),
  },
];

const relationshipDefs = {
  praxis_task_order_steps: {
    fromClass: BUSINESS_CLASSES.task,
    toClass: BUSINESS_CLASSES.taskStep,
    fromField: "id",
    toField: "task_id",
    fromdesc: "",
    todesc: "",
    desc: "任务工单包含审批与验收阶段",
  },
};

function fnParams(items: Array<[string, string, string, string?]>): ActionParameter[] {
  return items.map(([name, type, description, sample]) => ({
    name,
    type,
    description,
    sample: sample ?? "",
    classNames: [],
    value: null,
  }));
}

const actionFixtures: ActionFixture[] = [
  {
    id: ACTION_IDS.riskAssess,
    functionId: "fun_praxis_real_risk_assess",
    name: "Praxis 真实风险评估",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.risk,
    classNames: [BUSINESS_CLASSES.risk],
    parameters: fnParams([
      ["run_id", "TYPE_STRING", "风险评估单 ID", BUSINESS_OBJECTS.riskLow],
      ["risk_level", "TYPE_STRING", "low/high/other", "low"],
      ["review_note", "TYPE_STRING", "风险评估说明", "材料完整"],
    ]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    requested = _required("risk_level").lower()
    if requested not in {"low", "high", "other"}:
        raise ValueError("risk_level must be low, high or other")
    stored_level = "low" if requested == "low" else "high" if requested == "high" else "unknown"
    _update_one("praxis_risk_case", run_id, {
        "risk_level": stored_level,
        "status": "assessed",
        "review_note": str(params.get("review_note") or ""),
        "updated_at": _now(),
    })
    print(json.dumps({"risk": requested, "run_id": run_id, "status": "assessed"}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.riskAutoPass,
    functionId: "fun_praxis_real_risk_auto_pass",
    name: "Praxis 低风险自动通过",
    approvalMode: "auto",
    targetClass: BUSINESS_CLASSES.risk,
    classNames: [BUSINESS_CLASSES.risk],
    parameters: fnParams([["run_id", "TYPE_STRING", "风险评估单 ID"]]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    _update_one("praxis_risk_case", run_id, {
        "status": "auto_approved",
        "decision_note": "low risk auto approved",
        "updated_at": _now(),
    })
    print(json.dumps({"run_id": run_id, "status": "auto_approved"}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.riskManualReview,
    functionId: "fun_praxis_real_risk_manual_review",
    name: "Praxis 高风险人工复核",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.risk,
    classNames: [BUSINESS_CLASSES.risk],
    parameters: fnParams([
      ["run_id", "TYPE_STRING", "风险评估单 ID"],
      ["decision", "TYPE_STRING", "approved/rejected"],
      ["comment", "TYPE_STRING", "复核意见"],
    ]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    decision = _required("decision")
    if decision not in {"approved", "rejected"}:
        raise ValueError("decision must be approved or rejected")
    status = "manual_approved" if decision == "approved" else "manual_rejected"
    _update_one("praxis_risk_case", run_id, {
        "status": status,
        "decision_note": str(params.get("comment") or ""),
        "updated_at": _now(),
    })
    print(json.dumps({"run_id": run_id, "status": status}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.taskCreate,
    functionId: "fun_praxis_real_task_create",
    name: "Praxis 创建任务工单",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.task,
    classNames: [BUSINESS_CLASSES.task, BUSINESS_CLASSES.taskStep],
    parameters: fnParams([["run_id", "TYPE_STRING", "任务工单 ID"]]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    task = _one("praxis_task_order", ["id", "budget", "owner"], run_id)
    if not task:
        raise ValueError("task order not found: " + run_id)
    _update_one("praxis_task_order", run_id, {
        "status": "created",
        "current_stage": "created",
        "created_at": _now(),
        "updated_at": _now(),
    })
    print(json.dumps({"targetClass": "praxis_task_order", "run_id": run_id, "status": "created"}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.taskClarify,
    functionId: "fun_praxis_real_task_clarify",
    name: "Praxis 任务澄清与成本评估",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.task,
    classNames: [BUSINESS_CLASSES.task, BUSINESS_CLASSES.taskStep],
    parameters: fnParams([
      ["run_id", "TYPE_STRING", "任务工单 ID"],
      ["cost_estimate", "TYPE_NUMBER", "成本评估"],
      ["planned_finish_at", "TYPE_STRING", "计划完成时间"],
      ["communication_note", "TYPE_STRING", "需求沟通说明"],
    ]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    task = _one("praxis_task_order", ["id", "budget"], run_id)
    if not task:
        raise ValueError("task order not found: " + run_id)
    cost = int(params.get("cost_estimate") or 0)
    budget = int(task.get("budget") or 0)
    if cost < 0 or cost > budget:
        raise ValueError("cost_estimate must be between 0 and project budget")
    _update_one("praxis_task_order", run_id, {
        "cost_estimate": cost,
        "planned_finish_at": str(params.get("planned_finish_at") or ""),
        "status": "approval_pending",
        "current_stage": "clarify-estimate",
        "updated_at": _now(),
    })
    update("praxis_task_order_step", {"status": "pending", "decider": "", "comment": "", "updated_at": _now()},
           {"field": "task_id", "operator": "=", "value": run_id})
    print(json.dumps({"run_id": run_id, "cost_estimate": cost, "status": "approval_pending"}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.taskDecision,
    functionId: "fun_praxis_real_task_decision",
    name: "Praxis 任务审批与验收",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.task,
    classNames: [BUSINESS_CLASSES.task, BUSINESS_CLASSES.taskStep],
    parameters: fnParams([
      ["run_id", "TYPE_STRING", "任务工单 ID"],
      ["decision_kind", "TYPE_STRING", "approval/acceptance"],
      ["stage", "TYPE_STRING", "审批或验收阶段"],
      ["decision", "TYPE_STRING", "approved/rejected"],
      ["comment", "TYPE_STRING", "办理意见"],
    ]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
APPROVAL_STAGES = {"requester", "pm", "requester_dept", "owner_dept"}
ACCEPTANCE_STAGES = {"requester_acceptance", "pm_acceptance"}

def run():
    run_id = _required("run_id")
    kind = _required("decision_kind")
    stage = _required("stage")
    decision = _required("decision")
    comment = str(params.get("comment") or "")
    if kind == "approval" and stage not in APPROVAL_STAGES:
        raise ValueError("unknown approval stage: " + stage)
    if kind == "acceptance" and stage not in ACCEPTANCE_STAGES:
        raise ValueError("unknown acceptance stage: " + stage)
    if decision not in {"approved", "rejected"}:
        raise ValueError("decision must be approved or rejected")
    step_id = run_id + ":" + stage
    _update_one("praxis_task_order_step", step_id, {
        "status": decision,
        "decider": str(identity.get("principalId") or ""),
        "comment": comment,
        "updated_at": _now(),
    })
    all_steps = _rows("praxis_task_order_step", ["id", "stage", "status"], "task_id", run_id)
    relevant = [r for r in all_steps if r.get("stage") in (APPROVAL_STAGES if kind == "approval" else ACCEPTANCE_STAGES)]
    if decision == "rejected":
        _update_one("praxis_task_order", run_id, {
            "status": "rejected",
            "current_stage": stage,
            "rejection_stage": stage,
            "updated_at": _now(),
        })
    else:
        all_approved = all(str(r.get("status")) == "approved" for r in relevant)
        values = {"updated_at": _now()}
        if all_approved:
            values["status"] = "approved" if kind == "approval" else "acceptance_passed"
            values["current_stage"] = "approvals-complete" if kind == "approval" else "acceptance-complete"
        _update_one("praxis_task_order", run_id, values)
    print(json.dumps({"run_id": run_id, "kind": kind, "stage": stage, "decision": decision}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.taskStart,
    functionId: "fun_praxis_real_task_start",
    name: "Praxis 启动任务",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.task,
    classNames: [BUSINESS_CLASSES.task],
    parameters: fnParams([["run_id", "TYPE_STRING", "任务工单 ID"]]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    task = _one("praxis_task_order", ["id", "status"], run_id)
    if not task:
        raise ValueError("task order not found: " + run_id)
    if task.get("status") != "queued":
        raise ValueError("task order is not queued")
    _update_one("praxis_task_order", run_id, {"status": "executing", "current_stage": "started", "updated_at": _now()})
    print(json.dumps({"run_id": run_id, "status": "executing"}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.taskExecute,
    functionId: "fun_praxis_real_task_execute",
    name: "Praxis 提交任务执行结果",
    approvalMode: "human",
    targetClass: BUSINESS_CLASSES.task,
    classNames: [BUSINESS_CLASSES.task],
    parameters: fnParams([
      ["run_id", "TYPE_STRING", "任务工单 ID"],
      ["completion_note", "TYPE_STRING", "完成情况说明"],
      ["artifact_url", "TYPE_STRING", "资料存放地址"],
    ]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    note = _required("completion_note")
    _update_one("praxis_task_order", run_id, {
        "completion_note": note,
        "artifact_url": str(params.get("artifact_url") or ""),
        "status": "acceptance_pending",
        "current_stage": "execution-submitted",
        "updated_at": _now(),
    })
    print(json.dumps({"run_id": run_id, "status": "acceptance_pending"}, ensure_ascii=False))

run()
`,
  },
  {
    id: ACTION_IDS.taskService,
    functionId: "fun_praxis_real_task_service",
    name: "Praxis 任务服务节点",
    approvalMode: "auto",
    targetClass: BUSINESS_CLASSES.task,
    classNames: [BUSINESS_CLASSES.task],
    parameters: fnParams([
      ["run_id", "TYPE_STRING", "任务工单 ID"],
      ["service_action", "TYPE_STRING", "queue/complete"],
    ]),
    code: PYTHON_HEADER + PYTHON_HELPERS + `
def run():
    run_id = _required("run_id")
    service_action = _required("service_action")
    if service_action == "queue":
        values = {"status": "queued", "current_stage": "queued", "updated_at": _now()}
    elif service_action == "complete":
        values = {
            "status": "completed",
            "current_stage": "completed",
            "actual_finish_at": _now(),
            "locked": 1,
            "updated_at": _now(),
        }
    else:
        raise ValueError("unknown service_action: " + service_action)
    _update_one("praxis_task_order", run_id, values)
    print(json.dumps({"run_id": run_id, "service_action": service_action, "status": values["status"]}, ensure_ascii=False))

run()
`,
  },
];

function task(
  id: string,
  name: string,
  actionId: string,
  performer: TaskNode["performer"],
  roleCode: string,
  actor: TaskNode["actor"],
  input: Record<string, unknown> = {},
  completionPolicy: TaskNode["completionPolicy"] = "singleImmediate",
): TaskNode {
  return {
    kind: "task",
    id,
    name,
    capability: `action:${actionId}`,
    performer,
    actor,
    invocationMode: performer === "human" ? "manual" : "automatic",
    executionIdentity: performer === "human" ? "actor" : "requester",
    startPolicy: "onEnter",
    completionPolicy,
    ...(id === "queue-task-order"
      ? { joinPolicy: "all" as const }
      : id === "complete-task-order"
        || id === "execute-task-order"
        || id === "clarify-estimate"
        || id === "manual-review"
        ? { joinPolicy: "any" as const }
        : {}),
    authorization: { roleCode, scope: "all" },
    input,
  };
}

function assignedActor(roleCode: string): NonNullable<TaskNode["actor"]> {
  return {
    expansion: { kind: "none" },
    multiplicity: "single",
    eligible: { kind: "role", roleCode },
    dispatch: "assign",
    selector: { kind: "none" },
    timing: "onEnter",
  };
}

function requesterActor(): NonNullable<TaskNode["actor"]> {
  return {
    expansion: { kind: "none" },
    multiplicity: "single",
    eligible: { kind: "requester" },
    dispatch: "assign",
    selector: { kind: "none" },
    timing: "onEnter",
  };
}

export function taskOrderWorkflow(): WorkflowModel {
  return {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${WORKFLOW_IDS.taskOrder}`,
    version: 1,
    startNode: "create-task-order",
    nodes: [
      task("create-task-order", "项目经理创建任务单", ACTION_IDS.taskCreate, "human", PRAXIS_USERS.requester.role, assignedActor(PRAXIS_USERS.requester.role)),
      task("clarify-estimate", "负责人澄清需求并评估成本", ACTION_IDS.taskClarify, "human", PRAXIS_USERS.owner.role, assignedActor(PRAXIS_USERS.owner.role), { cost_estimate: 3200, planned_finish_at: "2026-12-15", communication_note: "" }),
      task("requester-approval", "下单人审批", ACTION_IDS.taskDecision, "human", PRAXIS_USERS.requester.role, requesterActor(), { decision_kind: "approval", stage: "requester" }),
      task("pm-approval", "项目经理审批成本", ACTION_IDS.taskDecision, "human", PRAXIS_USERS.pm.role, assignedActor(PRAXIS_USERS.pm.role), { decision_kind: "approval", stage: "pm" }),
      task("requester-dept-approval", "下单人三级部门负责人审批", ACTION_IDS.taskDecision, "human", PRAXIS_USERS.requesterDept.role, assignedActor(PRAXIS_USERS.requesterDept.role), { decision_kind: "approval", stage: "requester_dept" }),
      task("owner-dept-approval", "负责人三级部门负责人审批", ACTION_IDS.taskDecision, "human", PRAXIS_USERS.ownerDept.role, assignedActor(PRAXIS_USERS.ownerDept.role), { decision_kind: "approval", stage: "owner_dept" }),
      task("queue-task-order", "确认成本并进入排队", ACTION_IDS.taskService, "service", PRAXIS_USERS.requester.role, null, { service_action: "queue" }),
      task("start-task-order", "负责人启动任务", ACTION_IDS.taskStart, "human", PRAXIS_USERS.owner.role, assignedActor(PRAXIS_USERS.owner.role)),
      task("execute-task-order", "执行任务并维护执行记录", ACTION_IDS.taskExecute, "human", PRAXIS_USERS.owner.role, assignedActor(PRAXIS_USERS.owner.role), { completion_note: "任务已完成", artifact_url: "https://example.com/artifact" }),
      task("requester-acceptance", "提单人验收", ACTION_IDS.taskDecision, "human", PRAXIS_USERS.requester.role, requesterActor(), { decision_kind: "acceptance", stage: "requester_acceptance" }),
      task("pm-acceptance", "项目经理验收", ACTION_IDS.taskDecision, "human", PRAXIS_USERS.pm.role, assignedActor(PRAXIS_USERS.pm.role), { decision_kind: "acceptance", stage: "pm_acceptance" }),
      task("complete-task-order", "完成并锁定任务单", ACTION_IDS.taskService, "service", PRAXIS_USERS.requester.role, null, { service_action: "complete" }),
    ],
    transitions: [
      { from: "create-task-order", to: "clarify-estimate", outcome: "completed", priority: 0, isDefault: true },
      { from: "clarify-estimate", to: "requester-approval", outcome: "completed", priority: 0, isDefault: true },
      { from: "clarify-estimate", to: "pm-approval", outcome: "completed", priority: 0, isDefault: true },
      { from: "clarify-estimate", to: "requester-dept-approval", outcome: "completed", priority: 0, isDefault: true },
      { from: "clarify-estimate", to: "owner-dept-approval", outcome: "completed", priority: 0, isDefault: true },
      { from: "requester-approval", to: "queue-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "pm-approval", to: "queue-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "requester-dept-approval", to: "queue-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "owner-dept-approval", to: "queue-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "requester-approval", to: "clarify-estimate", outcome: "rejected", priority: 0, isDefault: false },
      { from: "pm-approval", to: "clarify-estimate", outcome: "rejected", priority: 0, isDefault: false },
      { from: "requester-dept-approval", to: "clarify-estimate", outcome: "rejected", priority: 0, isDefault: false },
      { from: "owner-dept-approval", to: "clarify-estimate", outcome: "rejected", priority: 0, isDefault: false },
      { from: "queue-task-order", to: "start-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "start-task-order", to: "execute-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "execute-task-order", to: "requester-acceptance", outcome: "completed", priority: 0, isDefault: true },
      { from: "requester-acceptance", to: "pm-acceptance", outcome: "completed", priority: 0, isDefault: true },
      { from: "requester-acceptance", to: "execute-task-order", outcome: "rejected", priority: 0, isDefault: false },
      { from: "pm-acceptance", to: "complete-task-order", outcome: "completed", priority: 0, isDefault: true },
      { from: "pm-acceptance", to: "execute-task-order", outcome: "rejected", priority: 0, isDefault: false },
    ],
  };
}

export function riskRouteWorkflow(): WorkflowModel {
  return {
    schema: "ontomato.workflow.v2",
    ref: `workflow:${WORKFLOW_IDS.riskRoute}`,
    version: 1,
    startNode: "risk-route",
    nodes: [
      task("risk-route", "风险评估", ACTION_IDS.riskAssess, "human", PRAXIS_USERS.riskReviewer.role, assignedActor(PRAXIS_USERS.riskReviewer.role), { risk_level: "low", review_note: "" }),
      task("auto-pass", "低风险自动通过", ACTION_IDS.riskAutoPass, "service", PRAXIS_USERS.riskReviewer.role, null),
      task("manual-review", "高风险人工复核", ACTION_IDS.riskManualReview, "human", PRAXIS_USERS.riskManual.role, assignedActor(PRAXIS_USERS.riskManual.role)),
    ],
    transitions: [
      { from: "risk-route", to: "auto-pass", outcome: "approved", priority: 10, isDefault: false, guard: { path: "/output/0/risk", operator: "eq", value: "low" } },
      { from: "risk-route", to: "manual-review", outcome: "approved", priority: 5, isDefault: false, guard: { path: "/output/0/risk", operator: "eq", value: "high" } },
      { from: "risk-route", to: "manual-review", outcome: "completed", priority: 0, isDefault: true },
    ],
  };
}

async function login(): Promise<string> {
  const adminCredential = requireAdminCredential();
  const response = await fetch(`${javaBase}/api/auth/publicKey`);
  const body = await response.json() as { success?: boolean; data?: { publicKey?: string }; message?: string };
  const raw = body.data?.publicKey?.trim();
  if (!response.ok || body.success !== true || !raw) throw new Error(body.message ?? "public key unavailable");
  const publicKey = raw.includes("BEGIN PUBLIC KEY") ? raw : `-----BEGIN PUBLIC KEY-----\n${raw}\n-----END PUBLIC KEY-----`;
  const encrypt = (value: string) => crypto.publicEncrypt(
    { key: publicKey, padding: crypto.constants.RSA_PKCS1_PADDING },
    Buffer.from(value, "utf8"),
  ).toString("base64");
  const loginResponse = await fetch(`${javaBase}/api/auth/doLogin`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      loginCode: encrypt(adminCredential.loginCode),
      password: encrypt(adminCredential.password),
      domainId,
    }),
  });
  const loginBody = await loginResponse.json() as { success?: boolean; data?: { tk?: string } | string; message?: string };
  const token = typeof loginBody.data === "object" && loginBody.data ? loginBody.data.tk : undefined;
  if (!loginResponse.ok || loginBody.success !== true || !token) throw new Error(loginBody.message ?? "login failed");
  return token;
}

async function api<T>(path: string, token: string, method: "GET" | "POST" = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method,
    headers: {
      tk: token,
      "Accept-Language": requestLanguage,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const parsed = await response.json() as { success?: boolean; data?: T; message?: string };
  if (!response.ok || parsed.success !== true) throw new Error(`${path}: ${parsed.message ?? response.status}`);
  return parsed.data as T;
}

async function ensureBusinessTables(): Promise<void> {
  const client = new pg.Client({ connectionString: businessUrl });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query(`CREATE SCHEMA IF NOT EXISTS univ_local`);
    await client.query(`DROP TABLE IF EXISTS univ_local.praxis_task_order_step`);
    await client.query(`DROP TABLE IF EXISTS univ_local.praxis_task_order`);
    await client.query(`DROP TABLE IF EXISTS univ_local.praxis_risk_case`);
    await client.query(`
      CREATE TABLE univ_local.praxis_task_order (
        id text PRIMARY KEY, title text, requirement text, requester text, owner text,
        project_manager text, requester_dept_head text, owner_dept_head text,
        budget integer, cost_estimate integer, resource_type text, planned_finish_at text,
        actual_finish_at text, status text, current_stage text, rejection_stage text,
        completion_note text, artifact_url text, locked integer, created_at text, updated_at text
      )`);
    await client.query(`
      CREATE TABLE univ_local.praxis_task_order_step (
        id text PRIMARY KEY, task_id text NOT NULL, stage text NOT NULL, status text,
        decider text, comment text, updated_at text
      )`);
    await client.query(`
      CREATE TABLE univ_local.praxis_risk_case (
        id text PRIMARY KEY, title text, risk_level text, status text,
        review_note text, decision_note text, updated_at text
      )`);
    for (const [id, title] of [
      [BUSINESS_OBJECTS.taskHappy, "渠道项目任务工单"],
      [BUSINESS_OBJECTS.taskApprovalRework, "审批退回重办任务工单"],
      [BUSINESS_OBJECTS.taskAcceptanceRework, "验收退回重办任务工单"],
    ] as const) {
      await client.query(
        `INSERT INTO univ_local.praxis_task_order
          (id,title,requirement,requester,owner,project_manager,requester_dept_head,owner_dept_head,
           budget,cost_estimate,resource_type,planned_finish_at,actual_finish_at,status,current_stage,
           rejection_stage,completion_note,artifact_url,locked,created_at,updated_at)
         VALUES ($1,$2,$3,$4,$5,$6,$7,$8,10000,0,'内部服务','2026-12-15','','created','created','','','',0,'','')`,
        [id, title, "交付渠道项目的数据治理与实施任务", PRAXIS_USERS.requester.loginCode,
          PRAXIS_USERS.owner.loginCode, PRAXIS_USERS.pm.loginCode, PRAXIS_USERS.requesterDept.loginCode,
          PRAXIS_USERS.ownerDept.loginCode],
      );
      for (const stage of ["requester", "pm", "requester_dept", "owner_dept", "requester_acceptance", "pm_acceptance"]) {
        await client.query(
          `INSERT INTO univ_local.praxis_task_order_step (id,task_id,stage,status,decider,comment,updated_at)
           VALUES ($1,$2,$3,'pending','','','')`,
          [`${id}:${stage}`, id, stage],
        );
      }
    }
    for (const [id, title, level] of [
      [BUSINESS_OBJECTS.riskLow, "低风险供应商申请", "low"],
      [BUSINESS_OBJECTS.riskHigh, "高风险供应商申请", "high"],
      [BUSINESS_OBJECTS.riskDefault, "未识别风险供应商申请", "unknown"],
    ] as const) {
      await client.query(
        `INSERT INTO univ_local.praxis_risk_case (id,title,risk_level,status,review_note,decision_note,updated_at)
         VALUES ($1,$2,$3,'new','','','')`,
        [id, title, level],
      );
    }
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function ensureRolesAndUsers(): Promise<void> {
  const client = new pg.Client({ connectionString: dataragUrl });
  await client.connect();
  try {
    await client.query("BEGIN");
    const adminPassword = await client.query<{ login_passwd: string }>(
      "SELECT login_passwd FROM sys_user WHERE login_code='univadmin' LIMIT 1",
    );
    const loginPassword = adminPassword.rows[0]?.login_passwd;
    if (!loginPassword) throw new Error("univadmin password hash is unavailable");
    const dataPolicy = await client.query<{ id: string }>(
      `SELECT id FROM sys_post
        WHERE domain_id=$1 AND post_type=2 AND full_data=1
        ORDER BY id LIMIT 1`,
      [domainId],
    );
    const dataPolicyId = dataPolicy.rows[0]?.id;
    if (!dataPolicyId) throw new Error("The domain has no full-data policy for workflow test roles");
    for (const user of Object.values(PRAXIS_USERS)) {
      const roleId = `role_${user.role.toLowerCase()}`;
      await client.query(
        `INSERT INTO sys_role (id,role_name,role_type,role_desc,create_time,modify_time,domain_id)
         VALUES ($1,$2,0,$3,now(),now(),$4)
         ON CONFLICT (id) DO UPDATE SET role_name=excluded.role_name, role_desc=excluded.role_desc, modify_time=now()`,
        [roleId, user.role, `Praxis 本地真实流程测试角色 ${user.role}`, domainId],
      );
      await client.query(
        `INSERT INTO sys_user
          (id,login_code,user_name,login_passwd,user_origin,active,enable,create_time,modify_time)
         VALUES ($1,$2,$3,$4,'LOCAL',1,1,now(),now())
         ON CONFLICT (id) DO UPDATE SET
           login_code=excluded.login_code,user_name=excluded.user_name,login_passwd=excluded.login_passwd,
           active=1,enable=1,modify_time=now()`,
        [user.id, user.loginCode, user.name, loginPassword],
      );
      await client.query(
        `INSERT INTO sys_domain_membership
          (id,user_id,domain_id,is_admin,create_time,modify_time)
         VALUES ($1,$2,$3,0,now(),now())
         ON CONFLICT (id) DO UPDATE SET user_id=excluded.user_id,domain_id=excluded.domain_id,modify_time=now()`,
        [`${user.id}@${domainId}`, user.id, domainId],
      );
      await client.query("DELETE FROM sys_role_user_rlt WHERE user_id=$1", [user.id]);
      await client.query(
        `INSERT INTO sys_role_user_rlt (id,user_id,role_id,create_time,modify_time)
         VALUES ($1,$2,$3,now(),now())`,
        [`${roleId}:${user.id}`, user.id, roleId],
      );
      await client.query(
        `INSERT INTO sys_role_post_rlt (id,role_id,post_id,post_type,create_time,modify_time)
         VALUES ($1,$2,$3,2,now(),now())
         ON CONFLICT (id) DO UPDATE SET
           role_id=excluded.role_id,post_id=excluded.post_id,post_type=2,modify_time=now()`,
        [`${roleId}:data`, roleId, dataPolicyId],
      );
    }
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function ensureOntology(token: string): Promise<void> {
  const schema = await api<Record<string, any>>("/admin/getSchema", token);
  const classNames = new Set<string>(schema.classList ?? []);
  for (const definition of classDefs) classNames.add(definition.name);
  schema.classList = [...classNames];
  schema.classDefs = [
    ...(schema.classDefs ?? []).filter((entry: { name?: string; className?: string }) =>
      !classDefs.some((definition) =>
        definition.name === entry.name
        || (entry.className !== undefined && definition.name === entry.className))),
    ...classDefs,
  ];
  schema.relationshipDefs = { ...(schema.relationshipDefs ?? {}), ...relationshipDefs };
  await api("/admin/setSchema", token, "POST", schema);
  await removeMalformedBusinessClassDefs();

  const config = await api<Record<string, any>>("/businessConfig/getConfig", token);
  const multi = config.multiDataSource;
  if (!multi) throw new Error("univ_local is not configured as multiDataSource");
  const owned = new Set<string>(Object.values(BUSINESS_CLASSES));
  multi.classes = [
    ...(multi.classes ?? []).filter((route: { forOntoMap?: string }) => !owned.has(route.forOntoMap ?? "")),
    ...[...owned].map((forOntoMap) => ({ sourceId: "business", forOntoMap })),
  ];
  multi.relationships = [
    ...(multi.relationships ?? []).filter((route: { forOntoMap?: string }) =>
      route.forOntoMap !== "praxis_task_order_steps"),
    { forOntoMap: "praxis_task_order_steps", realEdge: "praxis_task_order_steps" },
  ];
  await api("/businessConfig/useMultiDataSource", token, "POST", multi);
}

async function removeMalformedBusinessClassDefs(): Promise<void> {
  const client = new pg.Client({ connectionString: dataragUrl });
  await client.connect();
  try {
    await client.query("BEGIN");
    const result = await client.query<{ content: string }>(
      "SELECT content FROM json_rule WHERE id=$1 FOR UPDATE",
      [domainId],
    );
    if (!result.rows[0]) throw new Error("Ontology JSON rule is unavailable");
    const rule = JSON.parse(result.rows[0].content) as {
      classDef?: Array<Record<string, unknown>>;
    };
    const ownedNames = new Set(classDefs.map((definition) => definition.showName));
    if (Array.isArray(rule.classDef)) {
      rule.classDef = rule.classDef.filter((definition) => {
        const className = definition.className ?? definition.name;
        return className || !ownedNames.has(String(definition.showName ?? ""));
      });
      await client.query("UPDATE json_rule SET content=$2 WHERE id=$1", [
        domainId,
        JSON.stringify(rule),
      ]);
    }
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function ensureActions(): Promise<void> {
  const client = new pg.Client({ connectionString: dataragUrl });
  await client.connect();
  const now = Date.now();
  try {
    await client.query("BEGIN");
    for (const fixture of actionFixtures) {
      const codeHash = crypto.createHash("sha256").update(fixture.code).digest("hex");
      const classNames = `,${fixture.classNames.join(",")},`;
      await client.query(
        `INSERT INTO function
          (id,name,origin,description,operation,parameters,return_def,code,logic,class_names,
           create_timestamp,modify_timestamp,domain_id,query_package,created_by,published,files,
          code_segments,business_meaning,code_hash,explanation_version,frozen_write_classes)
         VALUES ($1,$2,'USER',$3,'OPERATION_WRITE',$4,$5,$6,$7,$8,$9,$9,$10,NULL,'univadmin',true,$11,
                 '[]',NULL,$12,1,$13)
         ON CONFLICT (id) DO UPDATE SET
           name=excluded.name,description=excluded.description,parameters=excluded.parameters,
           return_def=excluded.return_def,code=excluded.code,logic=excluded.logic,
           class_names=excluded.class_names,modify_timestamp=excluded.modify_timestamp,
           published=true,files=excluded.files,code_segments=excluded.code_segments,
           business_meaning=excluded.business_meaning,code_hash=excluded.code_hash,explanation_version=1,
           frozen_write_classes=excluded.frozen_write_classes`,
        [
          fixture.functionId,
          fixture.name,
          "真实本地业务流程夹具，读写 univ_local 事实表。",
          JSON.stringify(fixture.parameters),
          JSON.stringify({ isVoid: false, classNames: fixture.classNames, columnLabels: null, outKeyRefs: null, sourceAnalysis: null, value: null }),
          fixture.code,
          "Executes deterministic Ontomato business writes for the local workflow.",
          classNames,
          now,
          domainId,
          JSON.stringify([{ path: "main.py", content: fixture.code }]),
          codeHash,
          JSON.stringify(fixture.classNames),
        ],
      );
      await client.query(
        `INSERT INTO action
          (id,name,description,origin,function_id,code_segments,business_meaning,code_hash,
           explanation_version,status,class_names,submission_criteria,target,domain_id,
           create_timestamp,modify_timestamp,created_by,reviewed_by,approval_mode,brief,
           coauthor_ids,adopted)
         VALUES ($1,$2,$3,'USER',$4,'[]',NULL,$5,1,'PUBLISHED',$6,NULL,$7,$8,$9,$9,
                 'univadmin','univadmin',$10,NULL,NULL,true)
         ON CONFLICT (id) DO UPDATE SET
           name=excluded.name,description=excluded.description,function_id=excluded.function_id,
           business_meaning=excluded.business_meaning,code_hash=excluded.code_hash,status='PUBLISHED',
           class_names=excluded.class_names,target=excluded.target,approval_mode=excluded.approval_mode,
           modify_timestamp=excluded.modify_timestamp,adopted=true`,
        [
          fixture.id,
          fixture.name,
          "本地真实业务流程 Action。",
          fixture.functionId,
          codeHash,
          `,${fixture.classNames.join(",")},`,
          JSON.stringify({ className: fixture.targetClass, keyParameter: "run_id" }),
          domainId,
          now,
          fixture.approvalMode,
        ],
      );
    }
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function saveWorkflows(token: string): Promise<void> {
  const client = new pg.Client({ connectionString: dataragUrl });
  await client.connect();
  try {
    const existing = await client.query<{ id: string }>(
      "SELECT id FROM workflow WHERE domain_id=$1 AND id=ANY($2::text[])",
      [domainId, Object.values(WORKFLOW_IDS)],
    );
    for (const { id } of existing.rows) {
      await api("/workflow/deactivate", token, "POST", { id }).catch(() => undefined);
    }
    const ledgerSchema = `ledger_${domainId!.replace(/[^A-Za-z0-9_]/g, "_")}`;
    const ledgerClient = new pg.Client({ connectionString: dataAgentUrl });
    await ledgerClient.connect();
    try {
      await ledgerClient.query(
        `DELETE FROM "${ledgerSchema}"."_workflow_run" WHERE template_ref=ANY($1::text[])`,
        [Object.values(WORKFLOW_IDS).map((id) => `workflow:${id}`)],
      );
    } finally {
      await ledgerClient.end();
    }
    await client.query("DELETE FROM workflow_version WHERE workflow_id=ANY($1::text[])", [Object.values(WORKFLOW_IDS)]);
    await client.query("DELETE FROM workflow_event WHERE workflow_id=ANY($1::text[])", [Object.values(WORKFLOW_IDS)]);
    await client.query("DELETE FROM workflow WHERE id=ANY($1::text[])", [Object.values(WORKFLOW_IDS)]);
  } finally {
    await client.end();
  }

  for (const [id, name, definition] of [
    [WORKFLOW_IDS.taskOrder, "Praxis 示例 · 00 任务工单主流程", taskOrderWorkflow()],
    [WORKFLOW_IDS.riskRoute, "Praxis 示例 · 13 声明式条件路由", riskRouteWorkflow()],
  ] as const) {
    await api("/workflow/save", token, "POST", {
      id,
      name,
      description: "使用真实事实类、真实 Action、真实角色与主体执行的本地业务流程。",
      definition,
    });
    await api("/workflow/activate", token, "POST", { id });
  }
}

async function main(): Promise<void> {
  if (!["127.0.0.1", "localhost", "::1"].includes(new URL(javaBase).hostname)
      && process.env.PRAXIS_ALLOW_REMOTE_BUSINESS_SEED !== "1") {
    throw new Error("Refusing to seed business workflow fixtures outside localhost");
  }
  const token = await login();
  await ensureBusinessTables();
  await ensureRolesAndUsers();
  await ensureActions();
  await ensureOntology(token);
  await saveWorkflows(token);
  console.log(JSON.stringify({
    domainId,
    workflows: Object.values(WORKFLOW_IDS),
    classes: Object.values(BUSINESS_CLASSES),
    actions: Object.values(ACTION_IDS),
    users: Object.values(PRAXIS_USERS).map(({ loginCode, role }) => ({ loginCode, role })),
  }, null, 2));
}

if (process.argv[1] && new URL(import.meta.url).pathname === process.argv[1]) {
  await main();
}
