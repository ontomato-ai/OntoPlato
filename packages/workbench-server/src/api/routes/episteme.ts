import { knowledgeEditBaseSchema } from "@ontomato/contracts/episteme-document-editor";
import { knowledgeEditorBinding, openKnowledgeEditor, saveKnowledgeEdit } from "../../services/episteme/document-editor";
import { assistantStore } from "../../services/assistant/store";
import { allowedAgents } from "../../services/assistant/authorization";
import { listAgentDefinitions, saveAgentDefinitionSnapshot } from "../../services/assistant/definitions";
import { listKnowledgeNotifications } from "../../services/episteme/subscriptions";
import { connectorOptions, syncConnector } from "../../services/episteme/connectors";
import { KNOWLEDGE_FILE_MAX_BYTES, KNOWLEDGE_UPLOAD_MAX_BYTES, knowledgeAnswerRequestSchema, knowledgeChunkingSchema, knowledgeRetrievalSchema, knowledgeMediaFormat } from "@ontomato/contracts/episteme";
import { answerKnowledge, readKnowledgeDataset } from "../../services/episteme/answer";
import { exportCapabilityProposal, generateKnowledgeProposals } from "../../services/episteme/proposals";
import { editKnowledgeArticle, evaluateKnowledge, generateKnowledgeArticle } from "../../services/episteme/derived";
import { knowledgeCapabilities } from "../../services/episteme/capabilities";
import { Router, type Request, type Response } from "express";
import multer from "multer";
import { z } from "zod";
import { context, wrap } from "../utils/agent-host";
import { HttpError } from "../../utils/errors";
import { configuration, callerHeaders, praxisRequest, listIngestions, epistemePost, knowledgeAction, queryKnowledge, searchKnowledgeService, uploadKnowledge, type EpistemeCaller } from "../../services/episteme/service";
import { epistemeError, versionProcessingError } from "../../services/episteme/errors";
import { knowledgeMediaSupport, validateKnowledgeMediaFiles } from "../../services/episteme/media-models";
import { epistemeSearchSchema, epistemeMetadataSchema } from "../../services/episteme/schemas";
import { config } from "../../config/application";
import { parseEvidence } from "../../services/episteme/parse-evidence";
import { knowledgeHash } from "../../services/episteme/passages";
import { randomUUID } from "node:crypto";
import { previewKnowledgePage } from "../../services/episteme/document-parser";
import { compareKnowledgeVersions, type DiffPassage } from "../../services/episteme/version-diff";
import {
  appendAttributeDocument,
  appendAttributeDocumentSchema,
  linkAttributeDocument,
  linkAttributeDocumentSchema,
} from "../../services/episteme/attribute-documents";

import { readKnowledgeHealth, sourcePassageIds } from "../../services/episteme/governance";
import { listPublishedDefinitions } from "../../services/business-definitions/definitions";

export const epistemeRouter = Router();
const uploadFiles = multer({ storage: multer.memoryStorage(), limits: { fileSize: KNOWLEDGE_FILE_MAX_BYTES, files: 10 } }).array("files", 10);
/** Reads the multipart body inside the route so upload refusals answer the same `{ error: { code, message } }` envelope. */
const readUploadFiles = (req: Request, res: Response, locale?: string) => new Promise<void>((resolve, reject) => uploadFiles(req, res, error => {
  if (!error) resolve();
  else reject(error instanceof multer.MulterError
    ? error.code === "LIMIT_FILE_SIZE" ? epistemeError(413, "KNOWLEDGE_UPLOAD_LIMIT", locale) : epistemeError(400, "KNOWLEDGE_UPLOAD_INVALID", locale)
    : error);
}));
const caller = (req: Parameters<typeof context>[0]): EpistemeCaller => {
  const current = context(req);
  return { ...current.owner, credentials: current.credentials };
};
const eq = (field: string, value: unknown) => ({ field, operator: "=", value });
const object = z.record(z.unknown());

/** Multipart filename headers may expose UTF-8 bytes decoded as Latin-1 by Busboy. */
function readableFilename(value: string): string {
  if ([...value].some(character => character.codePointAt(0)! > 255)) return value;
  const decoded = Buffer.from(value, "latin1").toString("utf8");
  return decoded.includes("\uFFFD") ? value : decoded;
}

