import { createHash } from "node:crypto";
import { knowledgeMediaFormat } from "@ontomato/contracts/episteme";
import { validateKnowledgeMediaFiles } from "./media-models";
import { config } from "../../config/application";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { backendPost, buildBackendHeaders } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { resolveKnowledgeDefinitionScope } from "./definition-scope";
import { epistemeError, versionProcessingError, localizedKnowledgeError } from "./errors";

type Row = Record<string, unknown>;
export interface EpistemeCaller { domainId: string; userId: string; credentials: AssistantCredentials }
const eq = (field: string, value: unknown) => ({ field, operator: "=", value });

/** An upstream refusal carries its code at the top level (Java owner envelope) or under `error`. */
const refusalCode = (payload: any): string | undefined => payload?.error?.code ?? payload?.code;

export function callerHeaders(caller: EpistemeCaller) {
  return buildBackendHeaders(caller.credentials.token, undefined, caller.credentials.locale, caller.credentials.apiKey, caller.credentials.headers);
}
async function readKnowledgeResponse(response: Response, locale?: string): Promise<any> {
  const text = await response.text();
  let result: any;
  try { result = JSON.parse(text); } catch { /* An upstream refusal can have an empty or non-JSON body. */ }
  if (!response.ok) {
    if (response.status === 413) throw epistemeError(413, "KNOWLEDGE_UPLOAD_LIMIT", locale);
    const message = result?.error?.message ?? result?.message ?? result?.error;
    if (typeof message !== "string") throw epistemeError(response.status, "KNOWLEDGE_REQUEST_FAILED", locale);
    throw localizedKnowledgeError(new HttpError(response.status, message, refusalCode(result)), locale);
  }
  if (!result || typeof result !== "object") throw epistemeError(502, "KNOWLEDGE_INVALID_RESPONSE", locale);
  return result;
}
export async function epistemePost(caller: EpistemeCaller, path: string, body: unknown): Promise<any> {
  let result;
  try { result = await backendPost(`episteme-${path}`, config.dataQuery.baseUrl + "/episteme/" + path, body,
    { headers: callerHeaders(caller), retries: 1 }); }
  catch (error) { throw localizedKnowledgeError(error, caller.credentials.locale); }
  const parsed = JSON.parse(result.text);
  if (parsed?.success === false) throw localizedKnowledgeError(new HttpError(422, parsed.message ?? "Knowledge request failed", refusalCode(parsed)), caller.credentials.locale);
  return parsed;
}
export async function configuration(caller: EpistemeCaller): Promise<{ workflowId: string; actions: Record<string, string>; extensionWorkflows?: Record<string, string> }> {
  const response = await fetch(config.dataQuery.baseUrl + "/episteme/configuration", { headers: callerHeaders(caller) });
  const result = await readKnowledgeResponse(response, caller.credentials.locale);
  if (result.success === false || !result.actions) throw new HttpError(422, result.message ?? "Episteme configuration is unavailable", refusalCode(result));
  return result;
}
export async function queryKnowledge(caller: EpistemeCaller, kind: string, condition?: unknown): Promise<Row[]> {
  return epistemePost(caller, "query", { kind, condition, limit: 10000 });
}
export async function knowledgeAction(caller: EpistemeCaller, operation: string, payload: Row, key: string): Promise<any> {
  const locale = caller.credentials.locale;
  if (caller.credentials.executionKind === "preview") throw new HttpError(403, "Preview cannot write knowledge");
  const { actions } = await configuration(caller);
  if (!actions[operation]) throw epistemeError(403, "KNOWLEDGE_ACTION_FORBIDDEN", locale);
  const param = JSON.stringify({ document_id: payload.document_id ?? "", payload: JSON.stringify(payload), idempotency_key: key });
  // Keep the Action parameters as their existing JSON string. Re-serializing this object in Java expands large base64 payloads past Fastjson's capacity.
  const response = await fetch(config.dataQuery.baseUrl + "/action/execute", { method: "POST",
    headers: { ...callerHeaders(caller), "Content-Type": "application/json" }, body: JSON.stringify({ id: actions[operation], param }) });
  const result = await readKnowledgeResponse(response, locale);
  if (result.success === false || result.data?.error)
    throw localizedKnowledgeError(new HttpError(422, result.message ?? result.data?.error ?? "Knowledge Action failed", refusalCode(result)), locale);
  const output = typeof result.data?.result === "string" ? JSON.parse(result.data.result) : result.data?.result;
  return output?.answer ?? output;
}

