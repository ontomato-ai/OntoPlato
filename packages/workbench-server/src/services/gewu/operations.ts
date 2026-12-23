import { z } from "zod";
import { runtimeJsonValueSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import { HttpError } from "../../utils/errors";
import { governanceApiBase, governanceSession, governanceErrorMessage } from "../data-sync/governance-session";
import type { PanelOperationHost, PanelServerOperation } from "../product-panels/server-operations";
import { panelUploadedBlob, type PanelUploadedFile } from "../product-panels/upload-store";
import { modelingMethods, reads, writes } from "./methods.mjs";

const argsSchema = z.object({ args: z.array(runtimeJsonValueSchema).max(8) }).strict();
const fileSchema = z.object({ file: panelFileInputSchema }).strict();
const resultSchema = z.object({ result: z.unknown() }).strict();
const withoutImpact = new Set(["saveLayout", "saveModelingDraft", "uploadSourceFile"]);
const saveDatasourceSecretFields = [
  "/args/0/config/password", "/args/0/config/token", "/args/0/config/secret",
  "/args/0/config/api_key", "/args/0/config/access_token", "/args/0/config/auth_token",
  "/args/0/config/client_secret",
] as const;
// An Agent may call the native structural writer or the confirmed source registration only.
// The platform owns the user and domain; the operation carries only the ontology,
// source values and conversation session. The governance project is resolved
// server-side, never supplied by the agent.
const list = z.array(z.record(z.unknown()));
const rows = list.min(1);
const scope = { scope_hash: z.string().optional() };
const decisions = { object_decisions: list.optional(), boundary_decisions: list.optional() };
const writeArgs = z.tuple([
  z.number().int().nonnegative(), z.string().regex(/^[a-zA-Z0-9_-]{1,160}$/),
  z.discriminatedUnion("action", [
    z.object({ action: z.literal("batch_write"), payload: z.object({ ...scope, ...decisions, objects: rows,
      domains: list.optional(), relationships: list.optional() }).strict() }).strict(),
    z.object({ action: z.literal("entities"), payload: z.object({ ...scope, ...decisions, entities: rows,
      relationships: list.optional() }).strict() }).strict(),
    z.object({ action: z.literal("attributes"), payload: z.object({ ...scope, attributes: rows, entity_key: z.string().optional() }).strict() }).strict(),
    z.object({ action: z.literal("relationships"), payload: z.object({ ...scope, relationships: rows }).strict() }).strict(),
    z.object({ action: z.literal("domains"), payload: z.object({ ...scope, domains: rows }).strict() }).strict(),
  ]),
]);

const positiveId = z.number().int().safe().positive();

// Reject non-executable agent dialects before asking a human to approve them.
// In particular a value_path on an attribute is silently lost by batch_write.
function checkModelingContract(change: z.infer<typeof writeArgs>[2]) {
  const record = (v: unknown): Record<string, unknown> =>
    v && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : {};
  const invalid = (message: string): never => { throw new HttpError(400, message, "GEWU_MODELING_CONTRACT"); };
  const { payload } = change;
  if ("objects" in payload) {
    for (const decision of payload.object_decisions ?? payload.boundary_decisions ?? []) {
      if (decision.decision === "new_object" || typeof decision.source_table === "object")
        invalid("新建对象的 source_table 用物理表名字符串；decision 按业务边界选 core_object 或 event_or_fact_object。");
    }
  }
  const objects = "objects" in payload ? payload.objects : "entities" in payload ? payload.entities : [];
  for (const obj of objects) {
    const rule = record(obj.identity_rule);
    if ("identity_fields" in rule && !rule.source_key_fields && !rule.source_columns)
      invalid("identity_fields 不是身份来源契约，请指定 primary_source_table 和有序 source_key_fields。");
  }
  const attrs = "attributes" in payload ? payload.attributes :
    objects.flatMap(o => Array.isArray(o.attributes) ? o.attributes.map(record) : []);
  for (const attr of attrs) {
    const intent = record(attr.mapping_intent ?? attr.semantic_mapping);
    if (attr.value_path && attr.value_path !== "$" && !intent.mapping_type)
      invalid("value_path 不会产生转换，请按实际字段形态设置 mapping_intent，不要直接映射嵌套值。");
    if (intent.mapping_type === "json_extract") {
      const path = intent.path ?? intent.json_path;
      if (typeof path !== "string" || !path.trim() || path.includes("[*]"))
        invalid("标量 json_extract 需要可执行的 path，不支持 [*]；多值不能默认取第一项。");
    }
  }
  if ("relationships" in payload) {
    for (const rel of payload.relationships ?? []) {
      const def = record(rel.relationship_definition);
      if (Object.keys(def).some(k => !["version", "realization", "match"].includes(k)))
        invalid("relationship_definition 仅支持 version、realization、match；关系依据写在外层 decision_reason。");
    }
  }
}
const removalReview = z.tuple([positiveId, positiveId]);
const removalArgs = z.tuple([positiveId, positiveId, z.string().regex(/^[a-f0-9]{64}$/)]);
const removalCounts = z.object({
  fingerprint: z.string(), namespace: z.string().nullish(),
  explicit_counts: z.record(z.number().int().nonnegative()), cascade_counts: z.object({
    entities: z.number(), attributes: z.number(), relationships: z.number(),
    domains: z.number(), field_mappings: z.number(), ontology_versions: z.number(),
    mapping_rule_versions: z.number().optional(), release_candidates: z.number().optional(),
    release_validation_snapshots: z.number().optional(), release_waiver_decisions: z.number().optional(),
  }),
});

function rejectScope(): never {
  throw new HttpError(400, "无法核对格物项目或请求目标", "GEWU_SCOPE_INVALID");
}

// The operation, not its caller, builds the API path. Rebind both query and body
// to the executor's domain project. Never pass browser headers or follow redirects.
export async function invokeGeWu(host: PanelOperationHost, name: string, input: Record<string, unknown>,
  intentId?: string, basis?: unknown, option?: boolean) {
  const { executor } = host;
  if (!reads.includes(name) && !writes.includes(name)) rejectScope();
  if (writes.includes(name) && executor.credentials.executionKind === "preview") {
    throw new HttpError(403, "预览模式不能写入格物", "GEWU_PREVIEW_READ_ONLY");
  }
  if (name === "reviewOntologyRemoval") removalReview.parse(argsSchema.parse(input).args);
  if (name === "deleteOntologyModel") {
    // Neither an automatic agent run nor a confirmed agent question is a human form submission.
    const [, , fingerprint] = removalArgs.parse(argsSchema.parse(input).args);
    if (!intentId || option !== true || basis !== fingerprint) rejectScope();
    const { panelOperationStore } = await import("../product-panels/operation-store");
    const record = await panelOperationStore.get(executor.owner, intentId);
    if (record.kind !== "current" || record.intent.source.kind !== "human" ||
        !record.intent.dispatched || record.intent.invalidated || record.intent.basis !== fingerprint ||
        record.intent.confirmation.kind !== "impact" || record.intent.confirmation.impact.option?.checked !== false) rejectScope();
  }
  const write = name === "writeOntology" ? writeArgs.parse(argsSchema.parse(input).args) : null;
  if (write) {
    if (!intentId) rejectScope();
    const { panelOperationStore } = await import("../product-panels/operation-store");
    const record = await panelOperationStore.get(executor.owner, intentId);
    if (record.kind !== "current" || !record.intent.dispatched || record.intent.invalidated) rejectScope();
    const { source } = record.intent;
    if (source.kind !== "agent-page" || source.sessionId !== write[1] ||
        (!source.autoMode && (!source.questionId || source.confirmedBy !== executor.owner.userId))) rejectScope();
  }
  const session = name === "composerOptions" || name === "conversationAgentId"
    ? null : await governanceSession(executor.owner);
  const methods = modelingMethods({ projectId: session?.projectId ?? 0 }, async (path, options = {}) => {
    if (!session || !/^\/v1\/(?:auth|projects|ontology|data-access|knowledge|analytics-semantics|quality|file-onboarding)\//.test(path)
        || /(?:^|\/)\.{1,2}(?:\/|$)|%2[ef]|%5c|[\\#]/i.test(path.split("?")[0]!)) rejectScope();
    const url = new URL(governanceApiBase() + "/api" + path);
    const pid = session.projectId;
    url.searchParams.set("project_id", String(pid));
    let body = options.body;
    if (typeof body === "string") {
      const data = JSON.parse(body);
      if (data && typeof data === "object" && "project_id" in data) {
        if (Number(data.project_id) !== pid) rejectScope();
        data.project_id = pid;
        body = JSON.stringify(data);
      }
    }
    const response = await fetch(url, {
      method: options.method ?? "GET", redirect: "error", signal: AbortSignal.timeout(90000),
      headers: { Authorization: "Bearer " + session.accessToken, Accept: "application/json",
        ...(typeof body === "string" && { "Content-Type": "application/json" }) },
      body,
    });
    const payload = response.status === 204 ? null : await response.json();
    if (!response.ok || payload?.success === false || Number(payload?.code) >= 400) {
      throw new HttpError(response.ok ? 422 : response.status,
        governanceErrorMessage(payload) ?? "数据治理服务未完成请求", "GEWU_BACKEND_REFUSED");
    }
    return payload?.data ?? payload;
  }, async (path, body) => {
    const response = await host.requestWorkbench("/assistant/" + path, body === undefined ? {} : {
      method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" },
    });
    if (!response.ok) throw new HttpError(response.status, "无法读取建模智能体配置", "GEWU_AGENT_UNAVAILABLE");
    return response.json();
  });
  const method = methods[name]!;
  let result: unknown;
  if (name === "uploadSourceFile") {
    const file = input.file as PanelUploadedFile;
    result = await method({ name: file.name, blob: await panelUploadedBlob(file, host.locale) });
  } else {
    const { args } = argsSchema.parse(input);
    if (write && (!session || write[0] < 0)) rejectScope();
    if (["saveModelingDraft", "applyModelingDraft"].includes(name)
        && String((args[1] as { draft_key?: unknown })?.draft_key).startsWith("gewu-session-")) rejectScope();
    result = await method(...args);
    if (write) {
      const receipt = z.object({ success: z.literal(true), project_id: z.literal(session!.projectId),
        ontology_id: z.number().int().positive(), action: z.literal(write[2].action),
        outcome: z.string().optional() }).safeParse(result);
      if (!receipt.success || receipt.data.outcome === "not_applied" || receipt.data.ontology_id !== write[0])
        throw new HttpError(409, "无法核实本次写入，请先回读本体，勿重复提交", "GEWU_WRITE_UNVERIFIED");
    }
  }
  return runtimeJsonValueSchema.parse(result ?? null);
}

// The platform resumes the agent with outcome.message, not the full browser receipt.
// Report only checked counts and status flags; user-provided model text is not an instruction.
function writeSummary(result: unknown) {
  const { ontology_id, written } = z.object({
    ontology_id: z.number().int().positive(), written: z.record(z.unknown()).optional(),
  }).parse(result);
  const labels = { entity_count: "对象", attribute_count: "属性", relationship_count: "关系", domain_count: "业务域" };
  const counts = Object.entries(labels).flatMap(([key, label]) => {
    const count = written?.[key];
    return typeof count === "number" && Number.isSafeInteger(count) && count >= 0 ? [label + " " + count] : [];
  });
  return "已写入本体 " + ontology_id + (counts.length ? "：" + counts.join("、") : "") + "。请回读核对，未发布版本。";
}

function operation(name: string, write: boolean): PanelServerOperation {
  const id = "gewu." + name;
  const common = {
    kind: "action", handlerRef: id, binding: { kind: "PlatformOperation", id }, batch: false,
  } as const;
  if (!write) return {
    ...common, effect: "read", labelKey: "panels.gewu.read", target: { source: "none" },
    targetSchema: z.undefined(), inputSchema: argsSchema, resultSchema: panelReadOperationJsonResultSchema,
    async execute(host, { input }) {
      return { kind: "json", value: await invokeGeWu(host, name, input) };
    },
  };
  return {
    ...common, effect: "write",
    labelKey: name === "deleteOntologyModel" ? "panels.gewu.removeModel"
      : name === "publishCurrent" ? "panels.gewu.publishCurrent"
      : name === "startWorkbenchCheck" ? "panels.gewu.checkCurrent" : "panels.gewu.write",
    targetSchema: z.null(),
    inputSchema: name === "uploadSourceFile" ? fileSchema : argsSchema, resultSchema,
    ...(name === "saveDatasource" && { secretFields: saveDatasourceSecretFields }),
    async prepareCall(_host, call, { agentRun }) {
      if (name === "saveDatasource") {
        const [values, sourceId] = argsSchema.parse(call.input).args;
        if (!values || typeof values !== "object" || Array.isArray(values)
            || (sourceId !== undefined && !(Number.isSafeInteger(sourceId) && Number(sourceId) > 0))) rejectScope();
        return call;
      }
      if (name === "saveKnowledgeAsset") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || !args[0] || typeof args[0] !== "object" || Array.isArray(args[0])) rejectScope();
        return call;
      }
      if (name === "saveBusinessQuestion" || name === "saveQuestionValidation") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || !args[0] || typeof args[0] !== "object" || Array.isArray(args[0])) rejectScope();
        return call;
      }
      if (name === "applyAnalyticsSemantics") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || !args[0] || typeof args[0] !== "object" || Array.isArray(args[0])) rejectScope();
        return call;
      }
      if (name === "publishAnalyticsSemantics") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 0) rejectScope();
        return call;
      }
      if (name === "startQualityRun" || name === "configureQualityIdentity") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || !args[0] || typeof args[0] !== "object" || Array.isArray(args[0])) rejectScope();
        return call;
      }
      if (name === "updateQualityFindingStatus") {
        const args = argsSchema.parse(call.input).args;
        const [findingId, findingStatus, note] = args;
        if (args.length < 2 || args.length > 3 || typeof findingId !== "string" || !findingId.trim()
          || !["acknowledged", "ignored", "reopen"].includes(String(findingStatus))
          || (note !== undefined && typeof note !== "string")) rejectScope();
        return call;
      }
      if (name === "applyKnowledgeExtraction") {
        const args = argsSchema.parse(call.input).args;
        const [kind, payload] = args;
        if (args.length !== 2 || !["ledger", "candidates", "finalize"].includes(String(kind))
          || !payload || typeof payload !== "object" || Array.isArray(payload)) rejectScope();
        return call;
      }
      if (name === "importLocalFile") {
        const args = argsSchema.parse(call.input).args;
        const file = args[0] as Record<string, unknown> | undefined;
        if (args.length !== 1 || !file || typeof file !== "object" || Array.isArray(file)
          || typeof file.name !== "string" || !file.name.trim()
          || typeof file.base64 !== "string" || !file.base64
          || Object.keys(file).some(key => !["name", "base64", "template_layout"].includes(key))) rejectScope();
        return call;
      }
      if (name === "applyApiSourceOnboarding") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || !args[0] || typeof args[0] !== "object" || Array.isArray(args[0])) rejectScope();
        return call;
      }
      if (name === "importPreparedTables") {
        const args = argsSchema.parse(call.input).args;
        const payload = args[0] as Record<string, unknown> | undefined;
        if (args.length !== 1 || !payload || typeof payload !== "object" || Array.isArray(payload)
          || Object.keys(payload).some(key => key !== "tables")
          || !Array.isArray(payload.tables) || payload.tables.length < 1 || payload.tables.length > 200) rejectScope();
        return call;
      }
      if (name !== "writeOntology") {
        if (agentRun) rejectScope();
        return call;
      }
      const [, sessionId, change] = writeArgs.parse(argsSchema.parse(call.input).args);
      if (!agentRun || sessionId !== agentRun.sessionId) rejectScope();
      checkModelingContract(change);
      return call;
    },
    describeConfirmation: name === "importPreparedTables" ? async (_host, call) => {
      const payload = argsSchema.parse(call.input).args[0] as { tables: unknown[] };
      return { target: "导入 " + String(payload.tables.length) + " 张整理后的数据表（Parquet/CSV/TSV/XLSX）",
        summary: "按 JSON 清单逐表校验字段、流式分批写入业务行并核对真实行数；成功/失败/已复用回执逐表返回，不在确认摘要里展示文件内容。" };
    } : name === "applyApiSourceOnboarding" ? async (_host, call) => {
      const values = argsSchema.parse(call.input).args[0] as Record<string, unknown>;
      const op = String(values.op ?? "");
      const label = op === "commit" ? "提交 API 数据来源接入" : op === "probe" ? "探测 API 数据来源" : op === "create" ? "创建 API 接入草稿" : "更新 API 接入草稿";
      return { target: label + (typeof values.datasource_name === "string" && values.datasource_name.trim() ? "「" + values.datasource_name.trim().slice(0, 180) + "」" : ""),
        summary: "仅操作当前项目的 API 接入草稿；提交由用户授权确认，不在确认摘要里暴露候选配置或凭据。" };
    } : name === "importLocalFile" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const file = args[0] as Record<string, unknown>;
      return { target: "导入文件「" + String(file.name).slice(0, 180) + "」为数据来源",
        summary: "上传后由原生文件接入流水线解析结构并物化业务行，完成后回读数据来源；文件内容不会出现在确认摘要里。" };
    } : name === "applyKnowledgeExtraction" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const kind = String(args[0] ?? "");
      const label = kind === "candidates" ? "保存知识候选与依据" : kind === "finalize" ? "完成知识提取并校验" : "更新文档深挖账本";
      return { target: label, summary: "写入后返回平台确定性回执；evidence 校验不通过的条目不能冒充已保存。" };
    } : name === "startQualityRun" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      return { target: "启动数据来源 " + String(values.datasource_id ?? "") + " 的质量评估",
        summary: "进入平台质量队列，由独立 QualityRun worker 执行；不读取全量行，也不轮询。" };
    } : name === "configureQualityIdentity" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      const fields = Array.isArray(values.field_names) ? values.field_names.length : 0;
      return { target: "配置质量业务键（" + String(values.table_name ?? "") + "，" + fields + " 个字段）",
        summary: "把确认的业务身份字段写回数据来源结构，用于可识别性依据。" };
    } : name === "updateQualityFindingStatus" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      return { target: "标记质量发现 " + String(args[0] ?? "") + " 为 " + String(args[1] ?? ""),
        summary: "仅更新质量发现的处置标记，不修改源数据。" };
    } : name === "applyAnalyticsSemantics" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      const op = values.op || "upsert_assets";
      const count = op === "delete_assets" ? (Array.isArray(values.asset_ids) ? values.asset_ids.length : 0) : (Array.isArray(values.assets) ? values.assets.length : 0);
      return { target: (op === "delete_assets" ? "删除问数语义（" : "保存问数语义（") + count + " 条）",
        summary: "写入后返回引用与重复校验报告，由 Agent 继续裁决重复项。" };
    } : name === "publishAnalyticsSemantics" ? async (_host, _call) => ({
      target: "发布问数语义到 OntoPlato 问数知识索引",
      summary: "只发布已确认的问数术语与规则，并核对发布结果。",
    }) : name === "saveBusinessQuestion" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      const title = typeof values.title === "string" ? values.title.trim().slice(0, 255) : "";
      return { target: (values.question_id !== undefined ? "更新" : "新增") + "业务问题" + (title ? "「" + title + "」" : ""),
        summary: "保存到项目业务问题清单，并回读确认。" };
    } : name === "saveQuestionValidation" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      const count = Array.isArray(values.validation_items) ? values.validation_items.length : 0;
      return { target: "保存业务问题验证结果" + (count ? "（" + count + " 条）" : ""),
        summary: "保存可回答性验证结果，平台会再次校验证据路径。" };
    } : name === "saveKnowledgeAsset" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      const labels: Record<string, string> = { object: "业务对象", term: "业务术语", rule: "业务规则", relation: "业务关系", flow: "业务流程", interview_note: "访谈纪要" };
      const kind = typeof values.kind === "string" ? values.kind : "";
      const name = typeof values.name === "string" ? values.name : typeof values.title === "string" ? values.title : typeof values.predicate === "string" ? values.predicate : "";
      const updating = values.id !== undefined;
      return { target: (updating ? "更新" : "新增") + (labels[kind] || "知识资产") + (name.trim() ? "「" + name.trim().slice(0, 200) + "」" : ""),
        summary: "保存到数据治理知识资产，并回读确认结果。" };
    } : name === "saveDatasource" ? async (_host, call) => {
      const args = argsSchema.parse(call.input).args;
      const values = args[0] && typeof args[0] === "object" && !Array.isArray(args[0]) ? args[0] as Record<string, unknown> : {};
      const kind = args.length > 1 ? "更新" : "新增";
      const name = typeof values.name === "string" && values.name.trim() ? values.name.trim().slice(0, 200) : "未命名";
      const type = typeof values.type === "string" && /^[a-z0-9_-]{1,64}$/i.test(values.type) ? values.type : "未知类型";
      return { target: kind + "数据来源「" + name + "」（" + type + "）",
        summary: kind + "数据来源并保存连接配置，随后读取数据来源目录。" };
    } : name === "writeOntology" ? async (_host, call) => {
      const [ontology, , { action, payload }] = writeArgs.parse(argsSchema.parse(call.input).args);
      const labels = {batch_write:"对象簇",entities:"对象",attributes:"属性",relationships:"关系",domains:"业务域"};
      const items = "objects" in payload ? payload.objects : "entities" in payload ? payload.entities :
        "attributes" in payload ? payload.attributes : "relationships" in payload ? payload.relationships : payload.domains;
      return { target: ontology ? "本体 " + ontology : "新建本体",
        summary: "写入" + labels[action] + "：" + items.slice(0, 6).map(row =>
          String(row.name_zh || row.class_name || row.entity_key || row.domain_key || row.edge_alias || row.attr_key || row.relationship_key || "未命名")
        ).join("、") + "（共 " + items.length + " 项）。可能同时更新关联的属性、来源映射、业务域及关系，不发布版本。" };
    } : undefined,
    uploads: name === "uploadSourceFile" ? [{ input: "/file", accept: "any", maxBytes: 52428800 }] : undefined,
    inspectImpact: withoutImpact.has(name) ? undefined : {
      handlerRef: id + ".inspect-impact",
      async inspect(host, calls) {
        if (name === "deleteOntologyModel") {
          if (calls.length !== 1) rejectScope();
          const [project, id, fingerprint] = removalArgs.parse(argsSchema.parse(calls[0]!.input).args);
          const current = removalCounts.parse(await invokeGeWu(host, "reviewOntologyRemoval", { args: [project, id] }));
          if (current.fingerprint !== fingerprint) {
            throw new HttpError(409, "本体或影响范围已变化，请重新确认", "GEWU_REMOVAL_CHANGED");
          }
          const c = current.cascade_counts, e = current.explicit_counts;
          const subject = current.namespace ? "（" + current.namespace + "）" : "";
          return {
            summary: "永久删除项目 " + project + " 的本体 " + id + subject + "，不可撤销。包括 " + c.domains + " 个域、" +
              c.entities + " 个对象、" + c.attributes + " 个属性、" + c.relationships + " 条关系、" +
              c.field_mappings + " 条映射和 " + c.ontology_versions + " 个本体版本。" +
              "同时删除映射规则版本 " + (c.mapping_rule_versions ?? 0) + "、发布候选 " + (c.release_candidates ?? 0) +
              "、校验快照 " + (c.release_validation_snapshots ?? 0) + "、豁免决定 " + (c.release_waiver_decisions ?? 0) +
              "；清理字段建议 " + (e.field_modeling_advice ?? 0) + "、质量报告 " + (e.ontology_validation_reports ?? 0) +
              "、建模会话 " + (e.ontology_modeling_sessions ?? 0) + "、治理问题 " + (e.governance_quality_findings ?? 0) +
              "。保留历史任务，不撤销外部已同步数据或取消在途批次。",
            option: { label: "永久删除整个本体，非清理画布", checked: false },
            total: 1, objects: [], basis: fingerprint,
          };
        }
        if (name === "publishCurrent" || name === "startWorkbenchCheck") {
          if (calls.length !== 1) rejectScope();
          const [id, payload] = argsSchema.parse(calls[0]!.input).args;
          const model = "本体 " + positiveId.parse(id);
          const summary = name === "startWorkbenchCheck" ? "检查" + model + " 的当前工作稿，不会发布版本。"
            : "校验并正式发布" + model + " 的 " + z.object({version:z.string().min(1)}).parse(payload).version + " 版本。";
          return {summary, total: 1, objects: []};
        }
        return { summary: "确认执行格物变更：" + name + "？", total: 1, objects: [] };
      },
    },
    async execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>, intentId: string,
      basis?: unknown, option?: boolean) {
      if (name === "deleteOntologyModel" && option !== true) {
        throw new HttpError(400, "未勾选永久删除确认，未删除本体", "GEWU_REMOVAL_NOT_CONFIRMED");
      }
      const result = await invokeGeWu(host, name, input, intentId, basis, option);
      const message = name === "writeOntology" ? writeSummary(result) : undefined;
      return { kind: "success" as const, ...(message && { message }), data: { result }, affected: { objects: [], objectTypes: [] } };
    },
  };
}

export const gewuOperations = [
  ...reads.map(name => operation(name, false)),
  ...writes.map(name => operation(name, true)),
];