epistemeRouter.get("/access", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "access", {})); }));
epistemeRouter.get("/media-support", wrap(async (req, res) => {
  const current = caller(req);
  res.set("Cache-Control", "private, no-store").json(await knowledgeMediaSupport(current.domainId, current.userId));
}));
epistemeRouter.post("/refresh-model", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "refresh-model", {})); }));
epistemeRouter.post("/install", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "install", {})); }));
epistemeRouter.post("/spaces/personal", wrap(async (req, res) => {
  const current = caller(req);
  res.json(await knowledgeAction(current, "save-space", { title: "我的知识空间", scope_type: "personal", ensure_personal: true, labels: [] }, `personal:${current.userId}`));
}));
epistemeRouter.get("/scope-documents", wrap(async (req, res) => {
  res.json((await queryKnowledge(caller(req), "document")).map(row => ({ id: row.id, title: row.title, space_id: row.space_id })));
}));
epistemeRouter.get("/agent-options", wrap(async (req, res) => {
  const current = caller(req);
  const listing = await listAgentDefinitions(current, current.credentials, { limit: 100 });
  const byId = await assistantStore.findAgentsByIds(current.domainId, listing.agents.map(agent => agent.id));
  const editable = await allowedAgents([...byId.values()], "EDIT", current.credentials);
  res.json(editable.map(agent => ({ id: agent.id, name: listing.agents.find(item => item.id === agent.id)?.name ?? agent.name, spaceIds: agent.knowledge_space_ids ?? [] })));
}));
epistemeRouter.post("/agent-scope", wrap(async (req, res) => {
  const input = z.object({ id: z.string().uuid(), spaceIds: z.array(z.string().min(1)).max(50) }).strict().parse(req.body);
  const current = caller(req);
  const saved = await saveAgentDefinitionSnapshot(input.id, { values: { knowledgeSpaceIds: input.spaceIds }, submittedFields: ["/knowledgeSpaceIds"] }, current, current.credentials);
  res.json({ id: saved.definition.id, spaceIds: saved.definition.knowledgeSpaceIds });
}));
epistemeRouter.get("/document-editor", wrap(async (req, res) => {
  res.set("Cache-Control", "private, no-store").json({ available: !!knowledgeEditorBinding(caller(req).domainId, caller(req).credentials.locale) });
}));
epistemeRouter.get("/documents/:id/editor", wrap(async (req, res) => {
  res.set("Cache-Control", "private, no-store").json(await openKnowledgeEditor(caller(req), String(req.params.id), z.string().min(1).parse(req.query.version_id)));
}));
const editedFile = multer({ storage: multer.memoryStorage(), limits: { fileSize: 10 * 1024 * 1024, files: 1 } }).single("file");
epistemeRouter.post("/documents/:id/edited", wrap(async (req, res) => {
  const current = caller(req);
  await new Promise<void>((resolve, reject) => editedFile(req, res, error => error ? reject(epistemeError(400, "KNOWLEDGE_UPLOAD_INVALID", current.credentials.locale)) : resolve()));
  let input: unknown;
  try { input = JSON.parse(req.body.base); } catch { throw epistemeError(400, "KNOWLEDGE_UPLOAD_INVALID", current.credentials.locale); }
  const base = knowledgeEditBaseSchema.parse(input);
  if (!req.file) throw epistemeError(400, "KNOWLEDGE_UPLOAD_INVALID", current.credentials.locale);
  const result = await saveKnowledgeEdit(current, String(req.params.id), base, {
    filename: readableFilename(req.file.originalname), bytes: req.file.buffer,
  }, z.string().min(1).max(200).parse(req.header("Idempotency-Key")));
  res.status(202).json({ results: [result] });
}));

