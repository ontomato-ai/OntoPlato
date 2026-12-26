import { createHash, createHmac } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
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
const withoutImpact = new Set(["saveLayout", "saveModelingDraft", "uploadSourceFile", "deleteDatasources"]);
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
const structureRows = rows.max(100);
const fingerprint = z.string().regex(/^[a-f0-9]{64}$/);
const previewArgs = z.tuple([z.number().int().safe().positive(), z.string().regex(/^[a-zA-Z0-9_-]{1,160}$/), structureRows]);
const totals = z.object({ entity: z.number().int(), attribute: z.number().int(), relationship: z.number().int(),
  domain: z.number().int(), mapping: z.number().int() }).strict();
const structureImpact = z.object({
  before: totals, after: totals, net: totals, explicit_deletes: z.array(z.string()),
  cascade_already_explicit: z.array(z.string()), rewired: z.array(z.string()), added: z.array(z.string()),
  changed: z.array(z.string()), moved: z.array(z.tuple([z.string(), z.string(), z.string()])),
  migrated: z.array(z.string()), merged: z.record(z.string()), identity_replacements: z.record(z.string()),
  relabeled: z.array(z.string()),
}).strict();
const fieldMappingsPayload = z.object({
  scope_hash: z.string().min(1),
  expected_revision: fingerprint,
  field_mappings: rows.max(200),
}).strict();
const writeArgs = z.tuple([
  z.number().int().nonnegative(), z.string().regex(/^[a-zA-Z0-9_-]{1,160}$/),
  z.discriminatedUnion("action", [
    z.object({ action: z.literal("apply_operations"), payload: z.object({
      operations: structureRows, expected_effect: fingerprint,
    }).strict() }).strict(),
    z.object({ action: z.literal("batch_write"), payload: z.object({ ...scope, ...decisions, objects: rows,
      domains: list.optional(), relationships: list.optional() }).strict() }).strict(),
    z.object({ action: z.literal("entities"), payload: z.object({ ...scope, ...decisions, entities: rows,
      relationships: list.optional() }).strict() }).strict(),
    z.object({ action: z.literal("attributes"), payload: z.object({ ...scope, attributes: rows, entity_key: z.string().optional() }).strict() }).strict(),
    z.object({ action: z.literal("relationships"), payload: z.object({ ...scope, relationships: rows }).strict() }).strict(),
    z.object({ action: z.literal("domains"), payload: z.object({ ...scope, domains: rows }).strict() }).strict(),
    z.object({ action: z.literal("field_mappings"), payload: fieldMappingsPayload }).strict(),
  ]),
]);

const positiveId = z.number().int().safe().positive();
const datasourceDeletePayload = z.object({
  op: z.literal("delete").describe("唯一开放的 manage_datasource 操作；本 Action 不开放登记、改名或设置调整。"),
  datasource_ids: z.array(positiveId).min(1).max(1000).refine(ids => new Set(ids).size === ids.length, "数据源 ID 不能重复")
    .describe("待删除数据源 ID；一个为单删，多个为一次批量删除。仅使用当前可见目录中的 ID。"),
  purge_files: z.boolean().default(true)
    .describe("是否同时清理上传原件，默认 true；false 保留原件。其他未删除数据源共享的原件由后端始终保护。"),
  user_confirmed: z.boolean().describe("首次由 Agent 调用必须为 false；平台展示影响面并等待用户明确同意后，服务端才受信设置为 true 并执行。"),
  deletion_fingerprint: z.string().regex(/^[a-f0-9]{64}$/).optional(),
}).strict();
const datasourceDeleteCall = z.object({ args: z.tuple([datasourceDeletePayload]) }).strict();

