import { Router } from "express";
import multer from "multer";
import { z } from "zod";
import { context, wrap } from "../utils/agent-host";
import { HttpError } from "../../utils/errors";
import { callerHeaders, listIngestions, epistemePost, knowledgeAction, queryKnowledge, searchKnowledgeService, uploadKnowledge, type EpistemeCaller } from "../../services/episteme/service";
import { epistemeSearchSchema, epistemeMetadataSchema } from "../../services/episteme/schemas";
import { config } from "../../config/application";
import { previewKnowledgePage } from "../../services/episteme/document-parser";
import { compareKnowledgeVersions, type DiffPassage } from "../../services/episteme/version-diff";

export const epistemeRouter = Router();
const upload = multer({ storage: multer.memoryStorage(), limits: { fileSize: 48 * 1024 * 1024, files: 10 } });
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

epistemeRouter.post("/refresh-model", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "refresh-model", {})); }));
epistemeRouter.post("/install", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "install", {})); }));
epistemeRouter.get("/spaces", wrap(async (req, res) => { res.json(await queryKnowledge(caller(req), "space")); }));
epistemeRouter.get("/ingestions", wrap(async (req, res) => {
  const tasks = await listIngestions(caller(req), z.string().min(1).parse(req.query.space_id));
  res.json(tasks.map(task => ({ ...task, title: readableFilename(String(task.title)), filename: readableFilename(String(task.filename)) })));
}));
epistemeRouter.get("/documents", wrap(async (req, res) => {
  const space = z.string().min(1).parse(req.query.space_id);
  const current = caller(req);
  const documents = await queryKnowledge(current, "document", eq("space_id", space));
  const now = Date.now();
  res.json(documents.map(document => {
    const overdue = document.state === "active" && [document.review_at, document.effective_to]
      .some(value => typeof value === "string" && value.length > 0 && Date.parse(value) <= now);
    return { ...document, title: readableFilename(String(document.title)), review_due: overdue, review_assigned_to_me: overdue && document.owner_id === current.userId };
  }));
}));
epistemeRouter.get("/documents/:id", wrap(async (req, res) => {
  const c = caller(req), id = String(req.params.id);
  const documents = await queryKnowledge(c, "document", eq("id", id));
  if (documents.length !== 1) throw new HttpError(404, "Document unavailable");
  const [versions, passages, mentions, assertions] = await Promise.all([
    queryKnowledge(c, "version", eq("document_id", id)), queryKnowledge(c, "passage", eq("document_id", id)),
    queryKnowledge(c, "mention", eq("document_id", id)), queryKnowledge(c, "assertion", eq("document_id", id)),
  ]);
  res.json({ document: { ...documents[0], title: readableFilename(String(documents[0].title)) },
    versions: versions.map(version => ({ ...version, filename: readableFilename(String(version.filename)) })), passages, mentions, assertions });
}));
epistemeRouter.get("/versions/:id/source", wrap(async (req, res) => {
  const c = caller(req), id = String(req.params.id);
  const versions = await queryKnowledge(c, "version", eq("id", id));
  if (versions.length !== 1) throw new HttpError(404, "Source unavailable");
  const response = await fetch(`${config.dataQuery.baseUrl}/episteme/files/${encodeURIComponent(id)}`, { headers: callerHeaders(c) });
  if (!response.ok) throw new HttpError(response.status, "Source unavailable");
  const bytes = Buffer.from(await response.arrayBuffer());
  res.setHeader("Cache-Control", "private, no-store");
  if (req.query.page !== undefined) {
    const page = z.coerce.number().int().min(1).max(1000).parse(req.query.page);
    const preview = await previewKnowledgePage(bytes, String(versions[0].filename), page);
    res.type(preview.mime).send(preview.bytes);
  } else {
    res.attachment(readableFilename(String(versions[0].filename))).send(bytes);
  }
}));
epistemeRouter.get("/terms", wrap(async (req, res) => {
  res.json(await queryKnowledge(caller(req), "term", eq("space_id", z.string().min(1).parse(req.query.space_id))));
}));
epistemeRouter.get("/documents/:id/diff", wrap(async (req, res) => {
  const c = caller(req), document = String(req.params.id);
  const from = z.string().min(1).parse(req.query.from), to = z.string().min(1).parse(req.query.to);
  const docs = await queryKnowledge(c, "document", eq("id", document));
  if (docs.length !== 1) throw new HttpError(404, "Document unavailable");
  const versions = await queryKnowledge(c, "version", eq("document_id", document));
  if (![from, to].every(id => versions.some(version => version.id === id))) throw new HttpError(404, "Version unavailable");
  const passages = await queryKnowledge(c, "passage", eq("document_id", document));
  const rows = (version: string) => passages.filter(passage => passage.version_id === version && passage.parse_revision === versions.find(item => item.id === version)?.parse_revision).map(passage => ({
    id: String(passage.id), text: String(passage.text), ordinal: Number(passage.ordinal),
  } satisfies DiffPassage));
  res.json(compareKnowledgeVersions(rows(from), rows(to)));
}));
epistemeRouter.get("/object-types", wrap(async (req, res) => { res.json(await epistemePost(caller(req), "object-types", {})); }));
epistemeRouter.post("/object-options", wrap(async (req, res) => {
  const input = z.object({ class_name: z.string().min(1), query: z.string().max(200).default(""), limit: z.number().int().min(1).max(50).default(30) }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "object-options", input));
}));
epistemeRouter.post("/object-knowledge", wrap(async (req, res) => {
  const input = z.object({ space_id: z.string().min(1), class_name: z.string().min(1), object_id: z.string().min(1) }).strict().parse(req.body);
  res.json(await epistemePost(caller(req), "object-knowledge", input));
}));
epistemeRouter.post("/actions/:operation", wrap(async (req, res) => {
  const payload = object.parse(req.body);
  const key = z.string().min(1).max(200).parse(req.header("Idempotency-Key"));
  res.json(await knowledgeAction(caller(req), String(req.params.operation), payload, key));
}));
epistemeRouter.post("/upload", upload.array("files", 10), wrap(async (req, res) => {
  const files = req.files as Express.Multer.File[];
  if (!files?.length || files.reduce((sum, file) => sum + file.size, 0) > 64 * 1024 * 1024) throw new HttpError(400, "Upload 1–10 files totaling at most 64 MiB");
  const metadata = epistemeMetadataSchema.parse(JSON.parse(req.body.metadata));
  const key = z.string().min(1).max(200).parse(req.header("Idempotency-Key"));
  if (metadata.document_id && files.length !== 1) throw new HttpError(400, "Upload one file when creating a new version");
  const results = [];
  for (const [index, file] of files.entries()) {
    const filename = readableFilename(file.originalname);
    results.push(await uploadKnowledge(caller(req), file.buffer, filename,
      { ...metadata, title: files.length > 1 ? filename : metadata.title }, `${key}:${index}`, req.query.wait !== "true"));
  }
  res.status(req.query.wait === "true" ? 200 : 202).json({ results });
}));
epistemeRouter.post("/search", wrap(async (req, res) => {
  res.json(await searchKnowledgeService(caller(req), epistemeSearchSchema.parse(req.body)));
}));