export async function praxisRequest(caller: EpistemeCaller, path: string, body?: unknown) {
  const response = await fetch((process.env.PRAXIS_UPSTREAM ?? "http://praxis:18600").replace(/\/$/, "") + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { ...callerHeaders(caller), "Content-Type": "application/json", "x-ontomato-domain-id": caller.domainId },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  return readKnowledgeResponse(response, caller.credentials.locale);
}

export async function uploadKnowledge(caller: EpistemeCaller, bytes: Uint8Array, filename: string, metadata: Row, key: string, background = false) {
  const media = knowledgeMediaFormat(filename);
  if (media) await validateKnowledgeMediaFiles([filename], caller.domainId, caller.userId, caller.credentials.locale);
  const registered = await knowledgeAction(caller, "register", { ...metadata, filename, ...(media && { mime: media.mime }), bytes: Buffer.from(bytes).toString("base64") }, key);
  const versions = await queryKnowledge(caller, "version", eq("id", registered.version_id));
  const docs = await queryKnowledge(caller, "document", eq("id", registered.document_id));
  const version = versions[0], document = docs[0];
  if (!version || !document) throw new HttpError(404, "Registered knowledge source is unavailable");
  if (version.processing_state === "indexed") {
    if (version.state === "draft" && metadata.activate !== false)
      await knowledgeAction(caller, "publish", { document_id: registered.document_id, version_id: registered.version_id,
        revision: document.revision }, `${key}:publish:${document.revision}`);
    await assertKnowledgeVersionReady(caller, registered.document_id, registered.version_id, metadata.activate !== false, null);
    return { ...registered, state: "completed" };
  }
  if (metadata.edited_from_version_id && background && version.run_ref) {
    const run = await praxisRequest(caller, `/runs/${encodeURIComponent(String(version.run_ref))}`);
    if (!run.actsOn?.some((target: Row) => target.targetClass === "episteme_document" && target.targetId === registered.document_id))
      throw new HttpError(403, "The ingestion run belongs to another document");
    return { ...registered, runId: run.id, state: run.status };
  }
  const parseRevision = Number(version.parse_revision) || 1;
  const { workflowId } = await configuration(caller);
  const payloads = [
    { document_id: registered.document_id, version_id: registered.version_id, parse_revision: parseRevision, parse_source: true },
    { document_id: registered.document_id, version_id: registered.version_id },
    { document_id: registered.document_id, version_id: registered.version_id, revision: document.revision, activate: metadata.activate !== false },
    { document_id: registered.document_id, version_id: registered.version_id, extract: true, optional_enhancement: true },
  ];
  const inputs = Object.fromEntries(payloads.map((payload, index) => [`s${index + 1}`, {
    document_id: registered.document_id, payload: JSON.stringify(payload), idempotency_key: `${key}:parse${parseRevision}:s${index + 1}`,
  }]));
  const requestId = createHash("sha256").update(`${registered.version_id}\n${key}`).digest("hex");
  const run = await praxisRequest(caller, "/runs", { workflowId, requester: caller.userId, requestId, inputs, auto: true, background,
    goalText: String(metadata.title ?? filename), actsOn: [{ targetClass: "episteme_document", targetId: registered.document_id }] });
  if (background) {
    await knowledgeAction(caller, "submit-parsed", { document_id: registered.document_id, version_id: registered.version_id,
      run_ref: run.id, queue_only: true }, `${key}:track:${run.id}`);
    return { ...registered, runId: run.id, state: run.status };
  }
  if (run.status !== "completed") throw epistemeError(422, "INGESTION_INCOMPLETE", caller.credentials.locale, { runId: run.id, state: run.status, reason: run.error });
  await assertKnowledgeVersionReady(caller, registered.document_id, registered.version_id, metadata.activate !== false, run.id);
  return { ...registered, runId: run.id, state: run.status, passages: run.steps?.[0]?.output?.passages };
}

async function assertKnowledgeVersionReady(caller: EpistemeCaller, documentId: string, versionId: string, activate: boolean, runId: string | null) {
  const [versions, documents] = await Promise.all([
    queryKnowledge(caller, "version", eq("id", versionId)),
    queryKnowledge(caller, "document", eq("id", documentId)),
  ]);
  const version = versions[0], document = documents[0];
  const indexed = version?.processing_state === "indexed";
  const current = !activate || document?.current_version_id === versionId && document.state === "active";
  if (indexed && current) return;
  throw epistemeError(422, "INGESTION_INCOMPLETE", caller.credentials.locale, {
    runId,
    state: "completed",
    versionId,
    processingState: version?.processing_state ?? null,
    documentState: document?.state ?? null,
    currentVersionId: document?.current_version_id ?? null,
  });
}

export async function listIngestions(caller: EpistemeCaller, spaceId: string) {
  const documents = await queryKnowledge(caller, "document", eq("space_id", spaceId));
  const byId = new Map(documents.map(row => [String(row.id), row]));
  const versions = (await queryKnowledge(caller, "version", eq("created_by", caller.userId)))
    .filter(row => byId.has(String(row.document_id)) && row.run_ref)
    .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))).slice(0, 20);
  return Promise.all(versions.map(async version => {
    const run = await praxisRequest(caller, `/runs/${encodeURIComponent(String(version.run_ref))}`);
    if (!run.actsOn?.some((target: Row) => target.targetClass === "episteme_document" && target.targetId === version.document_id))
      throw new HttpError(403, "Ingestion run does not belong to this document");
    // Praxis v2 records execution in nodes; legacy runs retain step records.
    const steps: Row[] = run.nodes?.length ? run.nodes.map((node: Row) => ({ ...node, stepRef: node.nodeId })) : run.steps ?? [];
    const current = steps.find(step => ["running", "routing", "ready", "waiting"].includes(String(step.status)));
    const totalSteps = steps.length || 4;
    const completedSteps = run.status === "completed" ? totalSteps : steps.filter(step =>
      ["done", "completed", "skipped"].includes(String(step.status)) && step.outcome !== "rejected").length;
    return { id: run.id, documentId: version.document_id, versionId: version.id, filename: version.filename,
      title: byId.get(String(version.document_id))?.title, state: run.status, stage: current?.stepRef,
      completedSteps, totalSteps, enhancementState: version.enhancement_state,
      error: versionProcessingError(version, caller.credentials.locale) ?? run.error ?? steps.find(step => step.error)?.error ?? run.workItems?.find((item: Row) => item.error)?.error ?? null,
      createdAt: version.created_at };
  }));
}