async function datasourceDeletionImpact(host: PanelOperationHost, ids: number[], purgeFiles = true) {
  const impact = await invokeGeWu(host, "getDatasourceDeletionImpact", { args: [ids, purgeFiles] }) as Record<string, unknown>;
  const rows = Array.isArray(impact?.datasources) ? impact.datasources as Record<string, unknown>[] : [];
  const found = new Set(rows.map(row => Number(row.id)).filter(id => Number.isSafeInteger(id) && id > 0));
  const missing = Array.isArray(impact?.missing_datasource_ids) ? impact.missing_datasource_ids.map(Number) : [];
  if (missing.length || ids.some(id => !found.has(id)) || found.size !== ids.length) {
    throw new HttpError(409, "有数据源已不存在或当前不可见，请重新读取目录后再操作", "GEWU_DATASOURCE_DELETE_SCOPE_CHANGED");
  }
  const fingerprint = typeof impact?.deletion_fingerprint === "string" ? impact.deletion_fingerprint : "";
  if (!/^[a-f0-9]{64}$/.test(fingerprint)) rejectScope();
  return { impact, rows, fingerprint };
}

function datasourceDeletionSummary(payload: z.infer<typeof datasourceDeletePayload>, impact: Record<string, unknown>, rows: Record<string, unknown>[]) {
  const counts = impact.counts && typeof impact.counts === "object" ? impact.counts as Record<string, unknown> : {};
  const count = (key: string) => {
    const value = Number(counts[key] ?? 0);
    return Number.isSafeInteger(value) && value >= 0 ? value : 0;
  };
  const names = rows.map(row => "「" + String(row.name || "数据源").trim().slice(0, 160) + "」（ID " + String(row.id) + "）");
  const files = count("uploaded_files");
  const shared = Array.isArray(impact.shared_file_ids) ? impact.shared_file_ids.length : 0;
  const size = Number(impact.total_file_size || 0);
  const sizeText = !Number.isFinite(size) || size <= 0 ? "0 B" : size >= 1024 * 1024 * 1024
    ? (size / 1024 / 1024 / 1024).toFixed(1) + " GB"
    : size >= 1024 * 1024 ? (size / 1024 / 1024).toFixed(1) + " MB"
      : size >= 1024 ? (size / 1024).toFixed(1) + " KB" : Math.trunc(size) + " B";
  const fileEffect = files === 0 ? "没有待清理的上传原件。"
    : payload.purge_files
      ? "将清理上传原件 " + files + " 个（约 " + sizeText + "）；其中被其他未删除数据源共享的原件 " + shared + " 个由服务端保护并保留。"
      : "将保留上传原件 " + files + " 个（约 " + sizeText + "）在资料库；共享原件也始终保留。";
  return {
    target: "删除数据源：" + names.join("、"),
    summary: "将真删除以上数据源及其表结构、已落库行、质量报告、结构变更记录、来源修订和变更批次；" +
      fileEffect + "字段映射 " + count("field_mappings") + " 条将标记为来源已删并停止生效，复核候选 " +
      count("field_mapping_review_candidates") + " 条将失效，知识来源 " + count("knowledge_sources") +
      " 条保留但标记来源已删。不撤销目标端已发布数据，也不取消在途同步批次。",
  };
}