epistemeRouter.get("/spaces", wrap(async (req, res) => { res.json(await queryKnowledge(caller(req), "space")); }));
epistemeRouter.get("/ingestions", wrap(async (req, res) => {
  const tasks = await listIngestions(caller(req), z.string().min(1).parse(req.query.space_id));
  res.json(tasks.map(task => ({ ...task, title: readableFilename(String(task.title)), filename: readableFilename(String(task.filename)) })));
}));
epistemeRouter.get("/documents", wrap(async (req, res) => {
  const space = z.string().min(1).parse(req.query.space_id);
  const current = caller(req);
  const documents = (await queryKnowledge(current, "document", eq("space_id", space)))
    .sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)));
  const now = Date.now();
  res.json(documents.map(document => {
    const overdue = document.state === "active" && [document.review_at, document.effective_to]
      .some(value => typeof value === "string" && value.length > 0 && Date.parse(value) <= now);
    return { ...document, title: readableFilename(String(document.title)), review_due: overdue, review_assigned_to_me: overdue && document.owner_id === current.userId };
  }));
}));
epistemeRouter.get("/recycle-bin", wrap(async (req, res) => {
  res.json(await epistemePost(caller(req), "recycle-bin", { space_id: z.string().min(1).parse(req.query.space_id) }));
}));
epistemeRouter.get("/documents/:id/deletion-preview", wrap(async (req, res) => {
  res.json(await epistemePost(caller(req), "document-deletion-preview", { document_id: z.string().min(1).parse(req.params.id) }));
}));
epistemeRouter.get("/documents/:id", wrap(async (req, res) => {
  const c = caller(req), id = String(req.params.id);
  const documents = await queryKnowledge(c, "document", eq("id", id));
  if (documents.length !== 1) throw epistemeError(404, "KNOWLEDGE_DOCUMENT_UNAVAILABLE", caller(req).credentials.locale);
  const [versions, passages, mentions, assertions] = await Promise.all([
    queryKnowledge(c, "version", eq("document_id", id)), queryKnowledge(c, "passage", eq("document_id", id)),
    queryKnowledge(c, "mention", eq("document_id", id)), queryKnowledge(c, "assertion", eq("document_id", id)),
  ]);
  res.json({ document: { ...documents[0], title: readableFilename(String(documents[0].title)) },
    versions: versions.map(version => ({
      ...version,
      filename: readableFilename(String(version.filename)),
      processing_error: versionProcessingError(version, c.credentials.locale),
    })), passages, mentions, assertions });
}));
epistemeRouter.get("/versions/:id/source", wrap(async (req, res) => {
  const c = caller(req), id = String(req.params.id);
  const versions = await queryKnowledge(c, "version", eq("id", id));
  if (versions.length !== 1) throw new HttpError(404, "Source unavailable");
  const fileUrl = `${config.dataQuery.baseUrl}/episteme/files/${encodeURIComponent(id)}`;
  const headers = callerHeaders(c);
  res.setHeader("Cache-Control", "private, no-store");
  if (req.query.page !== undefined) {
    const page = z.coerce.number().int().min(1).max(1000).parse(req.query.page);
    // Cached derivatives never authorize a read: check the full source on every request.
    const authorization = await fetch(fileUrl, { method: "HEAD", headers });
    if (!authorization.ok) throw new HttpError(authorization.status, "Source unavailable");
    const preview = await previewKnowledgePage(async () => {
      const response = await fetch(fileUrl, { headers });
      if (!response.ok) throw new HttpError(response.status, "Source unavailable");
      return new Uint8Array(await response.arrayBuffer());
    }, String(versions[0].filename), page, { domainId: c.domainId, versionId: id, fileHash: String(versions[0].file_hash) });
    res.type(preview.mime).send(Buffer.from(preview.bytes));
  } else {
    const response = await fetch(fileUrl, { headers });
    if (!response.ok) throw new HttpError(response.status, "Source unavailable");
    const filename = readableFilename(String(versions[0].filename));
    const media = knowledgeMediaFormat(filename);
    res.attachment(filename);
    if (media) res.type(media.mime);
    res.send(Buffer.from(await response.arrayBuffer()));
  }
}));
epistemeRouter.get("/terms", wrap(async (req, res) => {
  res.json(await queryKnowledge(caller(req), "term", eq("space_id", z.string().min(1).parse(req.query.space_id))));
}));
epistemeRouter.get("/documents/:id/diff", wrap(async (req, res) => {
  const c = caller(req), document = String(req.params.id);
  const from = z.string().min(1).parse(req.query.from), to = z.string().min(1).parse(req.query.to);
  const docs = await queryKnowledge(c, "document", eq("id", document));
  if (docs.length !== 1) throw epistemeError(404, "KNOWLEDGE_DOCUMENT_UNAVAILABLE", caller(req).credentials.locale);
  const versions = await queryKnowledge(c, "version", eq("document_id", document));
  if (![from, to].every(id => versions.some(version => version.id === id))) throw new HttpError(404, "Version unavailable");
  const passages = await queryKnowledge(c, "passage", eq("document_id", document));
  const rows = (version: string) => passages.filter(passage => passage.version_id === version && passage.parse_revision === versions.find(item => item.id === version)?.parse_revision).map(passage => ({
    id: String(passage.id), text: String(passage.text), ordinal: Number(passage.ordinal),
  } satisfies DiffPassage));
  res.json(compareKnowledgeVersions(rows(from), rows(to)));
}));
epistemeRouter.get("/object-types", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "object-types", {})); }));
epistemeRouter.get("/definition-options", wrap(async (req, res) => {
  const current = caller(req);
  const types: Array<{ name: string }> = await epistemePost(current, "object-types", {});
  const visible = new Set(types.map(type => type.name));
  const definitions = await listPublishedDefinitions(current);
  res.json(definitions.filter(definition => visible.has(definition.objectType))
    .map(({ id, name, objectType, parameters }) => ({ id, name, objectType, parameters })));
}));
epistemeRouter.post("/object-options", wrap(async (req, res) => {
  const input = z.object({ class_name: z.string().min(1), query: z.string().max(200).default(""), limit: z.number().int().min(1).max(50).default(30) }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "object-options", input));
}));
epistemeRouter.post("/object-backlinks", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), class_name: z.string().min(1), object_id: z.string().min(1) }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "object-backlinks", input));
}));
epistemeRouter.post("/document-links", wrap(async (req, res) => {
  const input = z.object({ document_id: z.string().min(1), version_id: z.string().min(1).optional() }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "document-links", input));
}));
epistemeRouter.post("/document-graph", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1) }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "document-graph", input));
}));
epistemeRouter.post("/object-knowledge", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), class_name: z.string().min(1), object_id: z.string().min(1) }).strict().parse(req.body);
  const current = caller(req);
  const knowledge = await epistemePost(current, "object-knowledge", input);
  const visible = await epistemePost(current, "read-capabilities", {});
  const articles = visible.article ? await queryKnowledge(current, "article", { operator: "logic", and: [
    eq("space_id", input.space_id), eq("subject_class", input.class_name), eq("subject_id", input.object_id),
  ] }) : [];
  const currentArticles = articles.filter(article => article.state === "current");
  const summary = currentArticles.sort((a, b) => Number(b.human_edited === "true") - Number(a.human_edited === "true") ||
    String(b.created_at).localeCompare(String(a.created_at)))[0];
  res.json({ ...knowledge, ...(summary ? { summary } : {}) });
}));
epistemeRouter.post("/actions/:operation", wrap(async (req, res) => {
  const payload = object.parse(req.body);
  const key = z.string().min(1).max(200).parse(req.header("Idempotency-Key"));
  res.json(await knowledgeAction(caller(req), String(req.params.operation), payload, key));
}));
epistemeRouter.post("/preview", wrap(async (req, res) => {
  const current = caller(req);
  await readUploadFiles(req, res, current.credentials.locale);
  const metadata = epistemeMetadataSchema.parse(JSON.parse(req.body.metadata));
  const spaces = await queryKnowledge(current, "space", eq("id", metadata.space_id));
  if (spaces.length !== 1) throw new HttpError(404, "Knowledge space unavailable");
  if (spaces[0].scope_type === "scenario" || spaces[0].access_role === "reader" || !(await configuration(current)).actions.register)
    throw new HttpError(403, "Document preview requires knowledge contribution permission");
  const files = req.files as Express.Multer.File[];
  if (!files?.length || files.reduce((sum, file) => sum + file.size, 0) > KNOWLEDGE_UPLOAD_MAX_BYTES)
    throw epistemeError(400, "KNOWLEDGE_UPLOAD_INVALID", current.credentials.locale);
  if (files.length > 1 && metadata.chunking?.corrections?.length) throw new HttpError(400, "Review corrections one document at a time");
  const results = [];
  for (const file of files) {
    const parsed = await parseEvidence(file.buffer, readableFilename(file.originalname), {
      id: "preview", documentId: "preview", spaceId: metadata.space_id, domainId: current.domainId,
      fileHash: knowledgeHash(file.buffer), parseRevision: 1, chunking: metadata.chunking,
    }, current.credentials.locale);
    results.push({ filename: readableFilename(file.originalname), quality: parsed.quality,
      passages: previewPassages(parsed.passages), truncated: parsed.passages.length > 100 });
  }
  res.setHeader("Cache-Control", "private, no-store");
  res.json({ results });
}));

