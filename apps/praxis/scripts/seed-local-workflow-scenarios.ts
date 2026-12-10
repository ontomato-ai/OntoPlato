import crypto from "node:crypto";
import "dotenv/config";
import pg from "pg";

type CompletionPolicy =
  | "singleImmediate"
  | "all"
  | "any"
  | { kind: "quorum"; count: number };

interface ScenarioWorkflow {
  id: string;
  name: string;
  description: string;
  definition: Record<string, unknown>;
}

const javaBase = (process.env.ONTOMATO_BASE_URL ?? "http://127.0.0.1:8080").replace(/\/+$/, "");
const domainId = process.env.ONTOMATO_DOMAIN_ID;
const productDatabaseUrl =
  process.env.DATABASE_URL
  ?? "postgresql://data_agent:data_agent@127.0.0.1:5432/data_agent";
const workflowDatabaseUrl =
  process.env.WORKFLOW_DATABASE_URL
  ?? `postgresql://${process.env.POSTGRE_USER_NAME ?? "data_agent"}:${encodeURIComponent(
    process.env.POSTGRE_PASSWORD ?? "data_agent",
  )}@${process.env.POSTGRE_HOST ?? "127.0.0.1"}:${process.env.POSTGRE_PORT ?? "5432"}/datarag`;

if (!domainId) throw new Error("ONTOMATO_DOMAIN_ID is required");
for (const [name, value] of Object.entries({ ONTOMATO_BASE_URL: javaBase, DATABASE_URL: productDatabaseUrl })) {
  const host = new URL(value).hostname;
  if (!["127.0.0.1", "localhost", "::1"].includes(host) && process.env.PRAXIS_ALLOW_REMOTE_SCENARIO_SEED !== "1") {
    throw new Error(`${name} must be local; set PRAXIS_ALLOW_REMOTE_SCENARIO_SEED=1 only if that is intentional`);
  }
}

const ACTIONS = {
  human: "praxis_demo_human",
  service: "praxis_demo_service",
  agent: "praxis_demo_agent",
} as const;
const FUNCTION_ID = "fun_praxis_demo";
export const TRIGGER_PREFIX = "Praxis Trigger 示例 · ";
export const TRIGGER_WORKFLOWS = {
  autoThenHuman: "praxis_scenario_trigger_fixed",
  humanFirst: "praxis_scenario_one",
} as const;
export const SCENARIO_TRIGGERS = [
  {
    key: "schedule-auto",
    title: "01 定时启动：自动同步后人工确认",
    description: "Schedule 启动工作流，服务节点以 Trigger.executor 身份执行，随后进入 HR 人工确认。",
    source: { kind: "schedule" },
    frequency: { kind: "daily", time: "09:00" },
    workflowId: TRIGGER_WORKFLOWS.autoThenHuman,
    requester: "staff01",
    executorLoginCode: "univadmin",
    inputs: { "trigger-sync": { source: "schedule-auto" } },
    variables: { scenario: "schedule-auto" },
  },
  {
    key: "schedule-human",
    title: "02 定时启动：直接进入人工待办",
    description: "Schedule 只负责创建 Run，工作流首节点是人工办理，不要求 Trigger 先执行自动服务节点。",
    source: { kind: "schedule" },
    frequency: { kind: "daily", time: "09:30" },
    workflowId: TRIGGER_WORKFLOWS.humanFirst,
    requester: "staff01",
    executorLoginCode: "univadmin",
    inputs: { "single-check": { check: "schedule-human-first" } },
    variables: { scenario: "schedule-human-first" },
  },
  {
    key: "queue",
    title: "03 Queue 事件：按员工保序后人工确认",
    description: "Queue 事件按 employeeId 保序、maxConcurrency=1；事件载荷注入 variables.event，全部完成前下一事件不得启动。",
    source: {
      kind: "event",
      ingress: {
        kind: "rabbitmq",
        host: "127.0.0.1",
        port: 5672,
        vhost: "/",
        username: "ontomato",
        password: "ontomato",
        queue: "praxis-trigger-demo-queue",
        declareQueue: true,
        eventTypes: ["employee.review.requested"],
      },
      orderingKey: "/employeeId",
      maxConcurrency: 1,
    },
    frequency: { kind: "event" },
    workflowId: TRIGGER_WORKFLOWS.autoThenHuman,
    requester: "staff01",
    executorLoginCode: "univadmin",
    inputs: { "trigger-sync": { source: "queue-event" } },
    variables: { scenario: "queue-event" },
  },
  {
    key: "http",
    title: "04 HTTP 事件：并发启动后人工确认",
    description: "HTTP Service 事件没有队列顺序约束，可并发为每个事件创建独立 Workflow Run。",
    source: {
      kind: "event",
      ingress: { kind: "http", eventTypes: ["employee.review.requested"] },
      maxConcurrency: 2,
    },
    frequency: { kind: "event" },
    workflowId: TRIGGER_WORKFLOWS.autoThenHuman,
    requester: "staff01",
    executorLoginCode: "univadmin",
    inputs: { "trigger-sync": { source: "http-event" } },
    variables: { scenario: "http-event" },
  },
  {
    key: "domain-event",
    title: "05 领域事件：启动流程后人工确认",
    description: "业务对象领域事件通过统一事件入口启动工作流，事件 id 同时作为触发幂等键。",
    source: {
      kind: "event",
      ingress: { kind: "platform", eventTypes: ["domain.event"] },
    },
    frequency: { kind: "event" },
    workflowId: TRIGGER_WORKFLOWS.autoThenHuman,
    requester: "staff01",
    executorLoginCode: "univadmin",
    inputs: { "trigger-sync": { source: "domain-event" } },
    variables: { scenario: "domain-event" },
  },
  {
    key: "agent-signal",
    title: "06 Agent 信号：启动流程后人工确认",
    description: "Agent 的完成或待办信号通过统一事件入口启动工作流，人工节点负责最终确认。",
    source: {
      kind: "event",
      ingress: { kind: "platform", eventTypes: ["agent.signal"] },
    },
    frequency: { kind: "event" },
    workflowId: TRIGGER_WORKFLOWS.autoThenHuman,
    requester: "staff01",
    executorLoginCode: "univadmin",
    inputs: { "trigger-sync": { source: "agent-signal" } },
    variables: { scenario: "agent-signal" },
  },
] as const;