// Reject non-executable agent dialects before asking a human to approve them.
// In particular a value_path on an attribute is silently lost by batch_write.
function checkModelingContract(change: z.infer<typeof writeArgs>[2]) {
  const record = (v: unknown): Record<string, unknown> =>
    v && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : {};
  const invalid = (message: string): never => { throw new HttpError(400, message, "GEWU_MODELING_CONTRACT"); };
  const { payload } = change;
  if (change.action === "field_mappings") {
    const ids = new Set<string>();
    for (const value of change.payload.field_mappings) {
      const mapping = record(value);
      const source = record(mapping.source);
      const target = record(mapping.target);
      const semantic = record(mapping.semantic_mapping);
      const key = String(mapping.id ?? "");
      if (Object.keys(mapping).some(name => !["id", "source", "source_fields", "target",
          "semantic_mapping", "evidence_refs", "semantic_extraction_profile"].includes(name)) ||
          !/^[\w-]{1,255}$/.test(key) || ids.has(key) ||
          !Number.isSafeInteger(source.datasource_id) || Number(source.datasource_id) <= 0 ||
          typeof source.table_name !== "string" || !source.table_name.trim() ||
          typeof source.field_name !== "string" || !source.field_name.trim() ||
          typeof target.class_name !== "string" || !target.class_name.trim() ||
          typeof target.attribute_name !== "string" || !target.attribute_name.trim() ||
          typeof semantic.mapping_type !== "string" || !semantic.mapping_type.trim())
        invalid("显式字段映射必须包含唯一稳定 ID、来源、目标和转换类型，并且不能携带替换或处置字段");
      ids.add(key);
    }
    return;
  }
  if (change.action !== "apply_operations") {
    const checkRows = (items: unknown[]) => {
      for (const value of items) {
        const row = record(value);
        if (Object.entries(row).some(([key, v]) => /^(?:(?:is)?(?:delete|deleted|remove|removed|destroy|drop)(?:flag|marker)?|op|operation|action)$/i.test(key.replace(/[^a-z]/gi, "")) ||
            (/^(enabled?|visible)$/i.test(key) && v !== true)))
          invalid("结构调整需使用预览过的 apply_operations，不能在原子写入中传删除标记");
        for (const nested of [row.attributes, row.relationships]) if (Array.isArray(nested)) checkRows(nested);
      }
    };
    for (const value of Object.values(payload)) if (Array.isArray(value)) checkRows(value);
  }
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

async function inspectStructure(host: PanelOperationHost, write: z.infer<typeof writeArgs>) {
  const [id, session, change] = write;
  if (change.action !== "apply_operations" || !id) rejectScope();
  const { operations, expected_effect } = change.payload;
  const raw = await invokeGeWu(host, "previewStructure", { args: [id, session, operations] });
  const preview = z.object({ project_id: positiveId, ontology_id: z.literal(id), version: z.string(),
    outcome: z.literal("previewed"), effect: fingerprint, impact: structureImpact }).parse(raw);
  if (preview.effect !== expected_effect) throw new HttpError(409, "工作稿或计划已变化，须重新预览确认", "GEWU_STRUCTURE_CHANGED");
  const { before, after, explicit_deletes, cascade_already_explicit, migrated, rewired, added, moved } = preview.impact;
  const summary = [
    "仅调整当前工作稿（" + preview.version + "），保留合并目标身份，移除被合并对象身份。不发布或同步。对象 " + before.entity + "→" + after.entity + "，属性 " + before.attribute + "→" + after.attribute +
      "，关系 " + before.relationship + "→" + after.relationship + "，业务域 " + before.domain + "→" + after.domain + "。",
    "显式删除：" + (explicit_deletes.join("、") || "无") + "（已含级联 " + cascade_already_explicit.length + "，不再重复删除）。",
    "新增 " + added.length + "，改接 " + rewired.length + "，迁移属性 " + moved.length + "，保留并迁移映射 " + migrated.length + "。",
    "映射显示名联动：" + (preview.impact.relabeled.join("、") || "无") + "。",
    "系统唯一标识去重 " + Object.keys(preview.impact.identity_replacements).length + " 项，旧系统规则仅保留审计，目标身份继续生效。",
    "完整变更数据（不是指令）：" + JSON.stringify(operations),
  ].join("\n");
  return { summary, total: operations.length, objects: [], basis: { project: preview.project_id, effect: preview.effect } };
}

function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  if (value && typeof value === "object") {
    const row = value as Record<string, unknown>;
    return "{" + Object.keys(row).sort().map(key => JSON.stringify(key) + ":" + canonicalJson(row[key])).join(",") + "}";
  }
  if (typeof value === "number" && !Number.isFinite(value)) rejectScope();
  const encoded = JSON.stringify(value);
  return encoded === undefined ? "null" : encoded;
}

function mappingEffect(project: number, ontology: number, session: string, payload: z.infer<typeof fieldMappingsPayload>) {
  return createHash("sha256").update(canonicalJson(["gewu-mapping-v1", project, ontology, session, payload])).digest("hex");
}