function previewPassages(passages: Awaited<ReturnType<typeof parseEvidence>>["passages"]) {
  return passages.slice(0, 100).map(({ text, kind, location }) => ({ text: text.slice(0, 16000), kind, location }));
}

async function sourceVersion(current: EpistemeCaller, documentId: string, versionId?: string) {
  const [document] = await queryKnowledge(current, "document", eq("id", documentId));
  if (!document) throw epistemeError(404, "KNOWLEDGE_DOCUMENT_UNAVAILABLE", current.credentials.locale);
  const id = versionId ?? String(document.current_version_id);
  const [version] = await queryKnowledge(current, "version", eq("id", id));
  if (!version || version.document_id !== documentId) throw new HttpError(404, "Version unavailable");
  const response = await fetch(config.dataQuery.baseUrl + "/episteme/files/" + encodeURIComponent(id), { headers: callerHeaders(current) });
  if (!response.ok) throw new HttpError(response.status, "Source unavailable");
  return { document, version, bytes: Buffer.from(await response.arrayBuffer()) };
}

epistemeRouter.post("/documents/:id/preview", wrap(async (req, res) => {
  const chunking = knowledgeChunkingSchema.parse(req.body.chunking);
  const current = caller(req), source = await sourceVersion(current, String(req.params.id), z.string().optional().parse(req.body.version_id));
  const result = await parseEvidence(source.bytes, String(source.version.filename), {
    id: "preview", documentId: String(source.document.id), spaceId: String(source.document.space_id), domainId: current.domainId,
    fileHash: knowledgeHash(source.bytes), parseRevision: 1, chunking,
  }, current.credentials.locale);
  res.setHeader("Cache-Control", "private, no-store");
  res.json({ results: [{ filename: source.version.filename, quality: result.quality, passages: previewPassages(result.passages), truncated: result.passages.length > 100 }] });
}));
epistemeRouter.post("/documents/:id/reprocess", wrap(async (req, res) => {
  const chunking = knowledgeChunkingSchema.parse(req.body.chunking);
  const current = caller(req), source = await sourceVersion(current, String(req.params.id), z.string().optional().parse(req.body.version_id));
  const result = await uploadKnowledge(current, source.bytes, String(source.version.filename), {
    ...source.document, document_id: source.document.id, chunking, activate: req.body.activate !== false,
  }, z.string().min(1).max(200).parse(req.header("Idempotency-Key")), true);
  res.status(202).json({ results: [result] });
}));
epistemeRouter.post("/documents/:id/retry-processing", wrap(async (req, res) => {
  const current = caller(req), source = await sourceVersion(current, String(req.params.id), z.string().min(1).parse(req.body.version_id));
  if (source.document.state === "offline" || source.version.processing_state !== "failed")
    throw epistemeError(409, "KNOWLEDGE_RETRY_UNAVAILABLE", current.credentials.locale);
  const chunking = typeof source.version.chunking_json === "string" ? JSON.parse(source.version.chunking_json) : source.version.chunking_json;
  const result = await uploadKnowledge(current, source.bytes, String(source.version.filename), {
    ...source.document, document_id: source.document.id, chunking, activate: false,
  }, z.string().min(1).max(200).parse(req.header("Idempotency-Key")), true);
  res.status(202).json({ results: [result] });
}));
epistemeRouter.post("/versions/:id/retry-enhancement", wrap(async (req, res) => {
  const current = caller(req);
  const [version] = await queryKnowledge(current, "version", eq("id", String(req.params.id)));
  if (!version) throw new HttpError(404, "Version unavailable");
  res.json(await knowledgeAction(current, "submit-extracted", { document_id: version.document_id, version_id: version.id,
    extract: true, retry_enhancement: true }, randomUUID()));
}));
epistemeRouter.post("/index/status", wrap(async (req, res) => {
  res.json(await epistemePost(caller(req), "index/status", { space_id: z.string().min(1).parse(req.body.space_id) }));
}));
epistemeRouter.post("/index/rebuild", wrap(async (req, res) => {
  res.json(await epistemePost(caller(req), "index/rebuild", { space_id: z.string().min(1).parse(req.body.space_id) }));
}));

