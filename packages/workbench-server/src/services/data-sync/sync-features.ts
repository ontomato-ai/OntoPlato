import { z } from "zod";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import {
  syncActions, syncFeatures, syncOperationId, syncReads, type SyncEndpoint,
} from "@ontomato/contracts/sync-features";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import type { RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import type { PanelRecordTarget, PanelWriteServerOperation } from "../product-panels/server-operations";
import { governanceApi, governanceSession } from "./governance-session";

const record = z.record(z.string(), z.unknown());
const request = z.object({
  id: z.string().max(80).optional(),
  query: record.optional(),
  body: record.optional(),
}).strict();
const input = z.object({ request }).strict();
const positive = /^[1-9]\d{0,15}$/;
const asset = /^[a-zA-Z0-9_-]{1,80}$/;
function invalid(): never {
  throw new HttpError(400, "请核对同步操作对象与参数", "SYNC_SCOPE_INVALID");
}

// The platform persists prepared intents. Also coalesce simultaneous retries
// of one confirmed intent in this worker; unrelated clicks are distinct intents.
const pending = new Map<string, Promise<unknown>>();
export async function oncePerIntent(owner: ProductOwner, action: string, id: string, intent: string, run: () => Promise<unknown>) {
  if (!intent) invalid();
  const key = JSON.stringify([owner.domainId, owner.userId, action, id, intent]);
  const existing = pending.get(key);
  if (existing) return existing;
  const task = run();
  pending.set(key, task);
  try { return await task; }
  finally { pending.delete(key); }
}

async function permissions(owner: ProductOwner) {
  const snapshot = await governanceApi(owner, "GET", "/auth/permission-snapshot") as
    { current_user?: { is_superuser?: boolean } } | null;
  return { current_user: { is_superuser: snapshot?.current_user?.is_superuser === true } };
}

const candidateKey = z.string().regex(/^[0-9a-f]{64}$/);
const platformChoice = z.object({ request: z.object({
  query: z.object({ candidate_key: candidateKey }).strict(),
}).strict() }).strict();
const candidates = z.object({ protected_count: z.number().int().nonnegative().default(0), items: z.array(z.object({
  candidate_key: candidateKey, target_type: z.enum(["mysql", "postgresql"]),
  label: z.string().min(1), database: z.string().min(1), schema: z.string(),
})) });
const bindingResult = z.object({
  id: z.number().int().positive(), candidate_key: candidateKey,
  auto_created: z.boolean(), last_test_status: z.literal("success"),
});

async function platformTargets(owner: ProductOwner, projectId: number) {
  const access = z.object({
    current_user: z.object({ is_superuser: z.boolean().optional() }).optional(),
    system_permissions: z.array(z.string()).optional(),
    project_permissions: z.record(z.string(), z.array(z.string())).optional(),
  }).parse(await governanceApi(owner, "GET", "/auth/permission-snapshot"));
  const canManage = !!(access.current_user?.is_superuser || access.system_permissions?.includes("data_sync.manage")
    || access.project_permissions?.[String(projectId)]?.includes("data_sync.manage"));
  const endpoint = syncReads.find(read => read.name === "platformTargets")!;
  // Strip all connection parameters, account identifiers and service-only fields at the projection boundary.
  const parsed = candidates.safeParse(await governanceApi(owner, "GET", endpoint.path));
  if (!parsed.success) throw new HttpError(502, "平台目标读取失败，请核对同步服务版本", "SYNC_TARGET_RESULT_INVALID");
  return { canManage, items: parsed.data.items, protectedCount: parsed.data.protected_count };
}

async function platformScope(owner: ProductOwner, primaryKey: string, value: unknown) {
  if (platformChoice.parse(value).request.query.candidate_key !== primaryKey) invalid();
  const { projectId } = await governanceSession(owner);
  const { items, canManage } = await platformTargets(owner, projectId);
  if (!canManage) throw new HttpError(403, "没有管理同步目标的权限", "SYNC_TARGET_FORBIDDEN");
  const item = items.find(row => row.candidate_key === primaryKey);
  if (!item) throw new HttpError(409, "平台目标已变化，请刷新后重新选择", "SYNC_TARGET_STALE");
  return { basis: JSON.stringify([owner.domainId, projectId, item]),
    label: item.label + " · " + item.target_type + " / " + item.database + (item.schema ? "." + item.schema : "") };
}

async function bindPlatformTarget(owner: ProductOwner, path: string, primaryKey: string,
  value: unknown, basis: RuntimeJsonValue | undefined) {
  const scope = await platformScope(owner, primaryKey, value);
  if (basis !== scope.basis) throw new HttpError(409, "请重新确认平台目标", "SYNC_TARGET_STALE");
  const result = bindingResult.safeParse(await governanceApi(owner, "POST", path, { query: { candidate_key: primaryKey } }));
  if (!result.success || result.data.candidate_key !== primaryKey)
    throw new HttpError(502, "未确认目标连接成功，请刷新核对", "SYNC_TARGET_RESULT_INVALID");
  return result.data;
}

async function call(owner: ProductOwner, spec: SyncEndpoint & { name: string }, raw: unknown, selected?: string) {
  const args = request.parse(raw ?? {});
  const { projectId } = await governanceSession(owner);
  const project = String(projectId);
  const key = args.id;
  if (spec.path.includes(":id")) {
    if (!key || !(spec.feature === "flows" ? asset : positive).test(key)) invalid();
  } else if (key) invalid();
  if (selected !== undefined && selected !== (key || project)) invalid();
  const path = spec.path.replace(":project", project).replace(":id", key ?? "");
  const query: Record<string, string> = {};
  for (const [name, value] of Object.entries(args.query ?? {})) {
    if (!spec.query?.includes(name) || !["number", "boolean", "string"].includes(typeof value)) invalid();
    const text = String(value);
    if (!asset.test(text) || (name === "namespace_id" && !positive.test(text))
      || (name === "force" && text !== "true") || (name === "limit" && (!positive.test(text) || Number(value) > 100))) invalid();
    query[name] = text;
  }
  if (spec.name === "platformTargets") {
    if (Object.keys(args).length) invalid();
    return platformTargets(owner, projectId);
  }
  if (spec.name === "syncTargets") {
    // Native fused sync is read-first. Provision the platform-configured
    // internal Q&A target once, server-side, so opening the page never asks
    // the project user to enter a destination or confirm a target again.
    // The governance endpoint is idempotent; absent system defaults are not
    // an error for ordinary saved targets.
    try {
      await governanceApi(owner, "POST", "/integrations/smartqa/targets/ensure", {
        query: { project_id: projectId },
      });
    } catch {
      // Keep the existing target listing available when no platform default
      // is configured or the project only has manually saved targets.
    }
  }
  if (spec.name === "syncContext") return { projectId };
  if (spec.admin && !(await permissions(owner)).current_user.is_superuser)
    throw new HttpError(403, "同步编排需要项目管理员权限", "SYNC_ADMIN_REQUIRED");

  const body = { ...args.body };
  if ("project_id" in body || "projectId" in body || "domainId" in body || "domain_id" in body) invalid();
  if (spec.projectBody) body.project_id = projectId;
  if (spec.name === "publishStructure") {
    if (!positive.test(String(body.namespace_id)) || body.run_mode !== "single_step" ||
        JSON.stringify(body.steps) !== '["ontology"]' || Object.keys(body).length !== 3) invalid();
  }
  if (spec.name === "retryFlow" && body.acknowledge_side_effects !== true) invalid();
  if (spec.name === "runFlow" && typeof body.dry_run !== "boolean") invalid();
  if (spec.name === "cancelBatch" || spec.name === "resumeBatch") {
    const batch = await governanceApi(owner, "GET", "/application/releases/" + key) as {
      status: string; source_type: string; scope_config?: { checkpoint_expired?: boolean }; needs_new_source_plan?: boolean;
    };
    const ok = spec.name === "cancelBatch"
      ? ["draft", "pending", "queued", "running", "paused"].includes(batch.status)
      : ["cancelled", "failed", "paused"].includes(batch.status) && batch.source_type === "data_sync"
        && !batch.scope_config?.checkpoint_expired && !batch.needs_new_source_plan;
    if (!ok) throw new HttpError(409, "批次状态已变化，请刷新后重试", "SYNC_BATCH_STALE");
  }
  const send = spec.method === "POST" || spec.method === "PATCH";
  if (!send && args.body) invalid();
  return governanceApi(owner, spec.method, path, { query, ...(send && (args.body || spec.projectBody) && { body }) });
}

export const featureReads: readonly RegisteredDataReadRegistration[] = syncReads.map(spec => ({
  typeId: syncFeatures[spec.feature].type,
  method: spec.name,
  plan: ctx => ({
    reads: [],
    present: async () => spec.name === "flowPermission" ? permissions(ctx.owner) : call(ctx.owner, spec, ctx.params.request),
  }),
}));

// A member invocation has one target. For the wizard's selection, bind the
// entire ordered set to that target and to the platform's confirmed intent.
// binding_ids is local to this operation, never a DataGov request parameter.
const certificationInput = z.object({
  request: z.object({
    id: z.string().regex(positive),
    body: z.object({ binding_ids: z.array(z.number().int().safe().positive()).min(1).max(100).optional() }).strict().optional(),
  }).strict(),
}).strict();
const bindingList = z.object({ items: z.array(z.object({
  id: z.number().int(), project_id: z.number().int(), datasource_id: z.number().int(),
  remote_resource_id: z.string(), schema_fingerprint: z.string().nullish(),
  datasource_name: z.string().nullish(), table_label: z.string().nullish(), resource_name: z.string().nullish(),
})) });

async function certificationScope(owner: ProductOwner, primaryKey: string, value: unknown) {
  const { request: req } = certificationInput.parse(value);
  const selection = req.body?.binding_ids;
  const ids = selection?.map(String) ?? [req.id];
  if (req.id !== primaryKey || ids[0] !== primaryKey || new Set(ids).size !== ids.length) invalid();
  const { projectId } = await governanceSession(owner);
  const list = bindingList.parse(await governanceApi(owner, "GET", "/data-access/api-sources/bindings"));
  const byId = new Map(list.items.map(row => [String(row.id), row]));
  const rows = ids.map(id => {
    const row = byId.get(id);
    if (!row || row.project_id !== projectId)
      throw new HttpError(409, "所选 API 表已变化，请刷新后重新选择", "SYNC_BINDING_STALE");
    const source = row.datasource_name?.trim() || "数据源 #" + row.datasource_id;
    const table = row.table_label?.trim() || row.resource_name?.trim() || row.remote_resource_id;
    return { id, label: source + " · " + table, sourceId: row.datasource_id,
      resource: row.remote_resource_id, schema: row.schema_fingerprint };
  });
  return { rows, multiple: !!selection, basis: JSON.stringify([projectId, rows]) };
}

async function certify(owner: ProductOwner, spec: typeof syncActions[number], primaryKey: string,
  value: unknown, basis: RuntimeJsonValue | undefined) {
  const scope = await certificationScope(owner, primaryKey, value);
  if (scope.basis !== basis)
    throw new HttpError(409, "确认后 API 表已变化，请刷新后重新认证", "SYNC_BINDING_STALE");
  if (!scope.multiple) return call(owner, spec, { id: primaryKey }, primaryKey);
  const results: { id: number; certified?: boolean; error?: string }[] = [];
  for (const { id } of scope.rows) {
    try {
      const result = z.object({ id: z.number(), capability_report: z.object({ incremental_certified: z.boolean() }) })
        .safeParse(await call(owner, spec, { id }, id));
      if (!result.success || String(result.data.id) !== id)
        throw new HttpError(502, "未返回可核验的认证结果，请刷新核对", "SYNC_RESULT_INVALID");
      results.push({ id: result.data.id, certified: result.data.capability_report.incremental_certified });
    } catch (error) {
      results.push({ id: Number(id), error: error instanceof HttpError ? error.message : "认证请求失败" });
    }
  }
  return { results };
}

export const featureActions = syncActions.map((spec): PanelWriteServerOperation => {
  const id = syncOperationId(spec);
  const platform = spec.name === "usePlatformTarget";
  const certification = spec.name === "certifyBinding";
  const { type, input: targetInput } = syncFeatures[spec.feature];
  const label = (locale?: string) => locale?.startsWith("zh") ? spec.label : spec.english;
  return {
    handlerRef: id, binding: { kind: "PlatformOperation", id },
    kind: "action", effect: "write", batch: false,
    labelKey: "panels.dataSync." + spec.name,
    targetType: type, targetInput,
    targetSchema: z.object({ kind: z.literal("object"), objectType: z.literal(type), primaryKey: z.string().regex(asset) }).strict(),
    targetLabel: async (host, target) => platform ? label(host.locale) : label(host.locale) + " #" + (target as PanelRecordTarget).primaryKey,
    inspectImpact: {
      handlerRef: id + ".inspect-impact",
      inspect: async (host, [invocation]) => {
        const { primaryKey } = invocation!.target as PanelRecordTarget;
        const locale = host.locale ?? host.initiator.credentials.locale;
        if (platform) {
          const scope = await platformScope(host.executor.owner, primaryKey, invocation!.input);
          return {
            summary: locale?.startsWith("zh")
              ? "使用当前域的平台配置创建或更新同步目标并测试连接。不会发布数据。"
              : "Create or refresh the sync target and test its connection. No data will be published.",
            total: 1, objects: [{ target: { objectType: type, primaryKey }, label: scope.label }], basis: scope.basis,
          };
        }
        if (certification) {
          const { rows, basis } = await certificationScope(host.executor.owner, primaryKey, invocation!.input);
          return {
            summary: locale?.startsWith("zh")
              ? "将检查以下表能否增量读取并更新认证结果。通过后，因未认证而暂停的定时策略可能恢复。"
              : "Check incremental reads and update certification results. Passing may resume schedules blocked by missing certification.",
            objects: rows.map(row => ({ target: { objectType: type, primaryKey: row.id }, label: row.label })),
            total: rows.length, basis,
          };
        }
        const operation = label(locale);
        const name = operation + " · " + (spec.path.includes(":id") ? "#" : "项目 #") + primaryKey;
        return { summary: name, total: 1, objects: [{ target: { objectType: type, primaryKey }, label: name }] };
      },
    },
    inputSchema: platform ? platformChoice : certification ? certificationInput : input,
    resultSchema: record,
    async execute({ executor, locale }, target, value, intentId, basis) {
      const { primaryKey } = target as PanelRecordTarget;
      const data = await oncePerIntent(executor.owner, id, primaryKey, intentId, () => {
        if (platform) return bindPlatformTarget(executor.owner, spec.path, primaryKey, value, basis);
        if (certification) return certify(executor.owner, spec, primaryKey, value, basis);
        return call(executor.owner, spec, input.parse(value).request, primaryKey);
      });
      if (data === null || typeof data !== "object" || Array.isArray(data))
        throw new HttpError(502, "同步服务未返回可核验的操作结果，请刷新核对", "SYNC_RESULT_INVALID");
      const selection = certification ? certificationInput.parse(value).request.body?.binding_ids : undefined;
      const keys = platform ? [String(bindingResult.parse(data).id)] : selection?.map(String) ?? [primaryKey];
      return {
        kind: "success", message: label(locale), data: data as Record<string, RuntimeJsonValue>,
        affected: { objects: keys.map(key => ({ objectType: type, primaryKey: key })), objectTypes: [type] },
      };
    },
  };
});
