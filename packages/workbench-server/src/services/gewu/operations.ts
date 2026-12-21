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
const sessionDraft = z.object({
  project_id: z.number().int().positive(), ontology_id: z.number().int().positive(),
  draft_key: z.string().regex(/^gewu-session-[a-zA-Z0-9_-]{1,128}$/),
  merge: z.literal(true), replace: z.literal(false), title: z.string(),
  expected_revision: z.number().int().nonnegative(),
  payload: z.object({
    objects: z.array(z.object({ class_name: z.string().min(1), attributes: z.array(z.record(z.unknown())).min(1) }).passthrough()).min(1),
    domains: z.array(z.record(z.unknown())).optional(), scope_hash: z.string().optional(), include_relationships: z.boolean().optional(),
  }).strict(),
}).strict();

function rejectScope(): never {
  throw new HttpError(400, "无法核对格物项目或请求目标", "GEWU_SCOPE_INVALID");
}

// The operation, not its caller, builds the API path. Rebind both query and body
// to the executor's domain project. Never pass browser headers or follow redirects.
export async function invokeGeWu(host: PanelOperationHost, name: string, input: Record<string, unknown>) {
  const { executor } = host;
  if (!reads.includes(name) && !writes.includes(name)) rejectScope();
  if (writes.includes(name) && executor.credentials.executionKind === "preview") {
    throw new HttpError(403, "预览模式不能写入格物", "GEWU_PREVIEW_READ_ONLY");
  }
  const session = name === "composerOptions" || name === "conversationAgentId"
    ? null : await governanceSession(executor.owner);
  const methods = modelingMethods({ projectId: session?.projectId ?? 0 }, async (path, options = {}) => {
    if (!session || !/^\/v1\/(?:auth|projects|ontology|data-access|quality)\//.test(path)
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
    if (name === "saveModelingDraft" && String((args[1] as { draft_key?: unknown })?.draft_key).startsWith("gewu-session-")) {
      const draft = sessionDraft.parse(args[1]);
      if (draft.project_id !== session?.projectId || draft.ontology_id !== args[0]) rejectScope();
      const permission = await methods.readPermissionSnapshot!() as {
        current_user?: { is_superuser?: boolean };
        project_permissions?: Record<string, string[] | { permissions?: string[] }>;
      };
      const entry = permission.project_permissions?.[draft.project_id];
      const codes = Array.isArray(entry) ? entry : entry?.permissions;
      if (permission.current_user?.is_superuser !== true && !codes?.includes("ontology.model.edit"))
        throw new HttpError(403, "没有工作稿编辑权限", "GEWU_DRAFT_FORBIDDEN");
      const latest = await methods.readModelingDraft!(args[0], { draft_key: draft.draft_key }) as {
        success: boolean; draft_exists: boolean; draft: { project_id: number; ontology_id: number; draft_key: string; revision: number };
      };
      if (!latest.success || latest.draft?.project_id !== draft.project_id || latest.draft.ontology_id !== args[0]
          || latest.draft.draft_key !== draft.draft_key || typeof latest.draft_exists !== "boolean") rejectScope();
      if ((latest.draft_exists ? latest.draft.revision : 0) !== draft.expected_revision)
        throw new HttpError(409, "会话草稿已有更新，请重新读取后合并", "GEWU_DRAFT_CHANGED");
    }
    result = await method(...args);
  }
  return runtimeJsonValueSchema.parse(result ?? null);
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
    ...common, effect: "write", labelKey: "panels.gewu.write", targetSchema: z.null(),
    inputSchema: name === "uploadSourceFile" ? fileSchema : argsSchema, resultSchema,
    async prepareCall(_host, call, { agentRun }) {
      if (!agentRun) return call;
      if (name !== "saveModelingDraft") rejectScope();
      const { args } = argsSchema.parse(call.input);
      const draft = sessionDraft.parse(args[1]);
      if (args.length !== 2 || args[0] !== draft.ontology_id || draft.draft_key !== "gewu-session-" + agentRun.sessionId)
        rejectScope();
      return call;
    },
    describeConfirmation: name === "saveModelingDraft" ? async () => ({
      summary: "保存格物建模草稿，不应用到本体，不发布版本。",
    }) : undefined,
    uploads: name === "uploadSourceFile" ? [{ input: "/file", accept: "any", maxBytes: 52428800 }] : undefined,
    inspectImpact: withoutImpact.has(name) ? undefined : {
      handlerRef: id + ".inspect-impact",
      async inspect() {
        return { summary: "确认执行格物变更：" + name + "？", total: 1, objects: [] };
      },
    },
    async execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      const result = await invokeGeWu(host, name, input);
      return { kind: "success" as const, data: { result }, affected: { objects: [], objectTypes: [] } };
    },
  };
}

export const gewuOperations = [
  ...reads.map(name => operation(name, false)),
  ...writes.map(name => operation(name, true)),
];