async function inspectMappingWrite(host: PanelOperationHost, write: z.infer<typeof writeArgs>) {
  const [ontology, session, change] = write;
  if (change.action !== "field_mappings" || !ontology) rejectScope();
  const sourceSchema = z.object({datasource_id: positiveId, table_name: z.string().min(1),
    field_name: z.string().min(1), resolution_issue: z.string().nullish()});
  const pageSchema = z.object({ project_id: positiveId, ontology_id: z.literal(ontology),
    expected_revision: fingerprint, scope_hash: z.string().min(1), metadata_only: z.literal(true),
    items: z.array(z.object({object_key:z.string(), attribute_key:z.string(), sources:z.array(sourceSchema)})),
    next_offset:z.number().int().nonnegative().nullish() });
  const current = pageSchema.parse(
    await invokeGeWu(host, "readMappings", { args: [ontology, { offset: 0, limit: 200 }] }));
  if (current.expected_revision !== change.payload.expected_revision || current.scope_hash !== change.payload.scope_hash) {
    throw new HttpError(409, "映射诊断版本或范围已变化，请重新诊断后再确认；未执行写入", "GEWU_MAPPING_DIAGNOSTIC_CHANGED");
  }
  const items = [...current.items];
  let offset = current.next_offset;
  while (offset != null) {
    if (offset < items.length || items.length > 10000) rejectScope();
    const page = pageSchema.parse(await invokeGeWu(host, "readMappings", {args:[ontology, {
      offset, limit:200, expected_revision:current.expected_revision,
    }]}));
    if (page.expected_revision !== current.expected_revision || page.scope_hash !== current.scope_hash ||
        page.project_id !== current.project_id || (page.next_offset != null && page.next_offset <= offset)) rejectScope();
    items.push(...page.items);
    offset = page.next_offset;
  }
  const effect = mappingEffect(current.project_id, ontology, session, change.payload);
  const modes = new Set(["direct","type_cast","date_format","enum_map","regex_extract","json_extract",
    "merge","coalesce","compound","expression","lookup_map","llm_structuring","split","concat"]);
  const pairs = change.payload.field_mappings.map((mapping, index) => {
    const target = z.object({class_name:z.string(), attribute_name:z.string()}).strict().parse(mapping.target);
    const item = items.find(row => row.object_key === target.class_name && row.attribute_key === target.attribute_name);
    const source = sourceSchema.parse(mapping.source);
    const semantic = z.record(z.unknown()).parse(mapping.semantic_mapping);
    const steps = z.array(z.object({type:z.string(),params:z.record(z.unknown()).optional()})).parse(semantic.steps ?? []);
    const refs = [source, ...z.array(sourceSchema).parse(mapping.source_fields ?? [])];
    for (const params of [semantic, ...steps.map(step => step.params ?? {})]) {
      const fields = z.array(z.union([z.string(),z.record(z.unknown())])).parse(params.fields ?? []);
      refs.push(...fields.map(field => sourceSchema.parse({...source, ...(typeof field === "string"
        ? {field_name:field} : field)})));
      const lookup = z.record(z.unknown()).parse(params.lookup ?? params);
      if (lookup.table != null) {
        const fields = z.array(z.string()).parse(lookup.match_fields ?? [lookup.match_field]);
        refs.push(...[...fields, z.string().parse(lookup.return_field)].map(field => sourceSchema.parse({
          datasource_id:lookup.datasource_id ?? source.datasource_id,table_name:lookup.table,field_name:field,
        })));
      }
    }
    if (!item || refs.some(ref => !item.sources.some(visible => !visible.resolution_issue &&
      visible.datasource_id === ref.datasource_id && visible.table_name === ref.table_name &&
      visible.field_name === ref.field_name))) {
      throw new HttpError(403, "无法证明整批来源和目标在当前可见范围内，请重新诊断并核对授权；未写入",
        "GEWU_MAPPING_SCOPE_UNVERIFIED");
    }
    const kind = z.string().parse(semantic.mapping_type);
    if (!modes.has(kind) || steps.some(step => !modes.has(step.type))) rejectScope();
    // Hash value-bearing parameters and evidence. Never echo source samples or conversion literals into a question.
    const parameters = createHash("sha256").update(canonicalJson(semantic)).digest("hex");
    const evidence = createHash("sha256").update(canonicalJson({
      evidence_refs:mapping.evidence_refs ?? [],extraction:mapping.semantic_extraction_profile ?? null,
    })).digest("hex");
    const safeOptions = (params:Record<string,unknown>) => {
      const values:Record<string,unknown> = {};
      const enums:Record<string,readonly string[]> = {
        target_type:["string","varchar","text","integer","int","float","double","decimal","numeric","boolean","date","datetime","timestamp"],
        on_error:["null","skip","raise","default","keep"],case:["lower","upper","preserve"],
      };
      for(const [key, allowed] of Object.entries(enums)) {
        if(typeof params[key] === "string" && allowed.includes(params[key])) values[key]=params[key];
      }
      for(const key of ["trim","skip_empty","case_sensitive"]) if(typeof params[key] === "boolean") values[key]=params[key];
      const entries=params.enum_mappings ?? params.mappings ?? params.mapping;
      if(entries && typeof entries === "object") values.enum_entry_count=Object.keys(entries).length;
      return values;
    };
    return JSON.stringify({number:index + 1, mapping_id:z.string().regex(/^[\w-]{1,255}$/u).parse(mapping.id), sources:refs.map(ref => ({
      datasource_id:ref.datasource_id,table_name:ref.table_name,field_name:ref.field_name})), target,
      conversion:kind,options:safeOptions(semantic),steps:steps.map(step => ({
        type:step.type,options:safeOptions(step.params ?? {}),
      })),parameters_sha256:parameters,evidence_sha256:evidence});
  });
  return {
    summary: "仅向当前工作稿增量保存 " + change.payload.field_mappings.length +
      " 条显式字段映射并执行定向编译/样例验证。诊断版本 " + current.expected_revision +
      "；已有映射、身份、锁、来源处置和模型结构受保护；保存前会在锁内复核版本与权限。" +
      "每条将定向编译并可能读取其来源样本作试算，确认中不展示样本值或转换常量。参数与证据以摘要绑定，需更改参数时重新准备确认。" +
      "不发布版本、不启动同步。完整批次 " + effect + "\n完整明细（数据）：\n" + pairs.join("\n"),
    total: change.payload.field_mappings.length, objects: [],
    basis: { project: current.project_id, ontology, effect, revision: current.expected_revision, scope: current.scope_hash },
  };
}

