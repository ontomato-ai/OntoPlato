import { createHash, createHmac } from "node:crypto";
import { isDeepStrictEqual } from "node:util";
import { z } from "zod";
import { runtimeJsonObjectSchema, runtimeJsonValueSchema } from "@ontomato/contracts/agent-runtime-values";
import { panelReadOperationJsonResultSchema } from "@ontomato/contracts/panel-operations";
import { panelFileInputSchema } from "@ontomato/contracts/panel-upload";
import { HttpError } from "../../utils/errors";
import { governanceApiBase, governanceSession, governanceErrorMessage } from "../data-sync/governance-session";
import type { PanelOperationHost, PanelServerOperation } from "../product-panels/server-operations";
import { panelUploadedBlob, type PanelUploadedFile } from "../product-panels/upload-store";
import { createLogger } from "../../logging/logger";
import { modelingMethods, reads, writes } from "./methods.mjs";
import { inspectPlatformOntologyPublish, platformOntologyPublishBlocked, publishPlatformOntologyDefinition, PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN } from "./platform-ontology-publish";

const logger = createLogger("gewu-operations");

function backendErrorDetail(payload: unknown): Record<string, unknown> | undefined {
  const error = payload && typeof payload === "object"
    ? (payload as { error?: { detail?: unknown } }).error : undefined;
  if (!error || typeof error.detail !== "string") return undefined;
  try {
    const parsed: unknown = JSON.parse(error.detail);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? parsed as Record<string, unknown> : undefined;
  } catch {
    return undefined;
  }
}

function writeLogFacts(input: Record<string, unknown>): string {
  try {
    const [ontology, , change] = argsSchema.parse(input).args as
      [unknown, unknown, { action?: unknown; payload?: Record<string, unknown> }];
    const payload = change?.payload ?? {};
    const revision = payload.expected_revision ?? payload.expected_effect ?? "-";
    const scope = payload.scope_hash ?? "-";
    return `action=${String(change?.action ?? "unknown")} expectedOntology=${String(ontology ?? "-")} expectedRevision=${String(revision)} scopeHash=${String(scope)}`;
  } catch {
    return "action=unknown expectedOntology=- expectedRevision=- scopeHash=-";
  }
}

const argsSchema = z.object({ args: z.array(runtimeJsonValueSchema).max(8) }).strict();
const platformPublishOptionsSchema = z.object({
  action: z.enum(["start", "resume", "stop"]).optional(),
  planId: z.string().regex(/^[a-f0-9]{64}$/).optional(),
  expectedBasisDigest: z.string().regex(/^[a-f0-9]{64}$/).optional(),
}).strict();
type PlatformPublishOptions = z.infer<typeof platformPublishOptionsSchema>;
function parsePlatformPublishInvocation(args: unknown[]): { ontologyId: number; options: PlatformPublishOptions } {
  if (args.length < 1 || args.length > 2) rejectScope();
  const ontologyId = positiveId.parse(args[0]);
  const parsed = args.length === 2 ? platformPublishOptionsSchema.safeParse(args[1]) : { success: true as const, data: {} };
  if (!parsed.success) rejectScope();
  const options = parsed.data;
  const action = options.action ?? "start";
  if (action === "start" && options.planId !== undefined) rejectScope();
  if (action !== "start" && !options.planId) rejectScope();
  return { ontologyId, options: { ...options, action } };
}
function assertPlatformPublishConfirmationMatchesBasis(basis: unknown, options: PlatformPublishOptions): void {
  const record = basis && typeof basis === "object" && !Array.isArray(basis) ? basis as Record<string, unknown> : null;
  if (!record || record.publishPlan === undefined) return;
  const expectedAction = record.action === "resume" || record.action === "stop" ? record.action : "start";
  const expectedPlan = typeof record.planHash === "string" ? record.planHash : "";
  const requestedAction = options.action ?? "start";
  if ((options.expectedBasisDigest !== undefined && options.expectedBasisDigest !== record.basisDigest) ||
      requestedAction !== expectedAction || (requestedAction !== "start" && options.planId !== expectedPlan) ||
      (requestedAction === "start" && options.planId !== undefined)) {
    throw new HttpError(409, "本次确认与当前分步发布动作或计划不一致，请重新核对后确认；未写入任何内容",
      "PLATFORM_ONTOLOGY_PUBLISH_BASIS_CHANGED");
  }
}
const fileSchema = z.object({ file: panelFileInputSchema }).strict();
const resultSchema = z.object({ result: z.unknown() }).strict();
// Native GeWu writes that correspond to the original DataGov metadata
// `requires_confirmation: true`, plus operations whose own execution guard
// requires an explicit destructive/impact confirmation. Non-listed writes keep
// confirmationPolicy "metadata" so ordinary draft, knowledge, question, layout
// and quality writes do not open a generic prompt.
const confirmationRequired = new Set([
  "applyAnalyticsSemantics",
  "publishAnalyticsSemantics",
  "applyApiSourceOnboarding",
  "applySourceChange",
  "approveSourceChange",
  "confirmAndPublishReleaseCandidate",
  "createSourceChangeSync",
  "createCanvasCompositionDataset",
  "deleteDatasources",
  "deleteOntologyModel",
  "publishCurrent",
  "materializeObjectComposition",
  "publishOntology",
  "publishPlatformOntology",
  "publishReleaseCandidate",
  "rollbackOntology",
  "sourceAction",
  "writeOntology",
]);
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
const logicalCompositionWrite = z.tuple([z.object({
  ontology_id: positiveId, composition_target: z.string().trim().min(1).max(200),
  composition_plan: z.record(z.unknown()).optional(), key_fields: z.array(z.string().min(1)).min(1).optional(),
  row_limit: positiveId.optional(),
  replace_existing_mappings: z.boolean().optional(), expected_preview_plan_digest: fingerprint,
  expected_composition_digest: fingerprint.optional(),
}).strict()]);
const snapshotCompositionWrite = z.tuple([z.object({
  kind: z.enum(["union", "join"]), name: z.string().trim().min(1).max(80),
  sources: z.array(z.object({ datasource_id: positiveId, table_name: z.string().min(1) }).strict()).min(2),
  key_fields: z.array(z.string().min(1)).min(1), columns: rows, joins: rows.optional(),
  grouping: z.record(z.unknown()).nullish(),
}).strict(), fingerprint]);

