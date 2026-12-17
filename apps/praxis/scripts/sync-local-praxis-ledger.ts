import assert from "node:assert/strict";
import crypto from "node:crypto";
import "dotenv/config";

type AttributeType = "varchar" | "text" | "int" | "timestamp";

const javaBase = (process.env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
const domainId = process.env.ONTOMATO_DOMAIN_ID;
if (!domainId) throw new Error("ONTOMATO_DOMAIN_ID is required");
if (!["127.0.0.1", "localhost", "::1"].includes(new URL(javaBase).hostname)
    && process.env.PRAXIS_ALLOW_REMOTE_ONTOLOGY_SYNC !== "1") {
  throw new Error("ONTOMATO_BASE_URL must be local; set PRAXIS_ALLOW_REMOTE_ONTOLOGY_SYNC=1 only if intentional");
}

const LEDGER_CLASSES = [
  "workflow_run",
  "workflow_case",
  "step_run",
  "node_instance",
  "node_transition",
  "work_item",
  "artifact",
  "approval_decision",
  "model_decision",
  "context_assembly",
  "assignment_request",
  "agent_execution_request",
  "agent_mailbox_item",
] as const;
const LEDGER_CLASS_SET = new Set<string>(LEDGER_CLASSES);

function attr(
  name: string,
  type: AttributeType,
  desc: string,
  primaryKey = false,
): Record<string, unknown> {
  return {
    name,
    showName: name,
    desc,
    type,
    bizzKey: true,
    enable: true,
    primaryKey,
  };
}

function attrs(spec: Array<[string, AttributeType, string]>): Array<Record<string, unknown>> {
  return spec.map(([name, type, desc], index) => attr(name, type, desc, index === 0 && name === "id"));
}

function classDef(
  name: typeof LEDGER_CLASSES[number],
  showName: string,
  desc: string,
  fields: Array<Record<string, unknown>>,
): Record<string, unknown> {
  return {
    name,
    showName,
    desc,
    classToCard: false,
    instanceToCard: false,
    attrs: fields,
  };
}

const praxisClassDefs = [
  classDef(
    "workflow_run",
    "Praxis 运行",
    "Ontopraxis 账本中的一次 Workflow v2 运行。status 是 Run 状态；requester/executor 是请求人与执行身份；trigger_ref/trigger_key 记录触发来源与幂等键；acts_on_* 指向业务对象；parent_run_id/branch_id 保留子流程与分支归属。只读投影。",
    attrs([
      ["id", "varchar", "Run 主键"],
      ["template_ref", "varchar", "冻结的 Workflow 模板引用"],
      ["template_hash", "varchar", "冻结模板哈希"],
      ["schema_ref", "varchar", "工作流模型版本"],
      ["status", "varchar", "runtime/waiting/completed/failed/cancelled 等运行状态"],
      ["requester", "varchar", "发起 Run 的主体"],
      ["executor", "varchar", "本 Run 的基础执行身份"],
      ["goal_text", "text", "人的可读目标说明"],
      ["trigger_ref", "varchar", "Trigger 或事件来源引用"],
      ["trigger_key", "varchar", "触发幂等键"],
      ["parent_run_id", "varchar", "父 Run"],
      ["branch_id", "varchar", "并行分支标识"],
      ["acts_on_class", "varchar", "作用业务对象类"],
      ["acts_on_id", "varchar", "作用业务对象主键"],
      ["acts_on_refs", "text", "附加业务对象引用，JSON 文本"],
      ["started_at", "timestamp", "开始时间"],
      ["ended_at", "timestamp", "结束时间"],
      ["error", "text", "运行错误"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
    ]),
  ),
  classDef(
    "workflow_case",
    "Praxis 工作单",
    "Workflow Run 关联的统一工作单。form_schema 冻结输入表单；payload 保存当前工作数据；current_step 是兼容投影。只读投影。",
    attrs([
      ["id", "varchar", "工作单主键，与 Run 对应"],
      ["run_id", "varchar", "所属 Run"],
      ["workflow_id", "varchar", "Workflow 定义 ID"],
      ["form_schema", "text", "冻结的表单定义，JSON 文本"],
      ["payload", "text", "工作单数据，JSON 文本"],
      ["status", "varchar", "工作单状态"],
      ["current_step", "varchar", "兼容的当前步骤投影"],
      ["requester", "varchar", "发起人"],
      ["assignee", "varchar", "当前兼容承办人投影"],
      ["acts_on_refs", "text", "关联业务对象，JSON 文本"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
    ]),
  ),
  classDef(
    "step_run",
    "Praxis 步骤运行（兼容投影）",
    "固定步骤时代保留的 StepRun 兼容投影。新 Workflow v2 的节点执行、工作项、分支和产出分别看 node_instance、work_item、node_transition、artifact。只读。",
    attrs([
      ["id", "varchar", "步骤运行主键"],
      ["run_id", "varchar", "所属 Run"],
      ["ordinal", "int", "兼容步骤序号"],
      ["step_ref", "varchar", "步骤引用"],
      ["decider", "varchar", "兼容决定类型"],
      ["status", "varchar", "步骤状态"],
      ["capability_ref", "varchar", "执行能力引用"],
      ["capability_hash", "varchar", "能力定义哈希"],
      ["executor", "varchar", "执行人"],
      ["assignee", "varchar", "定义的指派表达式"],
      ["assigned_to", "varchar", "实际承办主体"],
      ["actor_policy", "text", "兼容承办策略，JSON 文本"],
      ["invocation_mode", "varchar", "调用方式"],
      ["input", "text", "步骤输入，JSON 文本"],
      ["input_hash", "varchar", "输入哈希"],
      ["decision", "text", "决定，JSON 文本"],
      ["output", "text", "输出，JSON 文本"],
      ["attempt", "int", "尝试次数"],
      ["error", "text", "错误"],
      ["started_at", "timestamp", "开始时间"],
      ["ended_at", "timestamp", "结束时间"],
    ]),
  ),
  classDef(
    "node_instance",
    "Praxis 节点实例",
    "Workflow v2 中一次节点进入形成的一次实例。round 区分回退或循环轮次；completion_policy/join_policy 记录完成与汇合策略；outcome 与 output 是路由依据。只读投影。",
    attrs([
      ["id", "varchar", "节点实例主键"],
      ["run_id", "varchar", "所属 Run"],
      ["node_id", "varchar", "canonical 图节点 ID"],
      ["round", "int", "节点进入轮次"],
      ["status", "varchar", "节点实例状态"],
      ["capability_ref", "varchar", "节点能力"],
      ["performer", "varchar", "human/service/agent"],
      ["completion_policy", "text", "完成策略，JSON 文本"],
      ["join_policy", "varchar", "all/any 汇合策略"],
      ["input", "text", "节点输入，JSON 文本"],
      ["output", "text", "节点输出，JSON 文本"],
      ["outcome", "varchar", "节点结果"],
      ["error", "text", "节点错误"],
      ["started_at", "timestamp", "开始时间"],
      ["ended_at", "timestamp", "结束时间"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
    ]),
  ),
  classDef(
    "node_transition",
    "Praxis 节点迁移",
    "有向图中的一次边转移。active 表示实际选中，dead 表示因 guard/default/优先级未命中；from/to 对应 canonical 节点。只读投影。",
    attrs([
      ["id", "varchar", "迁移主键"],
      ["run_id", "varchar", "所属 Run"],
      ["from_instance_id", "varchar", "来源节点实例"],
      ["from_node_id", "varchar", "来源节点"],
      ["to_node_id", "varchar", "目标节点"],
      ["outcome", "varchar", "迁移结果"],
      ["status", "varchar", "active/dead"],
      ["created_at", "timestamp", "创建时间"],
    ]),
  ),
  classDef(
    "work_item",
    "Praxis 工作项",
    "节点展开出的可办理工作项。item_key/outcome_key 分别保持 perItem 与 perOutcome 身份；actor 是实际承办主体；decision/output 保存办理结果。只读投影。",
    attrs([
      ["id", "varchar", "工作项主键"],
      ["run_id", "varchar", "所属 Run"],
      ["node_instance_id", "varchar", "所属节点实例"],
      ["work_key", "varchar", "稳定工作键"],
      ["node_id", "varchar", "canonical 节点 ID"],
      ["status", "varchar", "工作项状态"],
      ["performer", "varchar", "human/service/agent"],
      ["actor", "varchar", "实际承办主体"],
      ["item_key", "varchar", "逐项展开身份"],
      ["outcome_key", "varchar", "逐产出身份"],
      ["input", "text", "工作项输入，JSON 文本"],
      ["decision", "text", "决定，JSON 文本"],
      ["output", "text", "输出，JSON 文本"],
      ["error", "text", "错误"],
      ["attempt", "int", "尝试次数"],
      ["expires_at", "timestamp", "处理期限；到期后由系统产生超时结果"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
      ["completed_at", "timestamp", "完成时间"],
    ]),
  ),
  classDef(
    "artifact",
    "Praxis 产出物",
    "WorkItem 或节点写入的结构化产出物。artifact_key 区分产出，payload 保存内容。只读投影。",
    attrs([
      ["id", "varchar", "产出物主键"],
      ["run_id", "varchar", "所属 Run"],
      ["node_instance_id", "varchar", "来源节点实例"],
      ["work_item_id", "varchar", "来源工作项"],
      ["artifact_key", "varchar", "产出物键"],
      ["payload", "text", "产出内容，JSON 文本"],
      ["created_at", "timestamp", "创建时间"],
    ]),
  ),
  classDef(
    "approval_decision",
    "Praxis 人工决定",
    "人工 WorkItem 的决定记录。verdict 是 approved/rejected；comment 是意见。只读投影。",
    attrs([
      ["id", "varchar", "决定主键"],
      ["run_id", "varchar", "所属 Run"],
      ["step_id", "varchar", "兼容步骤或工作项引用"],
      ["decider", "varchar", "决定主体"],
      ["verdict", "varchar", "approved/rejected"],
      ["comment", "text", "决定意见"],
      ["at", "timestamp", "决定时间"],
    ]),
  ),
  classDef(
    "model_decision",
    "Praxis 模型决定",
    "模型相关选择记录。新 Agent 执行主体主要看 agent_execution_request；本类保留模型选择与 token 使用记录。只读投影。",
    attrs([
      ["id", "varchar", "决定主键"],
      ["run_id", "varchar", "所属 Run"],
      ["step_id", "varchar", "兼容步骤引用"],
      ["model_ref", "varchar", "模型引用"],
      ["harness_ref", "varchar", "Harness 引用"],
      ["chosen_capability_ref", "varchar", "选中能力"],
      ["rationale", "text", "选择理由"],
      ["token_usage", "text", "Token 使用，JSON 文本"],
      ["at", "timestamp", "时间"],
    ]),
  ),
  classDef(
    "context_assembly",
    "Praxis 上下文装配",
    "模型步骤的上下文装配记录，包含纳入与脱敏属性。只读投影。",
    attrs([
      ["id", "varchar", "装配主键"],
      ["run_id", "varchar", "所属 Run"],
      ["step_id", "varchar", "兼容步骤引用"],
      ["model_ref", "varchar", "模型引用"],
      ["included_properties", "text", "纳入属性，JSON 文本"],
      ["redacted_properties", "text", "脱敏属性，JSON 文本"],
      ["sensitivity_ceiling", "varchar", "敏感级别上限"],
      ["at", "timestamp", "时间"],
    ]),
  ),
  classDef(
    "assignment_request",
    "Praxis 派单请求",
    "固定步骤兼容的异步指派请求。proposal 保存 selector 提案；状态与尝试次数用于 worker 重试。只读投影。",
    attrs([
      ["id", "varchar", "请求主键"],
      ["run_id", "varchar", "所属 Run"],
      ["step_id", "varchar", "兼容步骤 ID"],
      ["policy", "text", "承办策略，JSON 文本"],
      ["status", "varchar", "请求状态"],
      ["attempt", "int", "尝试次数"],
      ["proposal", "text", "派单提案，JSON 文本"],
      ["error", "text", "错误"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
    ]),
  ),
  classDef(
    "agent_execution_request",
    "Praxis Agent 执行请求",
    "Agent performer 的工作项执行请求。保存 Agent、指令、Session/Run ID、问题、结果和重试状态，是 Agent 真正承办 WorkItem 的主记录。只读投影。",
    attrs([
      ["id", "varchar", "执行请求主键"],
      ["run_id", "varchar", "所属 Run"],
      ["node_instance_id", "varchar", "所属节点实例"],
      ["work_item_id", "varchar", "所属工作项"],
      ["agent_id", "varchar", "执行的 Agent"],
      ["instruction", "text", "下发指令"],
      ["output_mode", "varchar", "text/json"],
      ["timeout_ms", "int", "超时毫秒"],
      ["status", "varchar", "执行请求状态"],
      ["attempt", "int", "尝试次数"],
      ["session_id", "varchar", "Agent Session"],
      ["agent_run_id", "varchar", "Agent Run"],
      ["question", "text", "等待人工补充的问题，JSON 文本"],
      ["result", "text", "Agent 结果，JSON 文本"],
      ["error", "text", "错误"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
    ]),
  ),
  classDef(
    "agent_mailbox_item",
    "Praxis Agent 收件箱项",
    "独立于 Workflow Run 的 Agent 拉取式待办。source_kind/source_ref 保留事件来源；execute_as/on_behalf_of 保留执行身份；支持 waiting_input、取消和重试。只读投影。",
    attrs([
      ["id", "varchar", "收件箱项主键"],
      ["idempotency_key", "varchar", "幂等键"],
      ["agent_id", "varchar", "执行的 Agent"],
      ["instruction", "text", "下发指令"],
      ["output_mode", "varchar", "text/json"],
      ["timeout_ms", "int", "超时毫秒"],
      ["source_kind", "varchar", "事件来源类型"],
      ["source_ref", "varchar", "事件来源引用"],
      ["execute_as", "varchar", "执行身份"],
      ["on_behalf_of", "varchar", "代表主体"],
      ["input", "text", "输入，JSON 文本"],
      ["status", "varchar", "收件箱项状态"],
      ["attempt", "int", "尝试次数"],
      ["session_id", "varchar", "Agent Session"],
      ["agent_run_id", "varchar", "Agent Run"],
      ["question", "text", "等待人工补充的问题，JSON 文本"],
      ["result", "text", "结果，JSON 文本"],
      ["error", "text", "错误"],
      ["created_at", "timestamp", "创建时间"],
      ["updated_at", "timestamp", "更新时间"],
      ["completed_at", "timestamp", "完成时间"],
    ]),
  ),
];

const praxisRelationships: Record<string, Record<string, string>> = {
  workflow_run_workflow_case: { fromClass: "workflow_run", toClass: "workflow_case", fromField: "id", toField: "run_id", desc: "拥有统一工作单" },
  workflow_run_steps: { fromClass: "workflow_run", toClass: "step_run", fromField: "id", toField: "run_id", desc: "兼容步骤投影" },
  workflow_run_nodes: { fromClass: "workflow_run", toClass: "node_instance", fromField: "id", toField: "run_id", desc: "包含节点实例" },
  workflow_run_transitions: { fromClass: "workflow_run", toClass: "node_transition", fromField: "id", toField: "run_id", desc: "包含节点迁移" },
  workflow_run_work_items: { fromClass: "workflow_run", toClass: "work_item", fromField: "id", toField: "run_id", desc: "包含工作项" },
  workflow_run_artifacts: { fromClass: "workflow_run", toClass: "artifact", fromField: "id", toField: "run_id", desc: "包含产出物" },
  node_instance_work_items: { fromClass: "node_instance", toClass: "work_item", fromField: "id", toField: "node_instance_id", desc: "展开工作项" },
  node_instance_artifacts: { fromClass: "node_instance", toClass: "artifact", fromField: "id", toField: "node_instance_id", desc: "产生产出物" },
  node_instance_outgoing_transitions: { fromClass: "node_instance", toClass: "node_transition", fromField: "id", toField: "from_instance_id", desc: "产生有向迁移" },
  work_item_artifacts: { fromClass: "work_item", toClass: "artifact", fromField: "id", toField: "work_item_id", desc: "产生产出物" },
  workflow_run_approvals: { fromClass: "workflow_run", toClass: "approval_decision", fromField: "id", toField: "run_id", desc: "包含人工决定" },
  step_run_approvals: { fromClass: "step_run", toClass: "approval_decision", fromField: "id", toField: "step_id", desc: "兼容步骤决定" },
  workflow_run_model_decisions: { fromClass: "workflow_run", toClass: "model_decision", fromField: "id", toField: "run_id", desc: "包含模型决定" },
  step_run_model_decisions: { fromClass: "step_run", toClass: "model_decision", fromField: "id", toField: "step_id", desc: "兼容步骤模型决定" },
  workflow_run_contexts: { fromClass: "workflow_run", toClass: "context_assembly", fromField: "id", toField: "run_id", desc: "包含上下文装配" },
  step_run_contexts: { fromClass: "step_run", toClass: "context_assembly", fromField: "id", toField: "step_id", desc: "兼容步骤上下文" },
  workflow_run_assignments: { fromClass: "workflow_run", toClass: "assignment_request", fromField: "id", toField: "run_id", desc: "包含派单请求" },
  step_run_assignments: { fromClass: "step_run", toClass: "assignment_request", fromField: "id", toField: "step_id", desc: "兼容步骤派单" },
  workflow_run_agent_requests: { fromClass: "workflow_run", toClass: "agent_execution_request", fromField: "id", toField: "run_id", desc: "包含 Agent 执行请求" },
  node_instance_agent_requests: { fromClass: "node_instance", toClass: "agent_execution_request", fromField: "id", toField: "node_instance_id", desc: "节点 Agent 执行" },
  work_item_agent_requests: { fromClass: "work_item", toClass: "agent_execution_request", fromField: "id", toField: "work_item_id", desc: "工作项 Agent 执行" },
};

async function login(): Promise<string> {
  type TestCredential = { loginCode: string; password: string };
  const credentials = JSON.parse(
    process.env.ONTOMATO_PRINCIPAL_CREDENTIALS
      ?? process.env.E2E_PRINCIPAL_CREDENTIALS
      ?? "{}",
  ) as Record<string, TestCredential>;
  const loginCode = process.env.ONTOMATO_LOGIN_CODE ?? "univadmin";
  const credential = credentials[loginCode]
    ?? Object.values(credentials).find((item) => item.loginCode === loginCode);
  if (!credential?.password) throw new Error(`No local test credential for ${loginCode}`);
  const keyResponse = await fetch(`${javaBase}/api/auth/publicKey`);
  const keyBody = await keyResponse.json() as { success?: boolean; data?: { publicKey?: string } };
  const rawKey = keyBody.data?.publicKey?.trim();
  if (!keyResponse.ok || keyBody.success !== true || !rawKey) throw new Error("Unable to read local login key");
  const publicKey = rawKey.includes("BEGIN PUBLIC KEY")
    ? rawKey
    : `-----BEGIN PUBLIC KEY-----\n${rawKey}\n-----END PUBLIC KEY-----`;
  const encrypt = (value: string) => crypto.publicEncrypt(
    { key: publicKey, padding: crypto.constants.RSA_PKCS1_PADDING },
    Buffer.from(value, "utf8"),
  ).toString("base64");
  const response = await fetch(`${javaBase}/api/auth/doLogin`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({
      loginCode: encrypt(credential.loginCode),
      password: encrypt(credential.password),
      domainId,
    }),
  });
  const body = await response.json() as { success?: boolean; data?: { tk?: string } | string; message?: string };
  const token = typeof body.data === "object" && body.data ? body.data.tk : undefined;
  if (!response.ok || body.success !== true || !token) throw new Error(body.message ?? "Login failed");
  return token;
}

async function request<T>(
  path: string,
  token: string,
  method: "GET" | "POST" = "GET",
  body?: unknown,
): Promise<T> {
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method,
    headers: {
      tk: token,
      "x-ontomato-domain-id": domainId!,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
      "Accept-Language": process.env.ONTOMATO_LANGUAGE ?? "zh-CN",
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const parsed = await response.json() as { success?: boolean; data?: T; message?: string };
  if (!response.ok || parsed.success !== true) {
    throw new Error(`${path}: ${parsed.message ?? response.status}`);
  }
  return parsed.data as T;
}

async function main(): Promise<void> {
  const token = await login();
  const schema = await request<Record<string, any>>("/admin/getSchema", token);
  const config = await request<Record<string, any>>("/businessConfig/getConfig", token);
  const existingClassDefs = Array.isArray(schema.classDefs) ? schema.classDefs : [];
  const existingClassList = Array.isArray(schema.classList) ? schema.classList : [];
  const existingRelationships = schema.relationshipDefs && typeof schema.relationshipDefs === "object"
    ? schema.relationshipDefs
    : {};
  const nonPraxisRelationships = Object.fromEntries(
    Object.entries(existingRelationships).filter(([, relation]: [string, any]) =>
      relation
      && !LEDGER_CLASS_SET.has(relation.fromClass)
      && !LEDGER_CLASS_SET.has(relation.toClass)),
  );

  schema.classList = [
    ...existingClassList.filter((name: string) => !LEDGER_CLASS_SET.has(name)),
    ...LEDGER_CLASSES,
  ];
  schema.classDefs = [
    ...existingClassDefs.filter((definition: { name?: string }) => !LEDGER_CLASS_SET.has(definition.name ?? "")),
    ...praxisClassDefs,
  ];
  schema.relationshipDefs = { ...nonPraxisRelationships, ...praxisRelationships };
  if (!String(schema.datasetDesc ?? "").includes("Workflow v2 节点、工作项和产出物")) {
    schema.datasetDesc = `${schema.datasetDesc ?? ""}${schema.datasetDesc ? " " : ""}Praxis 账本采用 Workflow v2 节点、工作项和产出物模型；step_run 与 assignment_request 仅保留固定步骤兼容投影。`;
  }
  await request("/admin/setSchema", token, "POST", schema);

  const multi = config.multiDataSource as Record<string, any> | undefined;
  if (!multi) throw new Error("Current domain is not using multiDataSource");
  const businessRoutes = (multi.classes ?? []).filter((route: { sourceId?: string }) => route.sourceId !== "ledger");
  multi.classes = [
    ...businessRoutes,
    ...LEDGER_CLASSES.map((forOntoMap) => ({ sourceId: "ledger", forOntoMap })),
  ];
  await request("/businessConfig/useMultiDataSource", token, "POST", multi);

  const savedSchema = await request<Record<string, any>>("/admin/getSchema", token);
  const savedConfig = await request<Record<string, any>>("/businessConfig/getConfig", token);
  const ledgerRoutes = (savedConfig.multiDataSource?.classes ?? [])
    .filter((route: { sourceId?: string }) => route.sourceId === "ledger")
    .map((route: { forOntoMap: string }) => route.forOntoMap);
  const savedClassList = new Set<string>(savedSchema.classList ?? []);
  const savedClassDefs = new Set<string>(
    (savedSchema.classDefs ?? []).map((definition: { name?: string }) => definition.name),
  );
  const savedRelationships = savedSchema.relationshipDefs ?? {};
  const missingClassList = LEDGER_CLASSES.filter((name) => !savedClassList.has(name));
  const missingClassDefs = LEDGER_CLASSES.filter((name) => !savedClassDefs.has(name));
  const missingRoutes = LEDGER_CLASSES.filter((name) => !ledgerRoutes.includes(name));
  const missingRelationships = Object.keys(praxisRelationships)
    .filter((name) => !(name in savedRelationships));
  const ledgerSource = (savedConfig.multiDataSource?.dataSources ?? [])
    .find((source: { id?: string }) => source.id === "ledger");
  assert.equal(savedConfig.dataAdapter, "multi", "dataAdapter is not multi");
  assert.equal(ledgerSource?.readOnly, true, "ledger source must be read-only");
  assert.ok(ledgerSource?.adapterType && ledgerSource.adapterType !== "multi", "ledger source adapterType is invalid");
  assert.deepEqual(missingClassList, [], "saved schema is missing Praxis classes");
  assert.deepEqual(missingClassDefs, [], "saved schema is missing Praxis class definitions");
  assert.deepEqual(missingRoutes, [], "saved adapter is missing Praxis ledger routes");
  assert.deepEqual(missingRelationships, [], "saved schema is missing Praxis relationships");
  console.log(JSON.stringify({
    domainId,
    dataAdapter: savedConfig.dataAdapter,
    ledgerSource: {
      id: ledgerSource.id,
      adapterType: ledgerSource.adapterType,
      readOnly: ledgerSource.readOnly,
    },
    praxisClasses: [...savedClassList].filter((name: string) => LEDGER_CLASS_SET.has(name)),
    ledgerRoutes,
    relationships: Object.keys(savedRelationships).filter((name: string) =>
      name in praxisRelationships),
    verified: {
      classes: LEDGER_CLASSES.length,
      relationships: Object.keys(praxisRelationships).length,
    },
  }, null, 2));
}

await main();