epistemeRouter.post("/upload", wrap(async (req, res) => {
  const current = caller(req);
  await readUploadFiles(req, res, current.credentials.locale);
  const files = req.files as Express.Multer.File[];
  if (!files?.length || files.reduce((sum, file) => sum + file.size, 0) > KNOWLEDGE_UPLOAD_MAX_BYTES) throw epistemeError(400, "KNOWLEDGE_UPLOAD_INVALID", current.credentials.locale);
  const metadata = epistemeMetadataSchema.parse(JSON.parse(req.body.metadata));
  const key = z.string().min(1).max(200).parse(req.header("Idempotency-Key"));
  if (files.length > 1 && metadata.chunking?.corrections?.length) throw new HttpError(400, "Review corrections one document at a time");
  if (metadata.document_id && files.length !== 1) throw epistemeError(400, "KNOWLEDGE_NEW_VERSION_SINGLE_FILE", current.credentials.locale);
  if (files.length > 1) await validateKnowledgeMediaFiles(files.map(file => file.originalname),
    current.domainId, current.userId, current.credentials.locale);
  const results = [];
  for (const [index, file] of files.entries()) {
    const filename = readableFilename(file.originalname);
    results.push(await uploadKnowledge(current, file.buffer, filename,
      { ...metadata, title: files.length > 1 ? filename : metadata.title }, `${key}:${index}`, req.query.wait !== "true"));
  }
  res.status(req.query.wait === "true" ? 200 : 202).json({ results });
}));
epistemeRouter.post("/attribute-documents/bind", wrap(async (req, res) => {
  const input = linkAttributeDocumentSchema.parse(req.body);
  res.json(await linkAttributeDocument(caller(req), input));
}));
epistemeRouter.post("/attribute-documents/append", wrap(async (req, res) => {
  const input = appendAttributeDocumentSchema.parse(req.body);
  const key = z.string().trim().min(1).max(200).parse(req.header("Idempotency-Key"));
  const wait = req.query.wait === "true";
  res.status(wait ? 200 : 202).json(await appendAttributeDocument(caller(req), input, key, { background: !wait }));
}));
epistemeRouter.post("/search", wrap(async (req, res) => {
  res.json(await searchKnowledgeService(caller(req), epistemeSearchSchema.parse(req.body)));
}));