/** Non-workflow activation targets kept in the local Trigger maintenance page. */
export const TARGET_TRIGGERS = [
  {
    key: "action-target",
    title: "07 手动启动：执行 Action",
    description: "启动目标为 Action；手动运行 Trigger 时直接执行自动动作，不创建 Workflow Run。",
    source: { kind: "manual" },
    frequency: { kind: "daily", time: "10:00" },
    targetKind: "action",
    executorLoginCode: "univadmin",
  },
  {
    key: "agent-mailbox-target",
    title: "08 手动启动：投递 AgentMailbox",
    description: "启动目标为 AgentMailbox；手动运行 Trigger 时把明确指令投递给指定 Agent。",
    source: { kind: "manual" },
    frequency: { kind: "daily", time: "10:30" },
    targetKind: "agentMailbox",
    executorLoginCode: "staff01",
  },
] as const;

type TestCredential = { loginCode: string; password: string };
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

async function login(): Promise<string> {
  const credential = requireAdminCredential();
  const publicKeyResponse = await fetch(`${javaBase}/api/auth/publicKey`);
  const publicKeyBody = await publicKeyResponse.json() as {
    success?: boolean;
    message?: string;
    data?: { publicKey?: string };
  };
  const rawKey = publicKeyBody.data?.publicKey?.trim();
  if (!publicKeyResponse.ok || publicKeyBody.success !== true || !rawKey) {
    throw new Error(`Unable to read login key: ${publicKeyBody.message ?? publicKeyResponse.status}`);
  }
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
  const body = await response.json() as {
    success?: boolean;
    message?: string;
    data?: { tk?: string } | string;
  };
  const token = typeof body.data === "object" && body.data ? body.data.tk : undefined;
  if (!response.ok || body.success !== true || !token) {
    throw new Error(`Local scenario seed login failed: ${body.message ?? response.status}`);
  }
  return token;
}

async function javaPost<T>(path: string, body: unknown, token: string): Promise<T> {
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      tk: token,
      "Accept-Language": process.env.ONTOMATO_LANGUAGE ?? "zh-CN",
    },
    body: JSON.stringify(body),
  });
  const parsed = await response.json() as { success?: boolean; message?: string; data?: T };
  if (!response.ok || parsed.success !== true) {
    throw new Error(`${path}: ${parsed.message ?? response.status}`);
  }
  return parsed.data as T;
}

async function javaPostRaw<T>(
  path: string,
  body: unknown,
  token: string,
  headers: Record<string, string> = {},
): Promise<T> {
  const response = await fetch(`${javaBase}/api/data-query${path}`, {
    method: "POST",
    headers: {
      "content-type": "application/json",
      tk: token,
      "Accept-Language": process.env.ONTOMATO_LANGUAGE ?? "zh-CN",
      ...headers,
    },
    body: JSON.stringify(body),
  });
  const parsed = await response.json() as T & { error?: { message?: string } };
  if (!response.ok || (parsed as { success?: boolean }).success === false) {
    throw new Error(`${path}: ${parsed.error?.message ?? (parsed as { message?: string }).message ?? response.status}`);
  }
  return parsed;
}