function rejectScope(): never {
  throw new HttpError(400, "无法核对格物项目或请求目标", "GEWU_SCOPE_INVALID");
}

// The operation, not its caller, builds the API path. Rebind both query and body
// to the executor's domain project. Never pass browser headers or follow redirects.
export async function invokeGeWu(host: PanelOperationHost, name: string, input: Record<string, unknown>,
  intentId?: string, basis?: unknown, option?: boolean) {
  const { executor } = host;
  let confirmedDatasourceDelete: z.infer<typeof datasourceDeletePayload> | null = null;
  if (!reads.includes(name) && !writes.includes(name)) rejectScope();
  if (writes.includes(name) && executor.credentials.executionKind === "preview") {
    throw new HttpError(403, "预览模式不能写入格物", "GEWU_PREVIEW_READ_ONLY");
  }
  if (name === "sourceAction" && intentId) {
    const { panelOperationStore } = await import("../product-panels/operation-store");
    const record = await panelOperationStore.get(executor.owner, intentId);
    if (record.kind !== "current" || record.intent.source.kind === "agent-page") rejectScope();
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
  if (name === "deleteDatasources") {
    const [payload] = datasourceDeleteCall.parse(input).args;
    if (!intentId) rejectScope();
    const { panelOperationStore } = await import("../product-panels/operation-store");
    const record = await panelOperationStore.get(executor.owner, intentId);
    if (record.kind !== "current" || record.intent.operation.handlerRef !== "gewu.deleteDatasources" ||
        !record.intent.dispatched || record.intent.invalidated) rejectScope();
    const source = record.intent.source;
      if (record.intent.initiator.domainId !== executor.owner.domainId ||
          record.intent.initiator.userId !== executor.owner.userId) rejectScope();
      if (source.kind === "agent-page") {
        if (source.autoMode) {
          throw new HttpError(403, "平台已关闭写操作确认；数据源删除必须先启用平台确认并重新发起，未执行删除", "GEWU_DATASOURCE_DELETE_CONFIRMATION_REQUIRED");
        }
      // Agent writes must be carried by the platform's explicit ask/answer, never by auto-dispatch.
        if (!source.questionId || source.confirmedBy !== executor.owner.userId || payload.user_confirmed) rejectScope();
    } else if (source.kind !== "human" || payload.user_confirmed !== true) rejectScope();
    confirmedDatasourceDelete = payload;
  }
  if (name === "previewStructure") previewArgs.parse(argsSchema.parse(input).args);
  let approval: string | undefined;
  const write = name === "writeOntology" ? writeArgs.parse(argsSchema.parse(input).args) : null;
  if (write) {
    if (!intentId) rejectScope();
    const { panelOperationStore } = await import("../product-panels/operation-store");
    const record = await panelOperationStore.get(executor.owner, intentId);
    if (record.kind !== "current" || !record.intent.dispatched || record.intent.invalidated) rejectScope();
    const { source } = record.intent;
    if (write[2].action === "apply_operations") {
      if (source.kind !== "agent-page" || source.autoMode !== false) {
        throw new HttpError(403, "结构调整需要平台本人确认，请启用平台确认后重新预览并发起；未执行写入",
          "GEWU_STRUCTURE_CONFIRMATION_REQUIRED");
      }
      const intent = record.intent;
      const binding = z.object({ project: positiveId, effect: fingerprint }).strict().parse(basis);
      if (!write[0] || source.kind !== "agent-page" || source.autoMode !== false || !source.questionId ||
          source.confirmedBy !== executor.owner.userId || source.sessionId !== write[1] || !source.runId ||
          source.executionKind === "preview" || !("use" in intent) || intent.use.applicationId !== "app-datagov-workbench" ||
          intent.use.useId !== "datagov-workbench-main" || intent.projectionId !== "builtin-product-gewu-modeling-session" ||
          intent.operation.handlerRef !== "gewu.writeOntology" || intent.intentId !== intentId || intent.outcome ||
          intent.initiator.domainId !== executor.owner.domainId || intent.initiator.userId !== executor.owner.userId ||
          !("call" in intent) || !isDeepStrictEqual(intent.call.input, input) || intent.confirmation.kind !== "impact" ||
          !isDeepStrictEqual(intent.basis, binding) || binding.effect !== write[2].payload.expected_effect) rejectScope();
      const secret = process.env.DATAGOV_ASSERTION_SECRET?.trim();
      if (!secret) rejectScope();
      const body = JSON.stringify([binding.project, write[0], write[1], binding.effect, executor.owner.domainId,
        executor.owner.userId, source.runId, intentId, source.questionId, Math.floor(Date.now() / 1000) + 90]);
      approval = createHmac("sha256", secret).update("gewu.structure.v1:" + body).digest("hex") + "." + body;
    } else if (write[2].action === "field_mappings") {
      if (source.kind !== "agent-page" || source.autoMode !== false) {
        throw new HttpError(403, "显式字段映射及定向验证需要平台本人确认，请启用平台确认并重新发起；未执行写入",
          "GEWU_MAPPING_CONFIRMATION_REQUIRED");
      }
      const intent = record.intent;
      const binding = z.object({ project: positiveId, ontology: positiveId, effect: fingerprint,
        revision: fingerprint, scope: z.string().min(1) }).strict().parse(basis);
      const payload = write[2].payload;
      if (!write[0] || !source.questionId || source.confirmedBy !== executor.owner.userId ||
          source.sessionId !== write[1] || !source.runId || source.executionKind === "preview" ||
          ! ("use" in intent) || intent.use.applicationId !== "app-datagov-workbench" ||
          intent.use.useId !== "datagov-workbench-main" || intent.projectionId !== "builtin-product-gewu-modeling-session" ||
          intent.operation.handlerRef !== "gewu.writeOntology" || intent.intentId !== intentId || intent.outcome ||
          intent.initiator.domainId !== executor.owner.domainId || intent.initiator.userId !== executor.owner.userId ||
          !("call" in intent) || !isDeepStrictEqual(intent.call.input, input) || intent.confirmation.kind !== "impact" ||
          !isDeepStrictEqual(intent.basis, binding) || binding.project < 1 || binding.ontology !== write[0] ||
          binding.revision !== payload.expected_revision || binding.scope !== payload.scope_hash) rejectScope();
      if (binding.effect !== mappingEffect(binding.project, write[0], write[1], payload)) {
        throw new HttpError(409, "完整映射批次或转换参数已变化，请重新诊断并发起本人确认；未执行写入",
          "GEWU_MAPPING_CONFIRMATION_CHANGED");
      }
      const secret = process.env.DATAGOV_ASSERTION_SECRET?.trim();
      if (!secret) rejectScope();
      const body = JSON.stringify([binding.project, write[0], write[1], binding.effect, executor.owner.domainId,
        executor.owner.userId, source.runId, intentId, source.questionId, Math.floor(Date.now() / 1000) + 90]);
      approval = createHmac("sha256", secret).update("gewu.mapping.v1:" + body).digest("hex") + "." + body;
    }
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
    if (name === "deleteDatasources" && confirmedDatasourceDelete) {
      if (!confirmedDatasourceDelete.deletion_fingerprint)
        throw new HttpError(409, "缺少本次人工/平台确认所绑定的删除影响指纹，请重新读取并确认；未执行删除", "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED");
      const live = await datasourceDeletionImpact(host, confirmedDatasourceDelete.datasource_ids, confirmedDatasourceDelete.purge_files);
      if (confirmedDatasourceDelete.deletion_fingerprint !== live.fingerprint)
        throw new HttpError(409, "数据源删除影响范围、项目、所选 ID 或原件选项已变化，请重新发起确认；未执行删除", "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED");
      result = await method({ ...confirmedDatasourceDelete, user_confirmed: true, deletion_fingerprint: live.fingerprint });
    } else {
      if (approval && (!session || (basis as { project: number }).project !== session.projectId)) rejectScope();
      result = approval ? await method(...args, approval) : await method(...args);
    }
    if (write) {
      if (write[2].action === "apply_operations") {
        const checked = z.object({ effect: z.literal(write[2].payload.expected_effect), outcome: z.literal("applied"),
          change_set_id: positiveId, impact: structureImpact, readback: totals }).safeParse(result);
        if (!checked.success || !isDeepStrictEqual(checked.data.readback, checked.data.impact.after))
          throw new HttpError(409, "无法核实调整结果，请只读核对，勿重发", "GEWU_WRITE_UNVERIFIED");
      }
      if (write[2].action === "field_mappings") {
        const checked = z.object({ action: z.literal("field_mappings"), verification: z.object({
          verified: z.literal(true), requested_mapping_count: z.number().int().safe().nonnegative(),
          verified_mapping_keys: z.array(z.string()),
        }).strict() }).passthrough().safeParse(result);
        const expectedKeys = write[2].payload.field_mappings.map(mapping => String(mapping.id)).sort();
        if (!checked.success || checked.data.verification.requested_mapping_count !== expectedKeys.length ||
            !isDeepStrictEqual([...checked.data.verification.verified_mapping_keys].sort(), expectedKeys))
          throw new HttpError(409, "无法核实字段映射保存与回读，请只读核对，勿重复提交", "GEWU_WRITE_UNVERIFIED");
      }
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
  const mapping = z.object({
    action: z.literal("field_mappings"), saved_mapping_count: z.number().int().safe().nonnegative(),
    unchanged_mapping_keys: z.array(z.string()), verification: z.object({ verified: z.literal(true) }),
    deterministic_completion: z.object({ compile: z.unknown() }),
  }).safeParse(result);
  if (mapping.success) {
    const compile = z.record(z.unknown()).safeParse(mapping.data.deterministic_completion.compile);
    const count = (key: string) => {
      const value = z.number().int().safe().nonnegative().safeParse(compile.success ? compile.data[key] : undefined);
      return value.success ? value.data : "未核实";
    };
    return "字段映射定义已保存 " + mapping.data.saved_mapping_count +
      " 条，原样已存在并回读 " + mapping.data.unchanged_mapping_keys.length +
      " 条；规则生成 " + count("generated_count") + " 条，编译拒绝 " + count("rejected_count") +
      " 条。定义保存不代表规则可执行；请逐项查看拒绝与试跑回执并重新读取诊断，尚未检查同步就绪或发布版本。";
  }
  const adjusted = z.object({ action: z.literal("apply_operations"), readback: totals, change_set_id: positiveId }).safeParse(result);
  if (adjusted.success) {
    const r = adjusted.data.readback;
    return "工作稿已调整，变更集 " + adjusted.data.change_set_id + "。回读对象 " + r.entity + "，属性 " + r.attribute +
      "，关系 " + r.relationship + "，映射 " + r.mapping + "。请再读取 model 和 mappings 核对，未发布。";
  }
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
    inputSchema: name === "uploadSourceFile" ? fileSchema : name === "deleteDatasources" ? datasourceDeleteCall : argsSchema, resultSchema,
    ...(name === "saveDatasource" && { secretFields: saveDatasourceSecretFields }),
    async prepareCall(_host, call, { agentRun }) {
      if (name === "saveDatasource") {
        const [values, sourceId] = argsSchema.parse(call.input).args;
        if (!values || typeof values !== "object" || Array.isArray(values)
            || (sourceId !== undefined && !(Number.isSafeInteger(sourceId) && Number(sourceId) > 0))) rejectScope();
        return call;
      }
      if (name === "deleteDatasources") {
        const [payload] = datasourceDeleteCall.parse(call.input).args;
        const { fingerprint } = await datasourceDeletionImpact(_host, payload.datasource_ids, payload.purge_files);
        if (agentRun) {
          // First agent invocation has not yet been confirmed. Bind its exact scope now; never accept an
          // agent-supplied fingerprint or silently replace one already carried by a confirmed call.
          if (payload.user_confirmed !== false || payload.deletion_fingerprint !== undefined) rejectScope();
          return { ...call, input: { args: [{ ...payload, deletion_fingerprint: fingerprint }] } };
        }
        // A human-confirmed call must retain the fingerprint shown before the click. Fresh data is only
        // compared with that receipt; it must not be substituted for it.
        if (payload.user_confirmed !== true || !payload.deletion_fingerprint || payload.deletion_fingerprint !== fingerprint)
          throw new HttpError(409, "数据源删除影响范围、项目、所选 ID 或原件选项已变化，请重新读取并确认；未执行删除", "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED");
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
    describeConfirmation: name === "deleteDatasources" ? async (host, call) => {
      const [payload] = datasourceDeleteCall.parse(call.input).args;
      const { impact, rows, fingerprint } = await datasourceDeletionImpact(host, payload.datasource_ids, payload.purge_files);
      if (payload.deletion_fingerprint !== fingerprint)
        throw new HttpError(409, "数据源删除影响范围已变化，请重新读取后确认；未执行删除", "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED");
      return datasourceDeletionSummary(payload, impact, rows);
    } : name === "importPreparedTables" ? async (_host, call) => {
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
      const args = writeArgs.parse(argsSchema.parse(call.input).args);
      const [ontology, , { action, payload }] = args;
      if (action === "apply_operations") return { target: "本体工作稿 " + ontology, summary: (await inspectStructure(_host, args)).summary };
      if (action === "field_mappings") {
        return { target: "本体 " + ontology + " 的字段映射", summary: (await inspectMappingWrite(_host, args)).summary };
      }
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
        if (name === "writeOntology") {
          if (calls.length !== 1) rejectScope();
          const args = writeArgs.parse(argsSchema.parse(calls[0]!.input).args);
          if (args[2].action === "apply_operations") return inspectStructure(host, args);
          if (args[2].action === "field_mappings") return inspectMappingWrite(host, args);
        }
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
      try {
        const result = await invokeGeWu(host, name, input, intentId, basis, option);
        const message = name === "writeOntology" ? writeSummary(result) : undefined;
        return { kind: "success" as const, ...(message && { message }), data: { result }, affected: { objects: [], objectTypes: [] } };
      } catch (error) {
        // These refusals occur before any DataGov write request and have a definite no-write result.
        if (error instanceof HttpError && typeof error.code === "string" &&
            ["GEWU_MAPPING_CONFIRMATION_REQUIRED", "GEWU_STRUCTURE_CONFIRMATION_REQUIRED",
              "GEWU_MAPPING_CONFIRMATION_CHANGED"].includes(error.code))
          return { kind: "refusal" as const, code: error.code, message: error.message };
        throw error;
      }
    },
  };
}

export const gewuOperations = [
  ...reads.map(name => operation(name, false)),
  ...writes.map(name => operation(name, true)),
];