epistemeRouter.get("/health", wrap(async (req, res) => {
  res.json(await readKnowledgeHealth(caller(req), z.string().min(1).parse(req.query.space_id)));
}));
epistemeRouter.get("/records/:kind", wrap(async (req, res) => {
  const kind = z.enum(["qa", "article", "evaluation", "evaluation_run", "feedback", "proposal", "source", "source_item", "subscription", "change", "notice"]).parse(req.params.kind);
  res.json(await queryKnowledge(caller(req), kind, eq("space_id", z.string().min(1).parse(req.query.space_id))));
}));

epistemeRouter.post("/answer", wrap(async (req, res) => {
  const controller = new AbortController();
  const cancel = () => controller.abort();
  res.once("close", cancel);
  try {
    res.json(await answerKnowledge(caller(req), knowledgeAnswerRequestSchema.parse(req.body), "ui", controller.signal));
  } finally {
    res.off("close", cancel);
  }
}));
epistemeRouter.get("/facts/:retrievalId/:datasetId", wrap(async (req, res) => {
  const uuid = z.string().uuid();
  res.json(await readKnowledgeDataset(caller(req), uuid.parse(req.params.retrievalId), uuid.parse(req.params.datasetId)));
}));

epistemeRouter.post("/evaluation/:id/run", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), retrieval: knowledgeRetrievalSchema.optional() }).strict().parse(req.body);
  res.json(await evaluateKnowledge(caller(req), input.space_id, z.string().uuid().parse(req.params.id), undefined, input.retrieval));
}));
epistemeRouter.post("/articles/generate", wrap(async (req, res) => {
  const input = z.object({
    space_id: z.string().min(1), title: z.string().trim().min(1).max(200), query: z.string().trim().min(1).max(4000),
    object: z.object({ class_name: z.string().min(1), object_id: z.string().min(1) }).strict().optional(),
  }).strict().parse(req.body);
  res.json(await generateKnowledgeArticle(caller(req), input));
}));