export async function searchKnowledgeService(caller: EpistemeCaller, input: Row, signal?: AbortSignal): Promise<Row[]> {
  const normalized = { ...input };
  const capabilities = await epistemePost(caller, "read-capabilities", {});
  const terms = capabilities.term ? await queryKnowledge(caller, "term", eq("space_id", input.space_id)) : [];
  const query = String(input.query).trim().toLocaleLowerCase();
  const matched = terms.filter(term => {
    const alias = String(term.text).trim().toLocaleLowerCase();
    return alias.length > 0 && query.includes(alias);
  });
  const aliases = terms.filter(term => matched.some(match => match.target_kind === term.target_kind && match.target_class === term.target_class && match.target_id === term.target_id))
    .map(term => String(term.text));
  for (const term of matched) if (term.target_kind === "property" && term.target_id) aliases.push(String(term.target_id));
  if (aliases.length) normalized.query = [...new Set([String(input.query), ...aliases])].join(" ");
  async function applyDefinitionScope() {
    if (!input.definitionId) return true;
    const scope = await resolveKnowledgeDefinitionScope({ domainId: caller.domainId, userId: caller.userId }, caller.credentials,
      String(input.definitionId), (input.parameters ?? {}) as Row);
    const type = scope.objects[0]?.className;
    if (!type || (input.object_type !== undefined && input.object_type !== type)) return false;
    const requested = Array.isArray(input.object_ids) ? new Set(input.object_ids) : undefined;
    const ids = scope.objects.map(object => object.objectId).filter(id => !requested || requested.has(id));
    normalized.object_ids = ids;
    normalized.object_type = type;
    return ids.length > 0;
  }
  if (!await applyDefinitionScope()) return [];
  const { rerank, min_relevance, candidate_limit, ...scope } = normalized;
  const limit = Number(input.limit ?? 10);
  const hits: Row[] = await epistemePost(caller, "search", { ...scope, ...(candidate_limit ? { limit: Math.max(limit, Number(candidate_limit)) } : {}) });
  const relevanceThreshold = typeof min_relevance === "number" ? min_relevance : 0;
  if (rerank !== false && (input.mode === undefined || input.mode === "hybrid" || input.mode === "vector" && rerank === true) && hits.length && (hits.length > 1 || relevanceThreshold > 0)) {
    try {
      for (const document of new Set(hits.map(hit => String(hit.document_id))))
        await epistemePost(caller, "egress", { document_id: document, destination: "model" });
    } catch (reason) {
      if (!(reason instanceof HttpError) || ![403, 404].includes(reason.status)) throw reason;
      // Keep authorized fused results available when evidence is not eligible for model reranking.
      if (!await applyDefinitionScope()) return [];
      const current: Row[] = await epistemePost(caller, "revalidate", { ...normalized, passage_ids: hits.map(hit => hit.id) });
      const scores = new Map(hits.map(hit => [hit.id, hit.score]));
      return current.map(hit => ({ ...hit, score: scores.get(hit.id) })).slice(0, limit);
    }
    let response: { order: unknown; relevance?: Record<string, number> };
    try {
      response = await new RuntimeClient(caller.domainId, undefined, caller.userId).request("/v1/models/rerank", "POST", {
        query: String(input.query).slice(0, 4000),
        documents: hits.map(hit => String(hit.retrieval_text || hit.text).slice(0, 1200)),
      }, undefined, signal) as typeof response;
    } catch (error) {
      if (!(error instanceof HttpError) || error.code !== "MODEL_NOT_CONFIGURED") throw localizedKnowledgeError(error, caller.credentials.locale);
      if (!await applyDefinitionScope()) return [];
      const current: Row[] = await epistemePost(caller, "revalidate", { ...normalized, passage_ids: hits.map(hit => hit.id) });
      const scores = new Map(hits.map(hit => [hit.id, hit.score]));
      return current.map(hit => ({ ...hit, score: scores.get(hit.id) })).slice(0, limit);
    }
    const order = response.order;
    if (!Array.isArray(order) || order.some(index => !Number.isInteger(index) || index < 0 || index >= hits.length))
      throw epistemeError(422, "RERANK_INVALID", caller.credentials.locale);
    const indexed = new Map(hits.map(hit => [String(hit.id), hit]));
    const ordered: Row[] = [...new Set<number>(order)].map(index => hits[index]);
    for (const hit of hits) if (!ordered.includes(hit)) ordered.push(hit);
    const qualified = relevanceThreshold > 0
      ? ordered.filter(hit => (response.relevance?.[String(hits.indexOf(hit))] ?? 0) >= relevanceThreshold)
      : ordered;
    if (!qualified.length || !await applyDefinitionScope()) return [];
    const current: Row[] = await epistemePost(caller, "revalidate", { ...normalized, passage_ids: qualified.map(hit => hit.id) });
    for (const hit of current) hit.score = indexed.get(String(hit.id))?.score;
    return current.slice(0, limit);
  }
  return hits.slice(0, limit);
}