async function ensureNoopActions(): Promise<void> {
  const client = new pg.Client({ connectionString: workflowDatabaseUrl });
  await client.connect();
  const now = Date.now();
  const code = "# ontomato-python:2\nfrom query_runtime import parameters\nprint('done')\n";
  try {
    await client.query("BEGIN");
    await client.query(
      `INSERT INTO function
         (id, name, origin, description, operation, parameters, return_def, code, logic,
          class_names, create_timestamp, modify_timestamp, domain_id, query_package, created_by,
          published, files, frozen_write_classes)
       VALUES ($1,$2,'USER',$3,'OPERATION_WRITE','[]',$4,$5,$6,NULL,$7,$7,$8,NULL,'univadmin',
               true,$9,'[]')
       ON CONFLICT (id) DO UPDATE SET
         name=excluded.name, description=excluded.description, code=excluded.code,
         modify_timestamp=excluded.modify_timestamp, files=excluded.files, published=true,
         frozen_write_classes='[]'`,
      [
        FUNCTION_ID,
        "Praxis 本地场景空动作",
        "只用于本地流程图形演示，不写入任何业务数据。",
        JSON.stringify({ isVoid: true, classNames: [] }),
        code,
        "Returns a fixed result without touching business data.",
        now,
        domainId,
        JSON.stringify([{ path: "main.py", content: code }]),
      ],
    );
    for (const [id, name] of [
      [ACTIONS.human, "Praxis 场景 · 人工办理"],
      [ACTIONS.service, "Praxis 场景 · 自动节点"],
      [ACTIONS.agent, "Praxis 场景 · Agent 执行"],
    ] as const) {
      await client.query(
        `INSERT INTO action
           (id, name, description, origin, function_id, code_segments, business_meaning,
            code_hash, explanation_version, status, class_names, submission_criteria, target,
            domain_id, create_timestamp, modify_timestamp, created_by, reviewed_by,
            approval_mode, brief, coauthor_ids, adopted)
         VALUES ($1,$2,$3,'USER',$4,'[]',NULL,$5,1,'PUBLISHED',NULL,NULL,NULL,$6,$7,$7,
                 'univadmin','univadmin','auto',NULL,NULL,true)
         ON CONFLICT (id) DO UPDATE SET
           name=excluded.name, description=excluded.description, function_id=excluded.function_id,
           status='PUBLISHED', modify_timestamp=excluded.modify_timestamp, adopted=true`,
        [
          id,
          name,
          "本地流程图形演示夹具；执行时只返回固定结果。",
          FUNCTION_ID,
          crypto.createHash("sha256").update(`${code}:${id}`).digest("hex"),
          domainId,
          now,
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

async function resolveAgentId(): Promise<string> {
  const client = new pg.Client({ connectionString: productDatabaseUrl });
  await client.connect();
  try {
    const configured = process.env.PRAXIS_LOCAL_SCENARIO_AGENT_ID?.trim();
    const result = await client.query<{ id: string }>(
      `SELECT id FROM public.assistant_agents
       WHERE domain_id=$1 AND enabled
         ${configured ? "AND id::text=$2" : ""}
       ORDER BY name, id LIMIT 1`,
      configured ? [domainId, configured] : [domainId],
    );
    const id = result.rows[0]?.id;
    if (!id) throw new Error(`No enabled Agent found in domain ${domainId}`);
    return id;
  } finally {
    await client.end();
  }
}

async function resolveUserIds(loginCodes: string[]): Promise<Map<string, string>> {
  const client = new pg.Client({ connectionString: workflowDatabaseUrl });
  await client.connect();
  try {
    const rows = await client.query<{ id: string; login_code: string }>(
      "SELECT id,login_code FROM public.sys_user WHERE login_code = ANY($1::text[]) AND active=1",
      [loginCodes],
    );
    const resolved = new Map(rows.rows.map((row) => [row.login_code, row.id]));
    for (const loginCode of loginCodes) {
      if (!resolved.has(loginCode)) throw new Error(`No active local user ${loginCode}`);
    }
    return resolved;
  } finally {
    await client.end();
  }
}

async function ensureLocalAgentUse(agentId: string): Promise<void> {
  const client = new pg.Client({ connectionString: workflowDatabaseUrl });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query(
      `INSERT INTO sys_post
         (id,post_name,post_type,full_data,post_desc,sort,parent_id,create_time,modify_time,domain_id)
       VALUES ('praxis_local_agent_scenario_policy','Praxis 本地 Agent 场景策略',3,0,
               '允许本地流程场景中的业务角色调用所选 Agent',0,NULL,now(),now(),$1)
       ON CONFLICT (id) DO UPDATE SET
         post_name=excluded.post_name,post_type=3,post_desc=excluded.post_desc,
         modify_time=now(),domain_id=excluded.domain_id`,
      [domainId],
    );
    await client.query(
      `INSERT INTO sys_role_post_rlt
         (id,role_id,post_id,post_type,create_time,modify_time)
       SELECT 'praxis_local_agent_scenario:' || r.id,r.id,
              'praxis_local_agent_scenario_policy',3,now(),now()
         FROM sys_role r
        WHERE r.domain_id=$1
          AND r.role_name IN ('admin','STAFF','HR_SPECIALIST','DEPT_LEADER')
       ON CONFLICT (id) DO NOTHING`,
      [domainId],
    );
    await client.query(
      `INSERT INTO object_policy_grant
         (domain_id,policy_id,target_kind,target_key,verb,scope)
       VALUES ($1,'praxis_local_agent_scenario_policy','AGENT',$2,'USE','null'::jsonb)
       ON CONFLICT DO NOTHING`,
      [domainId, agentId],
    );
    await client.query(
      `DELETE FROM object_policy_grant
        WHERE domain_id=$1
          AND policy_id='praxis_local_agent_scenario_policy'
          AND target_kind='ACTION' AND target_key=$2 AND verb='EXECUTE'
          AND scope='null'::jsonb`,
      [domainId, ACTIONS.service],
    );
    await client.query(
      `INSERT INTO object_policy_grant
         (domain_id,policy_id,target_kind,target_key,verb,scope)
       VALUES ($1,'praxis_local_agent_scenario_policy','ACTION',$2,'EXECUTE','{"kind":"all"}'::jsonb)
       ON CONFLICT DO NOTHING`,
      [domainId, ACTIONS.service],
    );
    await client.query(
      `INSERT INTO management_policy_group(domain_id,policy_id,group_id,access)
       SELECT DISTINCT $1,rp.post_id,'members','READ'
         FROM sys_role r
         JOIN sys_role_post_rlt rp ON rp.role_id=r.id AND rp.post_type=1
        WHERE r.domain_id=$1
          AND r.role_name IN ('admin','STAFF','HR_SPECIALIST','DEPT_LEADER')
       ON CONFLICT (domain_id,policy_id,group_id) DO NOTHING`,
      [domainId],
    );
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK");
    throw error;
  } finally {
    await client.end();
  }
}

async function resetSeededWorkflows(ids: string[], token: string): Promise<void> {
  const productClient = new pg.Client({ connectionString: workflowDatabaseUrl });
  const ledgerClient = new pg.Client({ connectionString: productDatabaseUrl });
  await productClient.connect();
  await ledgerClient.connect();
  try {
    const existing = await productClient.query<{ id: string }>(
      "SELECT id FROM workflow WHERE domain_id=$1 AND id = ANY($2::text[])",
      [domainId, ids],
    );
    const existingIds = existing.rows.map((row) => row.id);
    if (existingIds.length === 0) return;
    for (const id of existingIds) {
      await javaPost("/workflow/deactivate", { id }, token).catch(() => undefined);
    }
    const schema = `ledger_${domainId!.replace(/[^A-Za-z0-9_]/g, "_")}`;
    const quoted = `"${schema.replaceAll("\"", "\"\"")}"`;
    await ledgerClient.query(
      `DELETE FROM ${quoted}."_workflow_run" WHERE template_ref = ANY($1::text[])`,
      [existingIds.map((id) => `workflow:${id}`)],
    );
    await productClient.query("BEGIN");
    await productClient.query("DELETE FROM workflow_version WHERE workflow_id = ANY($1::text[])", [existingIds]);
    await productClient.query("DELETE FROM workflow_event WHERE workflow_id = ANY($1::text[])", [existingIds]);
    await productClient.query("DELETE FROM workflow WHERE id = ANY($1::text[])", [existingIds]);
    await productClient.query("COMMIT");
  } catch (error) {
    await productClient.query("ROLLBACK").catch(() => undefined);
    throw error;
  } finally {
    await productClient.end();
    await ledgerClient.end();
  }
}

async function resetScenarioTriggers(): Promise<void> {
  const client = new pg.Client({ connectionString: workflowDatabaseUrl });
  await client.connect();
  try {
    await client.query("BEGIN");
    const existing = await client.query<{ id: string }>(
      "SELECT id FROM trigger_def WHERE domain_id=$1 AND title LIKE $2",
      [domainId, `${TRIGGER_PREFIX}%`],
    );
    const ids = existing.rows.map((row) => row.id);
    if (ids.length > 0) {
      await client.query("DELETE FROM trigger_run WHERE task_id = ANY($1::text[])", [ids]);
      await client.query("DELETE FROM trigger_def WHERE id = ANY($1::text[])", [ids]);
    }
    await client.query("COMMIT");
  } catch (error) {
    await client.query("ROLLBACK").catch(() => undefined);
    throw error;
  } finally {
    await client.end();
  }
}

async function seedScenarioTriggers(token: string, agentId: string): Promise<Array<{
  key: string;
  id: string;
  title: string;
  targetKind: "workflow" | "action" | "agentMailbox";
}>> {
  const executorIds = await resolveUserIds(
    [...new Set([
      ...SCENARIO_TRIGGERS.map((trigger) => trigger.executorLoginCode),
      ...TARGET_TRIGGERS.map((trigger) => trigger.executorLoginCode),
    ])],
  );
  const seeded: Array<{
    key: string;
    id: string;
    title: string;
    targetKind: "workflow" | "action" | "agentMailbox";
  }> = [];
  for (const trigger of SCENARIO_TRIGGERS) {
    const title = `${TRIGGER_PREFIX}${trigger.title}`;
    const triggerId = crypto.randomUUID();
    const created = await javaPostRaw<{ id: string }>("/platform/triggers", {
      title,
      description: trigger.description,
      content: {
        source: trigger.source,
        activation: {
          kind: "workflow",
          id: trigger.workflowId,
          requester: trigger.requester,
          inputs: trigger.inputs,
          variables: trigger.variables,
        },
      },
      frequency: trigger.frequency,
      timeZone: "Asia/Shanghai",
      notifyEmail: null,
      executorId: executorIds.get(trigger.executorLoginCode),
    }, token, { "Idempotency-Key": triggerId });
    seeded.push({ key: trigger.key, id: created.id ?? triggerId, title, targetKind: "workflow" });
  }
  for (const trigger of TARGET_TRIGGERS) {
    const title = `${TRIGGER_PREFIX}${trigger.title}`;
    const triggerId = crypto.randomUUID();
    const activation = trigger.targetKind === "action"
      ? {
          kind: "action",
          id: ACTIONS.service,
          parameters: {},
        }
      : {
          kind: "agentMailbox",
          id: agentId,
          instruction:
            "读取当前员工的本地测试待办，检查是否存在需要处理的信息，并返回简要处理结论。",
          outputMode: "text",
          timeoutMs: 90_000,
          input: { purpose: "local-trigger-target-agent-mailbox" },
          executeAs: "staff01",
          onBehalfOf: "staff01",
        };
    const created = await javaPostRaw<{ id: string }>("/platform/triggers", {
      title,
      description: trigger.description,
      content: {
        source: trigger.source,
        activation,
      },
      frequency: trigger.frequency,
      timeZone: "Asia/Shanghai",
      notifyEmail: null,
      executorId: executorIds.get(trigger.executorLoginCode),
    }, token, { "Idempotency-Key": triggerId });
    seeded.push({
      key: trigger.key,
      id: created.id ?? triggerId,
      title,
      targetKind: trigger.targetKind,
    });
  }
  return seeded;
}

function actor(
  expansion: Record<string, unknown>,
  eligible: Record<string, unknown>,
  options: {
    multiplicity?: "single" | "perUnit";
    dispatch?: "assign" | "preset" | "claim";
    selector?: Record<string, unknown>;
    timing?: "onRunCreate" | "onEnter" | "onClaim";
  } = {},
): Record<string, unknown> {
  return {
    expansion,
    multiplicity: options.multiplicity ?? (expansion.kind === "none" ? "single" : "perUnit"),
    eligible,
    dispatch: options.dispatch ?? "assign",
    selector: options.selector ?? { kind: "none" },
    timing: options.timing ?? "onEnter",
  };
}

function task(
  id: string,
  name: string,
  options: {
    performer?: "human" | "service" | "agent";
    actor?: Record<string, unknown> | null;
    completionPolicy?: CompletionPolicy;
    executionIdentity?: string | Record<string, unknown>;
    roleCode?: string;
    input?: Record<string, unknown>;
    agentInstruction?: string;
    agentOutputMode?: "text" | "json";
    joinPolicy?: "all" | "any";
    waitSeconds?: number;
  } = {},
  agentId?: string,
): Record<string, unknown> {
  const performer = options.performer ?? "human";
  return {
    kind: "task",
    id,
    name,
    capability: `action:${ACTIONS[performer]}`,
    performer,
    actor: performer === "human" || performer === "agent" ? options.actor ?? null : null,
    ...(performer === "agent"
      ? {
          agent: {
            id: agentId,
            instruction: options.agentInstruction ?? "按节点输入完成工作项并返回 JSON。",
            outputMode: options.agentOutputMode ?? "json",
            timeoutMs: 120_000,
          },
        }
      : {}),
    invocationMode: performer === "human" ? "manual" : "automatic",
    executionIdentity:
      options.executionIdentity
      ?? (performer === "human" ? "actor" : performer === "agent" ? "requester" : "triggerExecutor"),
    startPolicy: "onEnter",
    completionPolicy: options.completionPolicy ?? "all",
    ...(options.joinPolicy ? { joinPolicy: options.joinPolicy } : {}),
    authorization: options.roleCode ? { roleCode: options.roleCode, scope: "all" } : {},
    input: options.input ?? {},
    ...(options.waitSeconds
      ? {
          capability: "wait:timer",
          wait: { durationSeconds: options.waitSeconds },
          completionPolicy: "singleImmediate",
        }
      : {}),
  };
}

function flow(
  id: string,
  name: string,
  description: string,
  nodes: Record<string, unknown>[],
  transitions: Record<string, unknown>[],
  startNode = String(nodes[0]?.id),
): ScenarioWorkflow {
  return {
    id,
    name: `Praxis 示例 · ${name}`,
    description,
    definition: {
      schema: "ontomato.workflow.v2",
      ref: `workflow:${id}`,
      version: 1,
      startNode,
      nodes,
      transitions,
    },
  };
}

function completed(from: string, to: string, extra: Record<string, unknown> = {}): Record<string, unknown> {
  return { from, to, outcome: "completed", priority: 0, isDefault: true, ...extra };
}

export function scenarios(agentId: string): ScenarioWorkflow[] {
  const principal = { kind: "principal", id: "univadmin" };
  const staff = { kind: "role", roleCode: "STAFF" };
  const hr = { kind: "role", roleCode: "HR_SPECIALIST" };
  const leader = { kind: "role", roleCode: "DEPT_LEADER" };

  return [
    flow(
      "praxis_business_task_order",
      "00 任务工单主流程",
      "项目经理创建有预算的任务单；负责人澄清并评估成本；下单人、项目经理和双方三级部门负责人全部通过后排队；负责人启动并执行，提单人和项目经理验收。预算、成本汇总、子单关闭和锁定由业务 Action/领域规则保证。",
      [
        task("create-task-order", "项目经理创建任务单", {
          actor: actor({ kind: "none" }, leader, { dispatch: "preset", timing: "onRunCreate" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
          input: {
            fields: ["任务简称", "任务类型", "任务要求", "附件", "期望截止日期", "资源类型", "资源提供组", "计划负责人"],
            projectRules: ["创建人有项目权限", "项目可用预算 > 0"],
          },
        }, agentId),
        task("clarify-estimate", "负责人澄清需求并评估成本", {
          actor: actor({ kind: "none" }, staff, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
          input: {
            updates: ["需求沟通时间", "计划完成时间", "成本评估结论"],
            rules: ["成本评估不得超过项目可用预算"],
          },
        }, agentId),
        task("requester-approval", "下单人审批", {
          actor: actor({ kind: "none" }, { kind: "requester" }, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
        }, agentId),
        task("pm-approval", "项目经理审批成本", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
          input: { review: ["成本评估结论", "项目可用预算"] },
        }, agentId),
        task("requester-dept-approval", "下单人三级部门负责人审批", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("owner-dept-approval", "负责人三级部门负责人审批", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("queue-task-order", "确认成本并进入排队", {
          performer: "service",
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          joinPolicy: "all",
          roleCode: "admin",
        }, agentId),
        task("start-task-order", "负责人启动任务", {
          actor: actor({ kind: "none" }, staff, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
        }, agentId),
        task("execute-task-order", "执行任务并维护执行记录", {
          actor: actor({ kind: "none" }, staff, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
          input: {
            mutableWork: ["增加成员", "拆分子任务", "使用服务资源", "使用零工资源", "日报", "完成说明", "资料地址"],
            closeGuards: ["子任务未关闭不可提交", "服务单未关闭不可提交", "零工单未关闭不可提交"],
            costRules: ["已发生成本实时汇总", "子单不得超过任务可用预算"],
          },
        }, agentId),
        task("requester-acceptance", "提单人验收", {
          actor: actor({ kind: "none" }, { kind: "requester" }, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
        }, agentId),
        task("pm-acceptance", "项目经理验收", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("complete-task-order", "完成并锁定任务单", {
          performer: "service",
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          joinPolicy: "all",
          roleCode: "admin",
          input: {
            updates: ["实际完成时间", "锁定执行字段"],
            rules: ["锁定后只允许追加成本后评估记录"],
          },
        }, agentId),
      ],
      [
        completed("create-task-order", "clarify-estimate"),
        completed("clarify-estimate", "requester-approval"),
        completed("clarify-estimate", "pm-approval"),
        completed("clarify-estimate", "requester-dept-approval"),
        completed("clarify-estimate", "owner-dept-approval"),
        completed("requester-approval", "queue-task-order"),
        completed("pm-approval", "queue-task-order"),
        completed("requester-dept-approval", "queue-task-order"),
        completed("owner-dept-approval", "queue-task-order"),
        {
          from: "requester-approval",
          to: "clarify-estimate",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
        {
          from: "pm-approval",
          to: "clarify-estimate",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
        {
          from: "requester-dept-approval",
          to: "clarify-estimate",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
        {
          from: "owner-dept-approval",
          to: "clarify-estimate",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
        completed("queue-task-order", "start-task-order"),
        completed("start-task-order", "execute-task-order"),
        completed("execute-task-order", "requester-acceptance"),
        completed("requester-acceptance", "pm-acceptance"),
        {
          from: "requester-acceptance",
          to: "execute-task-order",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
        completed("pm-acceptance", "complete-task-order"),
        {
          from: "pm-acceptance",
          to: "execute-task-order",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
      ],
      "create-task-order",
    ),
    flow(
      "praxis_scenario_one",
      "01 单人承办",
      "one：一个节点固定生成一个工作项，预设给明确主体。用于观察最小可运行流程。",
      [
        task("single-check", "管理员核对", {
          actor: actor({ kind: "none" }, principal, { dispatch: "preset", timing: "onRunCreate" }),
          completionPolicy: "singleImmediate",
          roleCode: "admin",
          input: { check: "basic-profile" },
        }, agentId),
        task("single-publish", "管理员确认结果", {
          actor: actor({ kind: "none" }, principal, { dispatch: "preset", timing: "onEnter" }),
          completionPolicy: "singleImmediate",
          roleCode: "admin",
        }, agentId),
      ],
      [completed("single-check", "single-publish")],
    ),
    flow(
      "praxis_scenario_pool",
      "02 角色池领取",
      "pool：只生成一个可领取工作项，同角色成员先到先得，领取后才固定承办人。",
      [
        task("pool-claim", "值班人员领取", {
          actor: actor({ kind: "none" }, staff, { dispatch: "claim", timing: "onClaim" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
        }, agentId),
      ],
      [],
    ),
    flow(
      "praxis_scenario_all",
      "03 全员逐人办理",
      "all：按角色成员展开，每位员工生成独立工作项；所有工作项完成后节点才完成。",
      [
        task("all-ack", "员工确认本人信息", {
          actor: actor({ kind: "actors" }, staff, { dispatch: "assign", timing: "onEnter" }),
          completionPolicy: "all",
          roleCode: "STAFF",
          input: { fields: ["name", "phone", "title"] },
        }, agentId),
        task("all-summary", "HR 汇总完成情况", {
          actor: actor({ kind: "none" }, hr, { dispatch: "assign", timing: "onEnter" }),
          completionPolicy: "all",
          roleCode: "HR_SPECIALIST",
        }, agentId),
      ],
      [completed("all-ack", "all-summary")],
    ),
    flow(
      "praxis_scenario_hr_rework",
      "04 员工核对、HR 逐项验收与退回",
      "perItem + perOutcome：员工按记录逐项核对，HR 按员工产出逐项验收；只有被退回的产出回到对应员工返工。",
      [
        task("employee-check", "员工核对本人信息", {
          actor: actor({ kind: "items", source: "items" }, { kind: "itemOwner" }),
          completionPolicy: "all",
          roleCode: "STAFF",
          input: { fields: ["name", "phone", "title"] },
        }, agentId),
        task("hr-review", "HR 逐项验收", {
          actor: actor(
            { kind: "outcomes", sourceNode: "employee-check", selection: "all" },
            hr,
          ),
          completionPolicy: "all",
          roleCode: "HR_SPECIALIST",
        }, agentId),
        task("employee-rework", "员工修改被退回信息", {
          actor: actor(
            { kind: "outcomes", sourceNode: "hr-review", selection: "rejected" },
            { kind: "outcomeOwner" },
          ),
          completionPolicy: "all",
          roleCode: "STAFF",
        }, agentId),
      ],
      [
        completed("employee-check", "hr-review"),
        {
          from: "hr-review",
          to: "employee-rework",
          outcome: "rejected",
          priority: 0,
          isDefault: false,
        },
      ],
    ),
    flow(
      "praxis_scenario_selector",
      "05 规则与 Agent 选人",
      "selector：规则或 Agent 只负责从候选范围里选人，实际 WorkItem 仍由被选中的人执行。",
      [
        task("rule-select", "规则选出负责人", {
          actor: actor({ kind: "none" }, leader, {
            dispatch: "assign",
            selector: { kind: "rule", metricViewId: "praxis-demo-reviewer-metric", metricRevision: "1" },
          }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("agent-select", "Agent 从候选范围选人", {
          actor: actor({ kind: "none" }, leader, {
            dispatch: "assign",
            selector: {
              kind: "agent",
              agentId,
              instruction: "阅读候选人的职责和当前负载，只返回一个候选人。",
            },
          }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("selector-confirm", "被选负责人办理", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
      ],
      [completed("rule-select", "agent-select"), completed("agent-select", "selector-confirm")],
    ),
    flow(
      "praxis_scenario_trigger_fixed",
      "06 Trigger 固定步骤后转人工",
      "Trigger.executor：首节点是自动服务节点，以触发执行人身份运行；完成后进入人工确认。",
      [
        task("trigger-sync", "同步外部数据", {
          performer: "service",
          executionIdentity: "triggerExecutor",
          completionPolicy: "singleImmediate",
          roleCode: "admin",
        }, agentId),
        task("trigger-confirm", "HR 确认同步结果", {
          actor: actor({ kind: "none" }, hr, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
        }, agentId),
      ],
      [completed("trigger-sync", "trigger-confirm")],
    ),
    flow(
      "praxis_scenario_agent_performer",
      "07 Agent 执行工作项后转人工发布",
      "agent performer：Agent 真正执行工作项并输出 JSON，下游人工节点继续发布或确认。",
      [
        task("agent-draft", "Agent 起草材料", {
          performer: "agent",
          actor: actor({ kind: "none" }, principal, { dispatch: "preset", timing: "onRunCreate" }),
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          roleCode: "admin",
          agentInstruction:
            "根据输入起草材料。必须只返回一个 JSON 对象，格式为 " +
            "{\"draft\":\"材料正文\",\"risks\":[]}，不要输出 JSON 之外的文字。",
        }, agentId),
        task("agent-publish", "HR 审核并发布", {
          actor: actor({ kind: "none" }, hr, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
        }, agentId),
      ],
      [completed("agent-draft", "agent-publish")],
    ),
    flow(
      "praxis_scenario_agent_proxy",
      "08 Agent 承办与补充信息",
      "Agent 以发起人身份执行。缺少信息时进入 waiting_input，发起人回答后恢复同一 Session。",
      [
        task("agent-proxy", "Agent 办理发起人的核对任务", {
          performer: "agent",
          actor: actor(
            { kind: "none" },
            { kind: "requester" },
            { dispatch: "preset", timing: "onRunCreate" },
          ),
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
          agentInstruction:
            "你正在核对发起人的信息，输入中没有当前住址。必须先通过 channel 工具向 parent " +
            "发送 needsInput 问题“请提供当前住址”，不要自行假设。收到员工回答后完成核对，" +
            "并只返回 JSON：{\"address\":\"员工回答的地址\",\"checked\":true}。",
        }, agentId),
      ],
      [],
    ),
    flow(
      "praxis_scenario_scheduled_agent",
      "09 定时 Agent 扫描待办",
      "schedule + agent：定时 Trigger 启动后由 Agent 以 Trigger.executor 身份扫描并处理待办。",
      [
        task("scheduled-agent", "Agent 扫描并处理待办", {
          performer: "agent",
          executionIdentity: "triggerExecutor",
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
          input: { scan: "assigned-work-items" },
          agentInstruction:
            "这是本地 Trigger.executor 身份验证场景。不要调用任何工具，只回复文本 scheduled-agent-ok。",
          agentOutputMode: "text",
        }, agentId),
      ],
      [],
    ),
    flow(
      "praxis_scenario_quorum",
      "10 法定人数提前完成",
      "quorum：每位委员各有一个工作项，达到法定人数后节点提前完成，剩余工作项取消。",
      [
        task("quorum-vote", "委员投票", {
          actor: actor(
            { kind: "actors" },
            { kind: "role", roleCode: "ACADEMIC_COMMITTEE" },
            { dispatch: "assign" },
          ),
          completionPolicy: { kind: "quorum", count: 2 },
          roleCode: "ACADEMIC_COMMITTEE",
        }, agentId),
        task("quorum-publish", "发布表决结果", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
      ],
      [completed("quorum-vote", "quorum-publish")],
    ),
    flow(
      "praxis_scenario_any",
      "11 任一响应即可",
      "any：同一节点为多人生成工作项，任意一人完成后节点完成，其余工作项取消。",
      [
        task("duty-response", "值班人员响应", {
          actor: actor(
            { kind: "actors" },
            { kind: "role", roleCode: "STAFF" },
            { dispatch: "assign" },
          ),
          completionPolicy: "any",
          roleCode: "STAFF",
        }, agentId),
      ],
      [],
    ),
    flow(
      "praxis_scenario_parallel",
      "12 固定并行与全部汇合",
      "parallel + all join：开案后法务与财务并行办理，两条分支都完成后才进入最终审批。",
      [
        task("parallel-start", "开案", {
          actor: actor({ kind: "none" }, principal, { dispatch: "preset" }),
          completionPolicy: "singleImmediate",
          roleCode: "admin",
        }, agentId),
        task("legal-review", "法务复核", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("finance-review", "财务复核", {
          actor: actor({ kind: "none" }, staff, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "STAFF",
        }, agentId),
        task("final-approval", "最终审批", {
          actor: actor({ kind: "none" }, { kind: "role", roleCode: "UNIVERSITY_LEADER" }, { dispatch: "assign" }),
          completionPolicy: "all",
          joinPolicy: "all",
          roleCode: "UNIVERSITY_LEADER",
        }, agentId),
      ],
      [
        completed("parallel-start", "legal-review"),
        completed("parallel-start", "finance-review"),
        completed("legal-review", "final-approval"),
        completed("finance-review", "final-approval"),
      ],
    ),
    flow(
      "praxis_scenario_guard",
      "13 声明式条件路由",
      "guard + default：根据工作项输出选择自动通过或人工复核；未命中条件时走默认分支。",
      [
        task("risk-route", "风险评估", {
          actor: actor({ kind: "none" }, hr, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
          input: { expectedOutput: { risk: "low | high" } },
        }, agentId),
        task("auto-pass", "低风险自动通过", {
          performer: "service",
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
        }, agentId),
        task("manual-review", "高风险人工复核", {
          actor: actor({ kind: "none" }, leader, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
      ],
      [
        {
          from: "risk-route",
          to: "auto-pass",
          outcome: "approved",
          priority: 10,
          isDefault: false,
          guard: { path: "/output/risk", operator: "eq", value: "low" },
        },
        {
          from: "risk-route",
          to: "manual-review",
          outcome: "approved",
          priority: 5,
          isDefault: false,
          guard: { path: "/output/risk", operator: "eq", value: "high" },
        },
        {
          from: "risk-route",
          to: "manual-review",
          outcome: "approved",
          priority: 0,
          isDefault: true,
        },
      ],
    ),
    flow(
      "praxis_scenario_timer",
      "14 Timer 等待后唤醒人工",
      "wait:timer：先持久化唤醒时间，不生成工作项；WaitWorker 到期后继续创建人工确认工作项。",
      [
        task("timer-wait", "等待复核窗口", {
          performer: "service",
          completionPolicy: "singleImmediate",
          executionIdentity: "system",
          roleCode: "HR_SPECIALIST",
          waitSeconds: 60,
        }, agentId),
        task("timer-confirm", "到期后人工确认", {
          actor: actor({ kind: "none" }, hr, { dispatch: "assign" }),
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
        }, agentId),
      ],
      [completed("timer-wait", "timer-confirm")],
    ),
    flow(
      "praxis_scenario_agent_selector",
      "15 Agent 决定承办人",
      "selector=agent：Agent 只从 DEPT_LEADER 候选范围选择一位承办人，实际工作项仍由被选中的人办理。",
      [
        task("agent-pick", "Agent 从候选负责人中选择", {
          actor: actor({ kind: "none" }, leader, {
            dispatch: "assign",
            selector: {
              kind: "agent",
              agentId,
              instruction:
                "从 variables.candidates 中选择一位最合适的部门负责人，只返回 assignedTo、reason 和 evidence。",
            },
          }),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
          input: { selectionPurpose: "local-agent-selector-demo" },
        }, agentId),
      ],
      [],
    ),
    flow(
      "praxis_scenario_agent_output_route",
      "16 Agent 输出驱动条件路由",
      "Agent 输出结构化 JSON，Workflow 的声明式 guard 根据 agent 产出选择高风险人工复核或低风险自动通过。",
      [
        task("agent-risk", "Agent 输出风险评估", {
          performer: "agent",
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
          input: {
            task: "评估本地示例风险",
            risk: "high",
            requiredOutput: { risk: "high | low", reason: "string" },
          },
          agentInstruction:
            "不要调用任何工具。读取 variables.input.risk，并只返回 JSON：" +
            "{\"risk\":变量中的 risk 值,\"reason\":\"local-fixture\"}。",
        }, agentId),
        task("high-review", "高风险人工复核", {
          actor: actor(
            { kind: "none" },
            { kind: "principal", id: "dean01" },
            { dispatch: "preset", timing: "onRunCreate" },
          ),
          completionPolicy: "singleImmediate",
          roleCode: "DEPT_LEADER",
        }, agentId),
        task("low-pass", "低风险自动通过", {
          performer: "service",
          executionIdentity: "requester",
          completionPolicy: "singleImmediate",
          roleCode: "HR_SPECIALIST",
        }, agentId),
      ],
      [
        {
          from: "agent-risk",
          to: "high-review",
          outcome: "approved",
          priority: 10,
          isDefault: false,
          guard: { path: "/output/0/risk", operator: "eq", value: "high" },
        },
        {
          from: "agent-risk",
          to: "low-pass",
          outcome: "approved",
          priority: 5,
          isDefault: false,
          guard: { path: "/output/0/risk", operator: "eq", value: "low" },
        },
      ],
    ),
  ];
}

async function main(): Promise<void> {
  const token = await login();
  const agentId = await resolveAgentId();
  await ensureNoopActions();
  await ensureLocalAgentUse(agentId);
  // These two are owned by seed-local-business-workflows.ts with real Actions and fact data.
  const hostedByBusinessSeed = new Set(["praxis_business_task_order", "praxis_scenario_guard"]);
  const workflows = scenarios(agentId).filter(({ id }) => !hostedByBusinessSeed.has(id));
  await resetScenarioTriggers();
  await resetSeededWorkflows(workflows.map(({ id }) => id), token);
  for (const workflow of workflows) {
    await javaPost<{ id: string }>(
      "/workflow/save",
      {
        id: workflow.id,
        name: workflow.name,
        description: workflow.description,
        definition: workflow.definition,
      },
      token,
    );
    await javaPost<{ id: string; version: number }>(
      "/workflow/activate",
      { id: workflow.id },
      token,
    );
  }
  const triggers = await seedScenarioTriggers(token, agentId);
  console.log(JSON.stringify({
    domainId,
    agentId,
    seeded: workflows.map(({ id, name }) => ({ id, name })),
    triggers,
  }, null, 2));
}

if (process.argv[1] && new URL(import.meta.url).pathname === process.argv[1]) {
  await main();
}