epistemeRouter.post("/reviewed-answers", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), query: z.string().trim().min(1).max(4000) }).strict().parse(req.body);
  const current = caller(req);
  const visible = await epistemePost(current, "read-capabilities", {});
  if (!visible.qa) { res.json([]); return; }
  const rows = await queryKnowledge(current, "qa", { operator: "logic", and: [eq("space_id", input.space_id), eq("state", "confirmed")] });
  const query = input.query.toLocaleLowerCase();
  const matching = rows.filter(row => [row.question, row.answer].some(value => String(value).toLocaleLowerCase().includes(query))).slice(0, 20);
  const evidence = matching.map(row => ({ row, ids: sourcePassageIds(row) }));
  const ids = [...new Set(evidence.flatMap(record => record.ids))];
  const readable = new Set<string>();
  for (let offset = 0; offset < ids.length; offset += 250) {
    const current = await epistemePost(caller(req), "revalidate", { space_id: input.space_id, passage_ids: ids.slice(offset, offset + 250) });
    for (const row of current) readable.add(String(row.id));
  }
  res.json(evidence.filter(record => record.ids.length && record.ids.every(id => readable.has(id))).map(record => record.row));
}));

epistemeRouter.post("/object-facts", wrap(async (req, res) => {
  const input = z.object({ class_name: z.string().min(1), object_id: z.string().min(1), include_relationships: z.boolean().optional() }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "object-facts", input));
}));

epistemeRouter.get("/object-coverage", wrap(async (req, res) => {
  const space = z.string().min(1).parse(req.query.space_id);
  res.json(await epistemePost(caller(req), "object-coverage", { space_id: space }));
}));

epistemeRouter.get("/images/:id", wrap(async (req, res) => {
  const id = z.string().regex(/^passage_[a-f0-9]+$/).parse(req.params.id);
  const response = await fetch(`${config.dataQuery.baseUrl}/episteme/images/${id}`, { headers: callerHeaders(caller(req)) });
  if (!response.ok) throw new HttpError(response.status, "Image unavailable");
  res.setHeader("Cache-Control", "private, no-store");
  res.setHeader("X-Content-Type-Options", "nosniff");
  res.type(response.headers.get("Content-Type") ?? "application/octet-stream").send(Buffer.from(await response.arrayBuffer()));
}));

epistemeRouter.post("/articles/:id/edit", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), title: z.string().trim().min(1).max(200),
    sentences: z.array(z.string().trim().min(1).max(1600)).min(1).max(24),
  }).strict().parse(req.body);
  res.json(await editKnowledgeArticle(caller(req), input.space_id, z.string().uuid().parse(req.params.id), input.title, input.sentences));
}));

epistemeRouter.get("/extensions", wrap(async (req, res) => {
  const { actions } = await configuration(caller(req));
  res.json({ proposals: !!actions["save-proposal"], schema: !!actions["apply-schema-proposal"], instances: !!actions["adopt-proposal"] });
}));
epistemeRouter.post("/proposals/generate", wrap(async (req, res) => {
  const input = z.object({
    space_id: z.string().min(1), kind: z.enum(["schema", "instance", "bootstrap", "primitive"]), document_ids: z.array(z.string().min(1)).min(2).max(50).optional(), query: z.string().trim().min(1).max(4000), backfill_id: z.string().uuid().optional(), class_name: z.string().min(1).optional(), document_id: z.string().min(1).optional(),
  }).strict().parse(req.body);
  if (input.kind === "bootstrap" && !input.document_ids) throw new HttpError(400, "Select at least two documents");
  res.json(await generateKnowledgeProposals(caller(req), input));
}));

epistemeRouter.get("/proposals/:id/handoff", wrap(async (req, res) => {
  res.json(await exportCapabilityProposal(caller(req), z.string().min(1).parse(req.query.space_id), z.string().uuid().parse(req.params.id)));
}));

epistemeRouter.post("/approvals", wrap(async (req, res) => {
  const input = z.object({ operation: z.enum(["adopt-claim", "adopt-proposal", "apply-schema-proposal"]),
    space_id: z.string().min(1), id: z.string().min(1), expected_value: z.unknown().optional(),
  }).strict().parse(req.body);
  const current = caller(req);
  const installed = await configuration(current);
  const workflowId = installed.extensionWorkflows?.[input.operation];
  if (!workflowId || !installed.actions[input.operation]) throw new HttpError(403, "Knowledge extension is unavailable");
  const { operation, ...payload } = input;
  const run = await praxisRequest(current, "/runs", {
    workflowId, requester: current.userId, auto: true,
    inputs: { s1: { document_id: "", payload: JSON.stringify(payload), idempotency_key: z.string().min(1).parse(req.header("Idempotency-Key")) } },
    goalText: operation, actsOn: [{ targetClass: operation === "adopt-claim" ? "episteme_assertion" : "episteme_proposal", targetId: input.id }],
  });
  res.status(202).json({ id: run.id, state: run.status });
}));