function compositionWriteArgs(name: string, input: unknown) {
  const { args } = argsSchema.parse(input);
  const schema = name === "materializeObjectComposition" ? logicalCompositionWrite : snapshotCompositionWrite;
  const parsed = schema.safeParse(args);
  if (!parsed.success) rejectScope();
  return parsed.data;
}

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
  if (name === "materializeObjectComposition" || name === "createCanvasCompositionDataset") {
    compositionWriteArgs(name, input);
    if (!intentId) rejectScope();
    const { panelOperationStore } = await import("../product-panels/operation-store");
    const record = await panelOperationStore.get(executor.owner, intentId);
    if (record.kind !== "current") rejectScope();
    const intent = record.intent;
    const { source } = intent;
    if (!intent.dispatched || intent.invalidated || intent.outcome || intent.operation.handlerRef !== `gewu.${name}` ||
        intent.initiator.domainId !== executor.owner.domainId || intent.initiator.userId !== executor.owner.userId ||
        !("call" in intent) || !isDeepStrictEqual(intent.call.input, input) || intent.confirmation.kind !== "impact" ||
        (source.kind === "agent-page" && (source.autoMode !== false || !source.questionId || source.confirmedBy !== executor.owner.userId)) ||
        (name === "materializeObjectComposition" && source.kind !== "agent-page")) rejectScope();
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
    const pathname = path.split("?")[0]!;
    if (!session || !(pathname === "/v1/ai/conversations/context-resources/search" || /^\/v1\/(?:auth|projects|ontology|data-access|knowledge|analytics-semantics|quality|file-onboarding)\//.test(path))
        || /(?:^|\/)\.{1,2}(?:\/|$)|%2[ef]|%5c|[\\#]/i.test(pathname)) rejectScope();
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
      const backendCode = payload && typeof payload === "object"
        ? (payload as { error?: { code?: unknown } }).error?.code : undefined;
      const code = typeof backendCode === "string" && /^[A-Za-z0-9_.:-]{1,120}$/.test(backendCode)
        ? backendCode : "GEWU_BACKEND_REFUSED";
      const actual = backendErrorDetail(payload);
      const actualFacts = actual
        ? `actualOntology=${String(actual.actual_ontology_id ?? "-")} actualStatus=${String(actual.actual_status ?? "-")} actualVersion=${String(actual.actual_version ?? "-")} actualScopeRevision=${String(actual.scope_revision ?? "-")}`
        : "actualOntology=- actualStatus=- actualVersion=- actualScopeRevision=-";
      const envelopeCode = Number(payload?.code);
      const effectiveStatus = response.ok
        ? (Number.isInteger(envelopeCode) && envelopeCode >= 400 ? envelopeCode : 422)
        : response.status;
      if (write) {
        logger.warn(
          `gewu write refused intent=${intentId ?? "-"} ${writeLogFacts(input)} ${actualFacts} code=${code} httpStatus=${effectiveStatus}`
        );
      }
      throw new HttpError(effectiveStatus,
        governanceErrorMessage(payload) ?? "数据治理服务未完成请求", code,
        actual ? { ...actual, backendStatus: response.status } : { backendStatus: response.status });
    }
    return payload?.data ?? payload;
  }, async (path, body) => {
    const response = await host.requestWorkbench("/assistant/" + path, body === undefined ? {} : {
      method: "POST", body: JSON.stringify(body), headers: { "Content-Type": "application/json" },
    });
    if (!response.ok) throw new HttpError(response.status, "无法读取建模智能体配置", "GEWU_AGENT_UNAVAILABLE");
    return response.json();
  }, {
    preview: (ontologyId: number, options?: PlatformPublishOptions) => {
      const parsed = options === undefined ? { action: "start" as const } : platformPublishOptionsSchema.parse(options);
      return inspectPlatformOntologyPublish(host, ontologyId, {
        ignoredIntentId: intentId,
        action: parsed.action ?? "start",
        ...(parsed.planId ? { planId: parsed.planId } : {}),
      });
    },
    execute: (ontologyId: number, options?: PlatformPublishOptions) => {
      assertPlatformPublishConfirmationMatchesBasis(basis, options ?? { action: "start" });
      return publishPlatformOntologyDefinition(host, ontologyId, basis, intentId);
    },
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
    } else if (name === "materializeObjectComposition") {
      const [payload] = logicalCompositionWrite.parse(args);
      const secret = process.env.DATAGOV_ASSERTION_SECRET?.trim();
      if (!secret || !session) rejectScope();
      const body = JSON.stringify([session.projectId, payload.ontology_id, payload.expected_preview_plan_digest,
        Math.floor(Date.now() / 1000) + 90]);
      const signature = createHmac("sha256", secret).update("gewu.composition.v1:" + body).digest("hex");
      result = await method(payload, signature + "." + body);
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

export interface UnsettledGewuWriteReadback {
  readonly verifiedNotApplied: boolean;
  readonly reason: string;
  readonly projectId: number;
  readonly ontologyId: number;
  readonly summary: string;
  readonly evidence: {
    readonly status: string | null;
    readonly version: string | null;
    readonly objectCount: number;
    readonly attributeCount: number;
    readonly relationshipCount: number;
    readonly expectedKeyCount: number;
    readonly matchedKeyCount: number;
  };
}

function readbackKey(value: unknown): string {
  return typeof value === "string" ? value.trim().toLowerCase() : "";
}

function firstReadbackKey(...values: unknown[]): string {
  for (const value of values) {
    const key = readbackKey(value);
    if (key) return key;
  }
  return "";
}

type RelationshipComparison = {
  readonly keyForms: ReadonlySet<string>;
  readonly sourceForms: ReadonlySet<string>;
  readonly targetForms: ReadonlySet<string>;
  readonly predicateForms: ReadonlySet<string>;
};

function readbackText(value: unknown): string {
  if (typeof value === "string") return value.trim();
  if (typeof value === "number" || typeof value === "bigint") return Number(value) === 0 ? "" : String(value).trim();
  if (typeof value === "boolean") return value ? "true" : "";
  return "";
}

function firstReadbackText(...values: unknown[]): string {
  for (const value of values) {
    const text = readbackText(value);
    if (text) return text;
  }
  return "";
}

function firstRelationshipKey(...values: unknown[]): string {
  return firstReadbackText(...values).toLowerCase();
}

function isReadbackRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

// Mirrors the write adapter's _as_list boundary: a single object is treated as a
// one-item list and non-object entries are ignored on both the top level and inside
// objects[].relationships / objects[].relations.
function relationshipRecords(value: unknown): Record<string, unknown>[] {
  if (value == null) return [];
  const rows = Array.isArray(value) ? value : [value];
  return rows.filter(isReadbackRecord);
}

const TECHNICAL_IDENTIFIER_MAX_LENGTH = 64;
// Mirrors services/ontology_technical_identity.py:CROSS_DB_RESERVED_WORDS.
const CROSS_DB_RESERVED_WORDS = new Set([
  "all", "and", "any", "as", "asc", "at", "authorization", "begin",
  "between", "both", "by", "case", "cast", "check", "collate", "column",
  "commit", "constraint", "create", "cross", "current", "current_date",
  "current_time", "current_timestamp", "current_user", "cursor", "database",
  "declare", "default", "delete", "desc", "distinct", "drop", "else", "end",
  "escape", "except", "exec", "execute", "exists", "false", "fetch", "first",
  "for", "foreign", "from", "full", "function", "grant", "group", "having",
  "if", "in", "index", "inner", "insert", "intersect", "into", "is", "join",
  "key", "last", "left", "like", "limit", "natural", "not", "null", "offset",
  "on", "only", "or", "order", "outer", "over", "primary", "procedure",
  "references", "return", "returns", "revoke", "right", "rollback", "row",
  "rows", "savepoint", "schema", "select", "set", "some", "table", "then",
  "to", "transaction", "trigger", "true", "union", "unique", "update", "user",
  "using", "values", "view", "when", "where", "while", "with",
]);

// Mirrors normalize_technical_identifier(force_fold=True): NFKD-to-ASCII,
// camelCase splitting, snake_case folding, digit prefixing, deterministic hash
// suffixing for non-ASCII/overlong input, and the 64-character limit.
function normalizeTechnicalKey(value: unknown): string {
  const source = readbackText(value);
  if (!source) return "";
  const asciiSource = [...source.normalize("NFKD")]
    .filter(char => (char.codePointAt(0) ?? 0x80) <= 0x7F).join("");
  const containsNonAscii = [...source].some(char => (char.codePointAt(0) ?? 0) > 127);
  let folded = asciiSource
    .replace(/([A-Z])(?=[A-Z][a-z])/g, "$1_")
    .replace(/([a-z0-9])(?=[A-Z])/g, "$1_")
    .replace(/[^0-9A-Za-z_]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
  if (folded && /^[0-9]/.test(folded)) folded = `t_${folded}`;
  const needsSuffix = containsNonAscii || folded.length > TECHNICAL_IDENTIFIER_MAX_LENGTH;
  const digest = createHash("sha256").update(source, "utf8").digest("hex").slice(0, 10);
  if (!folded) folded = `field_${digest}`;
  else if (needsSuffix) {
    const suffix = `_${digest}`;
    folded = `${folded.slice(0, TECHNICAL_IDENTIFIER_MAX_LENGTH - suffix.length).replace(/_+$/g, "")}${suffix}`;
  }
  return folded.slice(0, TECHNICAL_IDENTIFIER_MAX_LENGTH);
}

// Include the legacy lower-case form for conservative compatibility, the
// canonical write form, and (for attributes) the reserved-word f_ form.
function technicalKeyForms(value: unknown, avoidReserved = false): Set<string> {
  const source = readbackText(value);
  const forms = new Set<string>();
  if (!source) return forms;
  forms.add(source.toLowerCase());
  const folded = normalizeTechnicalKey(source);
  if (folded) {
    forms.add(folded);
    if (avoidReserved && CROSS_DB_RESERVED_WORDS.has(folded.toLowerCase())) {
      forms.add(`f_${folded}`.slice(0, TECHNICAL_IDENTIFIER_MAX_LENGTH));
    }
  }
  return forms;
}

function technicalKeyIdentity(value: unknown, avoidReserved = false): string {
  const forms = [...technicalKeyForms(value, avoidReserved)];
  return forms[forms.length - 1] ?? "";
}

// The write adapter preserves an exact existing key, reuses an existing key
// whose force-folded identity matches, otherwise stores the canonical key
// (including the attribute-only reserved-word prefix). Tag raw and normalized
// forms so expected inputs can include the canonical output without making a
// readback key prove an unrelated canonical form.
function writeContractKeyForms(value: unknown, side: "expected" | "readback", avoidReserved: boolean): Set<string> {
  const source = readbackText(value);
  const forms = new Set<string>();
  if (!source) return forms;
  forms.add(`raw\0${source}`);
  const folded = normalizeTechnicalKey(source);
  if (folded) {
    forms.add(`norm\0${folded}`);
    if (side === "expected") {
      const canonical = avoidReserved && CROSS_DB_RESERVED_WORDS.has(folded.toLowerCase())
        ? `f_${folded}`.slice(0, TECHNICAL_IDENTIFIER_MAX_LENGTH) : folded;
      forms.add(`raw\0${canonical}`);
    }
  }
  return forms;
}

function predicateSignalForms(value: unknown): Set<string> {
  const source = readbackText(value);
  if (!source) return new Set();
  const lower = source.toLowerCase();
  const technical = lower.replace(/[\s-]+/g, "_").replace(/^_+|_+$/g, "");
  return new Set([lower, technical].filter(Boolean));
}

function addSignalForms(target: Set<string>, values: Iterable<string>): void {
  for (const value of values) target.add(value);
}

function setsIntersect(left: ReadonlySet<string>, right: ReadonlySet<string>): boolean {
  for (const value of left) if (right.has(value)) return true;
  return false;
}

type TechnicalKeySignal = {
  readonly identity: string;
  readonly forms: ReadonlySet<string>;
};

type ExpectedObjectSignals = {
  readonly forms: Set<string>;
  readonly attributes: Map<string, Set<string>>;
};

function consistentTechnicalKeySignal(
  item: Record<string, unknown>,
  keys: readonly string[],
  label: string,
  avoidReserved: boolean,
): TechnicalKeySignal | null {
  const values = keys.map(key => readbackText(item[key])).filter(Boolean);
  if (!values.length) return null;
  const identities = new Set(values.map(value => technicalKeyIdentity(value, avoidReserved)).filter(Boolean));
  if (identities.size !== 1) {
    throw new HttpError(409, `${label}别名互相矛盾，无法可靠比对，未解除阻止。`,
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  const forms = new Set<string>();
  for (const value of values) addSignalForms(forms, writeContractKeyForms(value, "readback", avoidReserved));
  return { identity: [...identities][0]!, forms };
}

// OntologyRepository._class_snapshot_payload exports entity_key and class_name
// as the same technical identity; class_key is accepted as a legacy alias.
function readbackObjectKeySignal(item: Record<string, unknown>): TechnicalKeySignal {
  const signal = consistentTechnicalKeySignal(item,
    ["entity_key", "class_name", "class_key"], "可信回读对象键", false);
  if (!signal) {
    throw new HttpError(409, "可信回读存在不可识别的对象条目，无法证明完整，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return signal;
}

// _attribute_payload exports attr_key as authoritative. name/name_en/name_zh
// are presentation labels, so they must not contradict a reserved import key
// such as attr_key=f_order/name_en=order. If attr_key is absent, structured
// aliases are accepted only when they identify one unambiguous canonical key.
function readbackAttributeKeySignal(item: Record<string, unknown>): TechnicalKeySignal {
  const technical = consistentTechnicalKeySignal(item,
    ["attr_key", "attribute_key", "key"], "可信回读属性键", true);
  if (technical) return technical;
  const fallback = consistentTechnicalKeySignal(item,
    ["name_en", "name", "name_zh"], "可信回读属性名称别名", true);
  if (!fallback) {
    throw new HttpError(409, "可信回读存在不可识别的属性条目，无法证明完整，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return fallback;
}

// Batch-write input priority is class_name > entity_key > class_key, and the
// selected key is then passed through canonical_technical_key.
function expectedObjectKeySignal(item: Record<string, unknown>): TechnicalKeySignal {
  const raw = firstReadbackText(item.class_name, item.entity_key, item.class_key);
  if (!raw) {
    throw new HttpError(409, "本批新增对象缺少稳定标识，无法证明未写入，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return { identity: technicalKeyIdentity(raw, false), forms: writeContractKeyForms(raw, "expected", false) };
}

// adapter_batch_write_ontology selects existing_attr_key > attr_key > name_en;
// it skips an attribute with none of those fields. Attribute normalization then
// runs canonical_technical_key(..., avoid_reserved=True).
function expectedAttributeKeySignal(item: Record<string, unknown>): TechnicalKeySignal {
  const raw = firstReadbackText(item.existing_attr_key, item.attr_key, item.name_en);
  if (!raw) {
    throw new HttpError(409, "本批新增对象属性缺少可写入的技术标识，无法证明未写入，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return { identity: technicalKeyIdentity(raw, true), forms: writeContractKeyForms(raw, "expected", true) };
}
function consistentTechnicalAlias(item: Record<string, unknown>, keys: readonly string[], label: string): string {
  const values = keys.map(key => readbackText(item[key])).filter(Boolean);
  if (!values.length) return "";
  const identities = new Set(values.map(value => technicalKeyIdentity(value)).filter(Boolean));
  if (identities.size > 1) {
    throw new HttpError(409, `${label}别名互相矛盾，无法可靠比对，未解除阻止。`,
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return values[0]!;
}

function consistentTextAlias(item: Record<string, unknown>, keys: readonly string[], label: string): string {
  const values = keys.map(key => readbackText(item[key])).filter(Boolean);
  if (!values.length) return "";
  if (new Set(values.map(value => value.toLowerCase())).size > 1) {
    throw new HttpError(409, `${label}别名互相矛盾，无法可靠比对，未解除阻止。`,
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return values[0]!;
}

function consistentPredicateAlias(item: Record<string, unknown>, keys: readonly string[], label: string): string {
  const values = keys.map(key => readbackText(item[key])).filter(Boolean);
  if (!values.length) return "";
  let common = predicateSignalForms(values[0]);
  for (const value of values.slice(1)) {
    const next = predicateSignalForms(value);
    common = new Set([...common].filter(form => next.has(form)));
  }
  if (!common.size) {
    throw new HttpError(409, `${label}别名互相矛盾，无法可靠比对，未解除阻止。`,
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return values[0]!;
}

function relationshipSignature(item: Record<string, unknown>) {
  const source = firstRelationshipKey(item.source_entity_key, item.from_entity_key, item.source_class, item.from);
  const target = firstRelationshipKey(item.target_entity_key, item.to_entity_key, item.target_class, item.to);
  const predicate = firstRelationshipKey(item.predicate_zh, item.predicate, item.display_name, item.name);
  return { relationKey: firstRelationshipKey(item.relationship_key), source, target, predicate,
    summary: `${source}\0${target}\0${predicate}` };
}

// Mirrors _merge_object_level_relationships in the DataGov ontology adapter:
// top-level relationships come first, nested relationships (or the relations alias)
// inherit the owning object as source when omitted, and nested duplicates are
// skipped by relationship key or by the write-side semantic signature.
function mergeObjectLevelRelationships(
  objects: readonly Record<string, unknown>[],
  relationships: unknown,
): Record<string, unknown>[] {
  const merged = relationshipRecords(relationships).map(item => ({ ...item }));
  const existingKeys = new Set(merged.map(item => firstRelationshipKey(item.relationship_key)).filter(Boolean));
  const existingSignatures = new Set(merged.map(item => relationshipSignature(item).summary));
  for (const object of objects) {
    if (!isReadbackRecord(object)) continue;
    const objectKey = firstReadbackText(object.class_name, object.entity_key, object.class_key);
    const nested = object.relationships == null ? object.relations : object.relationships;
    for (const raw of relationshipRecords(nested)) {
      const relation = { ...raw };
      if (!firstReadbackText(relation.source_entity_key, relation.from_entity_key, relation.source_class, relation.from)) {
        relation.source_entity_key = objectKey;
      }
      const signature = relationshipSignature(relation);
      if (signature.relationKey && existingKeys.has(signature.relationKey)) continue;
      if (signature.source && signature.target && signature.predicate && existingSignatures.has(signature.summary)) continue;
      merged.push(relation);
      existingSignatures.add(signature.summary);
      if (signature.relationKey) existingKeys.add(signature.relationKey);
    }
  }
  return merged;
}

// Shared count contract for the workbench unsettled-write view and the trusted
// batch_write reconciliation. Relationships include both top-level
// payload.relationships and objects[].relationships / objects[].relations, with
// the same source inheritance and key/semantic deduplication used by
// mergeObjectLevelRelationships.
export function unsettledGewuWriteCounts(input: Record<string, unknown>) {
  const args = (input as { args?: unknown }).args;
  const change = Array.isArray(args) ? args[2] : undefined;
  const payload = change && typeof change === "object" && !Array.isArray(change)
    ? (change as { payload?: unknown }).payload : undefined;
  const body = payload && typeof payload === "object" && !Array.isArray(payload)
    ? payload as Record<string, unknown> : {};
  const rows = (value: unknown) => value == null ? []
    : (Array.isArray(value) ? value : [value]).filter(item => item && typeof item === "object" && !Array.isArray(item)) as Record<string, unknown>[];
  // batch_write only writes attributes nested under payload.objects; R2 reconciliation uses the same scope.
  const objects = rows(body.objects);
  const attributes = objects.reduce((count, item) => count + rows(item.attributes).length, 0);
  const relationships = mergeObjectLevelRelationships(objects, body.relationships);
  return { objects: objects.length, attributes, relationships: relationships.length, domains: rows(body.domains).length };
}
function relationshipComparison(
  sourceRaw: string,
  targetRaw: string,
  predicateZh: string,
  predicateEn: string,
  keyValue: unknown,
): RelationshipComparison {
  const sourceForms = technicalKeyForms(sourceRaw);
  const targetForms = technicalKeyForms(targetRaw);
  const predicateForms = new Set<string>();
  addSignalForms(predicateForms, predicateSignalForms(predicateZh));
  addSignalForms(predicateForms, predicateSignalForms(predicateEn));
  if (!sourceForms.size || !targetForms.size || !predicateForms.size) {
    throw new HttpError(409, "关系缺少可可靠比对的端点或中英文谓词，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return { keyForms: technicalKeyForms(keyValue), sourceForms, targetForms, predicateForms };
}

function readbackRelationshipComparison(item: Record<string, unknown>): RelationshipComparison {
  const sourceRaw = consistentTechnicalAlias(item,
    ["from_class", "source_entity_key", "from_entity_key", "source_class", "from"], "可信回读关系源端点");
  const targetRaw = consistentTechnicalAlias(item,
    ["to_class", "target_entity_key", "to_entity_key", "target_class", "to"], "可信回读关系目标端点");
  const predicateZh = consistentTextAlias(item,
    ["predicate_zh", "edge_alias", "display_name", "name", "predicate"], "可信回读关系中英文谓词");
  const predicateEn = consistentPredicateAlias(item,
    ["predicate_en", "edge_name"], "可信回读关系英文谓词");
  if (!sourceRaw || !targetRaw || !predicateZh || !predicateEn) {
    throw new HttpError(409, "可信回读关系缺少完整端点或中英文谓词，无法可靠比对，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  return relationshipComparison(sourceRaw, targetRaw, predicateZh, predicateEn, item.relationship_key);
}

function expectedRelationshipComparisons(merged: readonly Record<string, unknown>[]): RelationshipComparison[] {
  const expectations: RelationshipComparison[] = [];
  const keyed = new Map<string, { tripleIdentity: string; comparison: RelationshipComparison }>();
  for (const item of merged) {
    const sourceRaw = consistentTechnicalAlias(item,
      ["source_entity_key", "from_entity_key", "source_class", "from"], "本批关系源端点");
    const targetRaw = consistentTechnicalAlias(item,
      ["target_entity_key", "to_entity_key", "target_class", "to"], "本批关系目标端点");
    const predicateZh = consistentTextAlias(item,
      ["predicate_zh", "display_name", "name", "predicate", "edge_alias"], "本批关系中英文谓词");
    const predicateEn = consistentPredicateAlias(item,
      ["predicate_en", "edge_name"], "本批关系英文谓词");
    if (!sourceRaw || !targetRaw || !predicateZh || !predicateEn) {
      throw new HttpError(409, "本批关系缺少完整端点或中英文谓词，无法可靠比对，未解除阻止。",
        "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
    }
    const comparison = relationshipComparison(sourceRaw, targetRaw, predicateZh, predicateEn, item.relationship_key);
    const keyIdentity = technicalKeyIdentity(item.relationship_key);
    if (keyIdentity) {
      const tripleIdentity = [
        technicalKeyIdentity(sourceRaw),
        technicalKeyIdentity(targetRaw),
        [...predicateSignalForms(predicateZh)].sort().join("|"),
        [...predicateSignalForms(predicateEn)].sort().join("|"),
      ].join("\0");
      const prior = keyed.get(keyIdentity);
      if (prior) {
        if (prior.tripleIdentity !== tripleIdentity) {
          throw new HttpError(409, "本批关系键对应不一致的语义三元组，无法可靠比对，未解除阻止。",
            "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
        }
        continue;
      }
      keyed.set(keyIdentity, { tripleIdentity, comparison });
    }
    expectations.push(comparison);
  }
  return expectations;
}

function relationshipComparisonHit(
  expected: RelationshipComparison,
  readbackRelationships: readonly RelationshipComparison[],
): boolean {
  if ([...expected.keyForms].some(form => readbackRelationships.some(item => item.keyForms.has(form)))) return true;
  return readbackRelationships.some(item =>
    setsIntersect(expected.sourceForms, item.sourceForms)
    && setsIntersect(expected.targetForms, item.targetForms)
    && setsIntersect(expected.predicateForms, item.predicateForms));
}

function hasIncompleteReadbackMarker(value: unknown): boolean {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const row = value as Record<string, unknown>;
  if (row.truncated === true || row.partial === true || row.complete === false || row.filtered === true
      || row.permissionFiltered === true || row.omitted === true) return true;
  for (const key of ["omittedCount", "truncatedCount"]) {
    const count = Number(row[key]);
    if (Number.isFinite(count) && count > 0) return true;
  }
  return false;
}

/**
 * Prove a dispatched unknown GeWu batch_write did not apply, using the owner's
 * authorized readback of the exact ontology. This deliberately fails closed for
 * updates, malformed reads, a different project/ontology, or any expected key
 * still present in the readback. It never retries or mutates the ontology.
 */
export async function verifyUnsettledGewuWrite(
  host: PanelOperationHost,
  input: Record<string, unknown>,
): Promise<UnsettledGewuWriteReadback> {
  const outer = argsSchema.safeParse(input);
  const parsed = outer.success ? writeArgs.safeParse(outer.data.args) : null;
  if (!parsed?.success || parsed.data[2].action !== "batch_write") {
    throw new HttpError(409,
      "只有可核验的 batch_write 新增批次支持可信回读结清；其他动作仍需人工只读核对，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  const [ontologyId, , change] = parsed.data;
  const payload = change.payload as Record<string, unknown>;
  if (!Number.isSafeInteger(ontologyId) || ontologyId < 1) {
    throw new HttpError(409, "未结算写入缺少可回读的本体标识，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  const session = await governanceSession(host.executor.owner);
  const model = await invokeGeWu(host, "readOntologyModel", { args: [ontologyId] });
  // The owner GET /v1/ontology/:id contract is OntologyResponse(model_json=export_snapshot)
  // with full classes/relationships/domains arrays; it has no pagination parameters.
  const row = model && typeof model === "object" && !Array.isArray(model) ? model as Record<string, unknown> : null;
  const rowNamespace = typeof row?.namespace === "string" ? row.namespace.trim() : "";
  const rowVersion = typeof row?.version === "string" ? row.version.trim() : "";
  const rowStatus = typeof row?.status === "string" ? row.status.trim() : "";
  if (!row || Number(row.project_id) !== session.projectId || Number(row.id) !== ontologyId) {
    throw new HttpError(409, "可信回读的项目或本体与目标不一致，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_TARGET_CHANGED");
  }
  if (!rowNamespace || !rowVersion || !rowStatus || row.created_at == null || row.updated_at == null) {
    throw new HttpError(409, "可信回读缺少完整本体标识或响应契约字段，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  let graph: Record<string, unknown>;
  try {
    const raw = row.model_json;
    const parsedGraph = typeof raw === "string" ? JSON.parse(raw) : raw;
    if (!parsedGraph || typeof parsedGraph !== "object" || Array.isArray(parsedGraph))
      throw new Error("model shape");
    graph = parsedGraph as Record<string, unknown>;
  } catch {
    throw new HttpError(409, "可信回读没有返回可用于核验的完整本体结构，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  if (hasIncompleteReadbackMarker(row) || hasIncompleteReadbackMarker(graph)
      || hasIncompleteReadbackMarker(graph.metadata)
      || graph.namespace !== rowNamespace || graph.version !== rowVersion || graph.status !== rowStatus
      || !Object.hasOwn(graph, "classes") || !Object.hasOwn(graph, "relationships") || !Object.hasOwn(graph, "domains")
      || !Array.isArray(graph.classes) || !Array.isArray(graph.relationships) || !Array.isArray(graph.domains)
      || !Array.isArray(graph.actions) || !Array.isArray(graph.functions)
      || !graph.layout || typeof graph.layout !== "object" || Array.isArray(graph.layout)
      || !graph.metadata || typeof graph.metadata !== "object" || Array.isArray(graph.metadata)) {
    throw new HttpError(409, "可信回读缺少完整对象、域、关系数组或存在截断/过滤标记，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  const classes = graph.classes as Record<string, unknown>[];
  const domains = graph.domains as Record<string, unknown>[];
  const relationships = graph.relationships as Record<string, unknown>[];
  const readbackClasses: Array<{ readonly forms: ReadonlySet<string>; readonly attributes: ReadonlySet<string>[] }> = [];
  for (const item of classes) {
    if (!item || typeof item !== "object" || Array.isArray(item) || !Array.isArray(item.attributes)) {
      throw new HttpError(409, "可信回读存在不可识别的对象条目，无法证明完整，未解除阻止。",
        "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
    }
    const classSignal = readbackObjectKeySignal(item);
    const attributeSignals: ReadonlySet<string>[] = [];
    for (const rawAttribute of item.attributes) {
      if (!rawAttribute || typeof rawAttribute !== "object" || Array.isArray(rawAttribute)) {
        throw new HttpError(409, "可信回读存在不可识别的属性条目，无法证明完整，未解除阻止。",
          "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
      }
      attributeSignals.push(readbackAttributeKeySignal(rawAttribute as Record<string, unknown>).forms);
    }
    readbackClasses.push({ forms: classSignal.forms, attributes: attributeSignals });
  }
  if (domains.some(item => !item || typeof item !== "object" || Array.isArray(item)
      || !firstReadbackKey(item.domain_key, item.domain, item.key, item.name_zh, item.name))) {
    throw new HttpError(409, "可信回读存在不可识别的业务域条目，无法证明完整，未解除阻止。",
      "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  }
  const readbackRelationships = relationships.map(item => readbackRelationshipComparison(item));
  const objects = Array.isArray(payload.objects) ? payload.objects as Record<string, unknown>[] : [];
  if (!objects.length) throw new HttpError(409, "未结算写入缺少可核验的新增对象，未解除阻止。",
    "GEWU_WRITE_RECONCILIATION_UNCERTAIN");

  const expectedObjects = new Map<string, ExpectedObjectSignals>();
  for (const item of objects) {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      throw new HttpError(409, "本批新增对象格式不可识别，无法证明未写入，未解除阻止。",
        "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
    }
    const objectSignal = expectedObjectKeySignal(item);
    let expectedObject = expectedObjects.get(objectSignal.identity);
    if (!expectedObject) {
      expectedObject = { forms: new Set<string>(), attributes: new Map<string, Set<string>>() };
      expectedObjects.set(objectSignal.identity, expectedObject);
    }
    addSignalForms(expectedObject.forms, objectSignal.forms);
    if (Object.hasOwn(item, "attributes") && !Array.isArray(item.attributes)) {
      throw new HttpError(409, "本批新增对象属性列表不可识别，无法证明未写入，未解除阻止。",
        "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
    }
    for (const rawAttribute of Array.isArray(item.attributes) ? item.attributes : []) {
      if (!rawAttribute || typeof rawAttribute !== "object" || Array.isArray(rawAttribute)) {
        throw new HttpError(409, "本批新增对象包含不可识别的属性条目，无法证明未写入，未解除阻止。",
          "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
      }
      const attributeSignal = expectedAttributeKeySignal(rawAttribute as Record<string, unknown>);
      let attributeForms = expectedObject.attributes.get(attributeSignal.identity);
      if (!attributeForms) {
        attributeForms = new Set<string>();
        expectedObject.attributes.set(attributeSignal.identity, attributeForms);
      }
      addSignalForms(attributeForms, attributeSignal.forms);
    }
  }
  const payloadDomains = Array.isArray(payload.domains) ? payload.domains as Record<string, unknown>[] : [];
  const domainKeys = payloadDomains.map(item => firstReadbackKey(item.domain_key, item.domain, item.key, item.name_zh, item.name));
  if (domainKeys.some(key => !key)) throw new HttpError(409, "本批业务域存在不可识别键，无法证明未写入，未解除阻止。",
    "GEWU_WRITE_RECONCILIATION_UNCERTAIN");
  const expectedDomainKeys = new Set(domainKeys);
  const expectedRelationships = expectedRelationshipComparisons(
    mergeObjectLevelRelationships(objects, payload.relationships),
  );

  const domainNames = new Set(domains.flatMap(item => [
    firstReadbackKey(item.domain_key), firstReadbackKey(item.domain), firstReadbackKey(item.key), firstReadbackKey(item.name_zh), firstReadbackKey(item.name),
  ]).filter(Boolean));
  let matchedKeyCount = 0;
  for (const expectedObject of expectedObjects.values()) {
    const matchedClasses = readbackClasses.filter(item => setsIntersect(expectedObject.forms, item.forms));
    if (!matchedClasses.length) continue;
    matchedKeyCount += 1;
    for (const attributeForms of expectedObject.attributes.values()) {
      if (matchedClasses.some(item => item.attributes.some(forms => setsIntersect(attributeForms, forms)))) {
        matchedKeyCount += 1;
      }
    }
  }
  matchedKeyCount += [...expectedDomainKeys].filter(key => key !== null && domainNames.has(key)).length
    + expectedRelationships.filter(expected => relationshipComparisonHit(expected, readbackRelationships)).length;
  const expectedAttributeCount = [...expectedObjects.values()]
    .reduce((count, item) => count + item.attributes.size, 0);
  const expectedKeyCount = expectedObjects.size + expectedAttributeCount
    + expectedDomainKeys.size + expectedRelationships.length;
  const status = typeof row.status === "string" ? row.status : null;
  const version = typeof row.version === "string" ? row.version : null;
  const attributeCount = classes.reduce((count, item) => count + (Array.isArray(item.attributes) ? item.attributes.length : 0), 0);
  const evidence = {
    status, version, objectCount: classes.length, attributeCount,
    relationshipCount: relationships.length, expectedKeyCount, matchedKeyCount,
  };
  const summary = `project=${session.projectId} expectedOntology=${ontologyId} action=batch_write status=${status ?? "-"} ` +
    `actualOntology=${ontologyId} actualVersion=${version ?? "-"} objects=${classes.length} attributes=${attributeCount} ` +
    `relationships=${relationships.length} expectedKeys=${expectedKeyCount} matchedKeys=${matchedKeyCount}`;
  return {
    verifiedNotApplied: matchedKeyCount === 0,
    reason: matchedKeyCount === 0 ? "可信回读未发现本批目标对象、属性、业务域或关系" : "可信回读仍包含本批目标对象、属性、业务域或关系",
    projectId: session.projectId, ontologyId, summary, evidence,
  };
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

function analyticsSemanticsAction(value: unknown): "upsert_assets" | "delete_assets" {
  const row = value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
  if (!row || Object.keys(row).some(key => !["op", "assets", "asset_ids"].includes(key))) rejectScope();
  const action = row.op === undefined || row.op === "" ? "upsert_assets" : row.op;
  if (action === "delete_assets") {
    if (!Array.isArray(row.asset_ids) || row.asset_ids.length === 0
        || row.asset_ids.some(id => !Number.isSafeInteger(Number(id)) || Number(id) <= 0)) rejectScope();
    return action;
  }
  if (action !== "upsert_assets") rejectScope();
  if (!Array.isArray(row.assets) || row.assets.length === 0 || row.assets.length > 50) rejectScope();
  for (const raw of row.assets) {
    const asset = raw && typeof raw === "object" && !Array.isArray(raw) ? raw as Record<string, unknown> : null;
    if (!asset || Object.keys(asset).some(key => !["id", "asset_type", "name", "term", "title", "description", "definition",
      "aliases", "expression", "conditions", "ontology_refs", "field_refs", "question_refs", "evidence_refs", "confidence",
      "metadata", "metadata_json"].includes(key))) rejectScope();
    const assetType = String(asset.asset_type || "");
    if (!["term", "rule"].includes(assetType) || !String(asset.name ?? asset.term ?? asset.title ?? "").trim()) rejectScope();
    if (asset.id !== undefined && (!Number.isSafeInteger(Number(asset.id)) || Number(asset.id) <= 0)) rejectScope();
  }
  return action;
}
function operation(name: string, write: boolean): PanelServerOperation {
  const id = "gewu." + name;
  const common = {
    kind: "action", handlerRef: id, binding: { kind: "PlatformOperation", id }, batch: false,
  } as const;
  if (!write) return {
    ...common, effect: "read", labelKey: name === "previewPlatformOntologyPublish" ? "panels.gewu.previewPlatformOntologyPublish" : "panels.gewu.read", target: { source: "none" },
    targetSchema: z.undefined(), inputSchema: argsSchema, resultSchema: panelReadOperationJsonResultSchema,
    async execute(host, { input }) {
      return { kind: "json", value: await invokeGeWu(host, name, input) };
    },
  };
  return {
    ...common, effect: "write", confirmationPolicy: "metadata",
    labelKey: name === "deleteOntologyModel" ? "panels.gewu.removeModel"
      : name === "publishPlatformOntology" ? "panels.gewu.publishPlatformOntology"
      : name === "publishCurrent" ? "panels.gewu.publishCurrent"
      : name === "startWorkbenchCheck" ? "panels.gewu.checkCurrent" : "panels.gewu.write",
    targetSchema: z.null(),
    inputSchema: name === "uploadSourceFile" ? fileSchema : name === "deleteDatasources" ? datasourceDeleteCall : argsSchema, resultSchema,
    ...(name === "saveDatasource" && { secretFields: saveDatasourceSecretFields }),
    async prepareCall(_host, call, { agentRun }) {
      if (name === "materializeObjectComposition" || name === "createCanvasCompositionDataset") {
        compositionWriteArgs(name, call.input);
        if (name === "materializeObjectComposition" && !agentRun) rejectScope();
        return call;
      }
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
      if (name === "deleteBusinessQuestion") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || typeof args[0] !== "string" || !/^[A-Za-z0-9_-]{1,160}$/.test(args[0].trim())) rejectScope();
        return call;
      }
      if (name === "saveBusinessQuestion" || name === "saveQuestionValidation") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1 || !args[0] || typeof args[0] !== "object" || Array.isArray(args[0])) rejectScope();
        return call;
      }
      if (name === "applyAnalyticsSemantics") {
        const args = argsSchema.parse(call.input).args;
        if (args.length !== 1) rejectScope();
        analyticsSemanticsAction(args[0]);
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
      if (name === "publishPlatformOntology") {
        parsePlatformPublishInvocation(argsSchema.parse(call.input).args);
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
    inspectImpact: !confirmationRequired.has(name) ? undefined : {
      handlerRef: id + ".inspect-impact",
      async inspect(host, calls) {
        if (name === "publishPlatformOntology") {
          if (calls.length !== 1) rejectScope();
          const { ontologyId, options } = parsePlatformPublishInvocation(argsSchema.parse(calls[0]!.input).args);
          const preview = await inspectPlatformOntologyPublish(host, ontologyId, { action: options.action, ...(options.planId ? { planId: options.planId } : {}) });
          if (preview.plan.kind === "blocked" || !preview.basis || preview.blockers.length) throw platformOntologyPublishBlocked(preview);
          assertPlatformPublishConfirmationMatchesBasis(preview.basis, options);
          const plan = preview.publishPlan;
          const warning = options.action !== "stop" && plan.destructive
            ? "确认修改或删除以上正式定义。已生效的变更不能自动撤销。"
            : undefined;
          const additive = options.expectedBasisDigest === preview.basis.basisDigest &&
            (options.action === "start" || (options.action === "resume" && preview.activePublish?.canResume === true &&
              preview.activePublish.status === "failed" && !preview.activePublish.unknownStepIds.length)) &&
            preview.capability.available && preview.platform.complete && !preview.destructive &&
            preview.counts.modified === 0 && preview.counts.removed === 0 &&
            plan.mode === "staged" && !plan.destructive && !plan.destructiveDefinitionKeys.length && !plan.blockers.length &&
            plan.steps.length > 0 && plan.steps.every(step => !step.destructive &&
              ["create_object", "create_attribute", "create_relationship", "append_json_rule"].includes(step.kind));
          const summary = options.action === "stop" ? "停止本次发布，不撤销已生效的定义。"
            : warning ? `将修改或删除 ${plan.destructiveDefinitionKeys.length} 项正式定义：${plan.destructiveDefinitionKeys.slice(0, 8).join("、")}${plan.destructiveDefinitionKeys.length > 8 ? " 等" : ""}。`
            : preview.summary;
          return { summary, total: 0, objects: [], basis: runtimeJsonValueSchema.parse(JSON.parse(JSON.stringify(preview.basis))),
            ...(additive ? { directHumanAction: true as const } : {}),
            ...(warning ? { option: { label: warning, checked: false } } : {}) };
        }
        if (name === "writeOntology") {
          if (calls.length !== 1) rejectScope();
          const args = writeArgs.parse(argsSchema.parse(calls[0]!.input).args);
          if (args[2].action === "apply_operations") return inspectStructure(host, args);
          if (args[2].action === "field_mappings") return inspectMappingWrite(host, args);
          // Ordinary ontology writes are committed as drafts (metadata
          // write_ontology requires no confirmation); only the two guarded
          // structure/mapping actions above need the native impact UI.
          return null;
        }
        if (name === "deleteDatasources") {
          if (calls.length !== 1) rejectScope();
          const [payload] = datasourceDeleteCall.parse(calls[0]!.input).args;
          const { impact, rows, fingerprint } = await datasourceDeletionImpact(
            host, payload.datasource_ids, payload.purge_files,
          );
          if (payload.deletion_fingerprint !== fingerprint) {
            throw new HttpError(409, "数据源删除影响范围已变化，请重新读取后确认；未执行删除",
              "GEWU_DATASOURCE_DELETE_IMPACT_CHANGED");
          }
          const described = datasourceDeletionSummary(payload, impact, rows);
          return { summary: described.summary, total: 1, objects: [] };
        }
        if (name === "materializeObjectComposition") {
          if (calls.length !== 1) rejectScope();
          const [payload] = logicalCompositionWrite.parse(compositionWriteArgs(name, calls[0]!.input));
          const { expected_preview_plan_digest, ...plan } = payload;
          const preview = z.object({ feedback: z.object({ preview_plan_digest: fingerprint,
            source_tables: z.array(z.object({datasource_id: positiveId, table_name: z.string()})).optional(),
            affected_mappings: z.array(z.string()).optional(),
            requires_existing_mapping_replacement: z.boolean().optional(),
            identity_impact: z.object({ decision_code: z.string().nullish() }).nullish(),
          }) }).parse(await invokeGeWu(host, "previewObjectComposition", { args: [plan] }));
          if (preview.feedback.preview_plan_digest !== expected_preview_plan_digest)
            throw new HttpError(409, "合并计划或映射影响已变化，请重新预览；未执行写入", "GEWU_COMPOSITION_PREVIEW_CHANGED");
          const target = payload.composition_target;
          const replacing = payload.replace_existing_mappings === true;
          const tables = preview.feedback.source_tables?.map(row => `${row.datasource_id}::${row.table_name}`).join("、");
          const mappings = preview.feedback.affected_mappings ?? [];
          const identityWarning = preview.feedback.identity_impact?.decision_code === "historical_id_change"
            ? "新身份输入与已发布版本不同；本次只修改工作稿，不迁移历史 ID。" : "";
          if (!replacing && preview.feedback.requires_existing_mapping_replacement)
            throw new HttpError(409, "已有直连映射，当前方案未选择接管；请在预览中核对受影响的映射后再提交", "GEWU_COMPOSITION_REPLACEMENT_REQUIRED");
          return {
            summary: "保存对象「" + target + "」的逻辑合并血缘并生成分支身份与映射；"
              + (tables ? `来源：${tables}。` : "")
              + (replacing ? `将接管并替换 ${mappings.length} 条已有直连映射：${mappings.slice(0, 12).join("、")}。` : "不会替换已有直连映射。")
              + identityWarning
              + "不会创建持久化中间表数据源。",
            total: 1, objects: [],
          };
        }
        if (name === "createCanvasCompositionDataset") {
          if (calls.length !== 1) rejectScope();
          const [values, expected] = argsSchema.parse(calls[0]!.input).args;
          const plan = values as Record<string, unknown>;
          const sources = Array.isArray(plan.sources) ? plan.sources.length : 0;
          return {
            summary: "创建持久化合并快照「" + String(plan.name || "").slice(0, 80) + "」，"
              + String(plan.kind || "") + " 合并 " + sources + " 个来源；确认后的预览结果指纹为 " + String(expected),
            total: 1, objects: [],
          };
        }
        if (name === "applyAnalyticsSemantics") {
          if (calls.length !== 1) rejectScope();
          const args = argsSchema.parse(calls[0]!.input).args;
          if (args.length !== 1) rejectScope();
          const action = analyticsSemanticsAction(args[0]);
          if (action === "upsert_assets") return null;
          const row = args[0] as Record<string, unknown>;
          return { summary: "将删除 " + String((row.asset_ids as unknown[]).length) + " 条问数语义；仅在本人在场确认后执行，不会在确认前产生副作用。",
            total: 1, objects: [] };
        }
        if (name === "publishAnalyticsSemantics") {
          if (calls.length !== 1) rejectScope();
          if (argsSchema.parse(calls[0]!.input).args.length !== 0) rejectScope();
          return { summary: "将已确认的问数术语与规则发布到 OntoPlato 问数知识索引；仅在本人在场确认后执行并核对发布结果。",
            total: 1, objects: [] };
        }
        if (name === "applyApiSourceOnboarding") {
          if (calls.length !== 1) rejectScope();
          const [values] = argsSchema.parse(calls[0]!.input).args;
          if (String((values as Record<string, unknown> | undefined)?.op ?? "") !== "commit") return null;
        }
        if (name === "sourceAction") {
          if (calls.length !== 1) rejectScope();
          const [action] = argsSchema.parse(calls[0]!.input).args;
          if (["configure_source_change_policy", "scan_source_identity"].includes(String(action || ""))) return null;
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
        if (name === "publishPlatformOntology") {
          const { options } = parsePlatformPublishInvocation(argsSchema.parse(input).args);
          const record = basis && typeof basis === "object" && !Array.isArray(basis) ? basis as Record<string, unknown> : null;
          const plan = record?.publishPlan && typeof record.publishPlan === "object" && !Array.isArray(record.publishPlan)
            ? record.publishPlan as Record<string, unknown> : null;
          if (plan?.destructive === true && (options.action ?? "start") !== "stop" && option !== true) {
            throw new HttpError(400,
              "该分步发布计划包含修改或删除步骤，必须单独勾选破坏性变更确认；本次未写入任何内容，不会自动重试。",
              "PLATFORM_ONTOLOGY_DESTRUCTIVE_CONFIRMATION_REQUIRED");
          }
        }
        const result = await invokeGeWu(host, name, input, intentId, basis, option);
        const message = name === "writeOntology"
          ? writeSummary(result)
          : name === "publishPlatformOntology" && result && typeof result === "object" &&
              typeof (result as { message?: unknown }).message === "string"
            ? (result as { message: string }).message
            : undefined;
        return { kind: "success" as const, ...(message && { message }), data: { result: runtimeJsonValueSchema.parse(JSON.parse(JSON.stringify(result))) }, affected: { objects: [], objectTypes: [] } };
      } catch (error) {
        if (name === "publishPlatformOntology" && error instanceof HttpError) {
          if (error.code === PLATFORM_ONTOLOGY_PUBLISH_OUTCOME_UNKNOWN || error.status >= 500) {
            return { kind: "unknown" as const, message: error.message };
          }
          const details = error.details && typeof error.details === "object" && !Array.isArray(error.details)
            ? runtimeJsonObjectSchema.parse(JSON.parse(JSON.stringify(error.details))) : undefined;
          if (error.status >= 400 && error.status < 500) {
            return { kind: "refusal" as const, code: error.code ?? "PLATFORM_ONTOLOGY_PUBLISH_REFUSED", message: error.message,
              ...(details ? { details } : {}) };
          }
          return { kind: "failure" as const, code: error.code ?? "PLATFORM_ONTOLOGY_PUBLISH_FAILED", message: error.message,
            ...(details ? { details } : {}) };
        }
        // A 4xx response from the trusted owner is a definite no-write refusal
        // unless post-write verification failed (that remains an unknown outcome).
        if (name === "writeOntology" && error instanceof HttpError && typeof error.status === "number" &&
            error.status >= 400 && error.status < 500 && error.code !== "GEWU_WRITE_UNVERIFIED")
          return { kind: "refusal" as const, code: error.code ?? "GEWU_WRITE_REFUSED", message: error.message };
        if (name === "writeOntology") {
          logger.warn(
            `gewu write outcome unknown intent=${intentId ?? "-"} ${writeLogFacts(input)} code=${error instanceof HttpError ? error.code ?? "-" : error instanceof Error ? error.name : "unknown"}`
          );
        }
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