epistemeRouter.get("/claims", wrap(async (req, res) => {
  const current = caller(req), space = z.string().min(1).parse(req.query.space_id);
  const documents = await queryKnowledge(current, "document", eq("space_id", space));
  if (!documents.length) { res.json([]); return; }
  const visible = new Set(documents.map(row => row.id));
  res.json((await queryKnowledge(current, "assertion", { field: "document_id", operator: "in", value: [...visible] }))
    .map(row => ({ ...row, documentTitle: documents.find(document => document.id === row.document_id)?.title })));
}));

epistemeRouter.post("/capabilities/:name", wrap(async (req, res) => {
  const current = caller(req);
  const [visible, installed] = await Promise.all([
    epistemePost(current, "read-capabilities", {}), configuration(current),
  ]);
  const capability = knowledgeCapabilities(current, visible, installed.actions, "ui").find(item => item.name === req.params.name);
  if (!capability) throw new HttpError(404, "Knowledge capability is unavailable");
  res.json(await capability.execute(capability.input.parse(req.body)));
}));

epistemeRouter.post("/claim-current", wrap(async (req, res) => {
  const input = z.object({ id: z.string().min(1) }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "claim-current", input));
}));


epistemeRouter.get("/reextraction-plan", wrap(async (req, res) => {
  res.json(await epistemePost(caller(req), "reextraction-plan", { space_id: z.string().min(1).parse(req.query.space_id) }));
}));
epistemeRouter.post("/reextract", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), document_id: z.string().min(1), model_hash: z.string().regex(/^[a-f0-9]{64}$/) }).strict().parse(req.body);
  const current = caller(req);
  const plan = await epistemePost(current, "reextraction-plan", { space_id: input.space_id });
  const item = plan.find((row: any) => row.document_id === input.document_id && row.model_hash === input.model_hash);
  if (!item) throw new HttpError(409, "The re-extraction plan changed");
  const key = z.string().min(1).max(200).parse(req.header("Idempotency-Key"));
  const [document] = await queryKnowledge(current, "document", eq("id", item.document_id));
  const [version] = await queryKnowledge(current, "version", eq("id", item.version_id));
  if (!document || !version) throw new HttpError(404, "Extraction source is unavailable");
  const { workflowId } = await configuration(current);
  const payloads = [
    { document_id: item.document_id, version_id: item.version_id, parse_revision: version.parse_revision, parse_source: true },
    { document_id: item.document_id, version_id: item.version_id },
    { document_id: item.document_id, version_id: item.version_id, revision: document.revision, activate: true },
    { document_id: item.document_id, version_id: item.version_id, extract: true, reextract: true, model_hash: item.model_hash },
  ];
  const inputs = Object.fromEntries(payloads.map((payload, index) => [`s${index + 1}`, {
    document_id: item.document_id, payload: JSON.stringify(payload), idempotency_key: `${key}:reextract:s${index + 1}`,
  }]));
  const run = await praxisRequest(current, "/runs", { workflowId, requester: current.userId, inputs, auto: true,
    goalText: String(document.title), actsOn: [{ targetClass: "episteme_document", targetId: item.document_id }] });
  if (run.status !== "completed") throw new HttpError(422, "Re-extraction has not completed", "EXTRACTION_INCOMPLETE", { runId: run.id, state: run.status });
  res.json({ runId: run.id, state: run.status });
}));


epistemeRouter.get("/connectors", wrap(async (req, res) => {
  const installed = await configuration(caller(req));
  if (!installed.actions["save-source"]) throw new HttpError(403, "Connector management is unavailable");
  res.json(connectorOptions());
}));
epistemeRouter.post("/sources/:id/sync", wrap(async (req, res) => {
  res.json(await syncConnector(caller(req), z.string().min(1).parse(req.params.id)));
}));

epistemeRouter.get("/notifications", wrap(async (req, res) => {
  res.json(await listKnowledgeNotifications(caller(req), z.string().min(1).parse(req.query.space_id)));
}));
