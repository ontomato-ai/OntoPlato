import { z } from "zod";

const id = z.string().trim().min(1).max(200);
export const KNOWLEDGE_FILE_MAX_BYTES = 256 * 1024 * 1024;
export const KNOWLEDGE_UPLOAD_MAX_BYTES = 512 * 1024 * 1024;
const knowledgeMediaFormats = {
  mp3: ["audio", "audio/mpeg"], wav: ["audio", "audio/wav"], m4a: ["audio", "audio/mp4"],
  mp4: ["video", "video/mp4"], webm: ["video", "video/webm"],
} as const;
const knowledgeFileExtensions = ["pdf", "doc", "docx", "ppt", "pptx", "xls", "xlsx", "md", "markdown", "txt",
  "htm", "html", "png", "jpg", "jpeg", "tif", "tiff", "bmp", "webp", ...Object.keys(knowledgeMediaFormats)];
export const KNOWLEDGE_FILE_ACCEPT = knowledgeFileExtensions.map(extension => `.${extension}`).join(",");
const fileExtension = (filename: string) => /\.([a-z0-9]+)$/i.exec(filename)?.[1]?.toLowerCase() ?? "";
export function isKnowledgeFile(filename: string) { return knowledgeFileExtensions.includes(fileExtension(filename)); }
export function knowledgeMediaFormat(filename: string) {
  const extension = fileExtension(filename);
  if (!Object.hasOwn(knowledgeMediaFormats, extension)) return undefined;
  const [kind, mime] = knowledgeMediaFormats[extension as keyof typeof knowledgeMediaFormats];
  return { kind, mime };
}
export const knowledgeMediaLocationSchema = z.object({
  kind: z.literal("media"), startMs: z.number().int().nonnegative(), endMs: z.number().int().positive(),
  track: z.enum(["audio", "video"]),
}).refine(location => location.endMs > location.startMs, "Invalid media time range");

const hash = z.string().regex(/^[a-f0-9]{64}$/);

export const knowledgeObjectRefSchema = z.object({
  domainId: id,
  className: id,
  objectId: id,
}).strict();

export const knowledgeVersionSchema = z.object({
  id,
  documentId: id,
  spaceId: id,
  domainId: id,
  fileHash: hash,
  mediaRef: id,
  versionNo: z.number().int().positive(),
}).strict();

/** Offsets count UTF-16 code units in the decoded source, with an exclusive end. */
export const knowledgeTextLocationSchema = z.object({
  kind: z.literal("text"),
  start: z.number().int().nonnegative(),
  end: z.number().int().positive(),
  startLine: z.number().int().positive(),
  endLine: z.number().int().positive(),
}).strict().refine(value => value.end > value.start && value.endLine >= value.startLine, "Invalid text location");

export const knowledgePassageSchema = z.object({
  id,
  domainId: id,
  spaceId: id,
  documentId: id,
  versionId: id,
  parseRevision: z.number().int().positive(),
  ordinal: z.number().int().nonnegative(),
  lineageId: id,
  contentHash: hash,
  text: z.string().min(1),
  headingPath: z.array(z.string()).max(6),
  location: knowledgeTextLocationSchema,
}).strict();

export const knowledgeMentionProposalSchema = z.object({
  passageId: id,
  target: knowledgeObjectRefSchema,
  start: z.number().int().nonnegative(),
  end: z.number().int().positive(),
  quote: z.string().min(1),
  confidence: z.number().min(0).max(1),
}).strict().refine(value => value.end > value.start, "Invalid mention span");

export const knowledgeSearchRequestSchema = z.object({
  query: z.string().trim().min(1).max(4000),
  spaceId: id,
  mode: z.enum(["keyword", "vector", "hybrid"]).default("hybrid"),
  limit: z.number().int().min(1).max(50).default(10),
  scope: z.discriminatedUnion("kind", [
    z.object({ kind: z.literal("object"), object: knowledgeObjectRefSchema }).strict(),
    z.object({ kind: z.literal("type"), className: id }).strict(),
    z.object({ kind: z.literal("definition"), definitionId: id, parameters: z.record(z.unknown()).default({}) }).strict(),
  ]).optional(),
}).strict();

export type KnowledgeObjectRef = z.infer<typeof knowledgeObjectRefSchema>;
export type KnowledgeVersion = z.infer<typeof knowledgeVersionSchema>;
export type KnowledgePassage = z.infer<typeof knowledgePassageSchema>;
export type KnowledgeMentionProposal = z.infer<typeof knowledgeMentionProposalSchema>;
export type KnowledgeSearchRequest = z.infer<typeof knowledgeSearchRequestSchema>;

/** Storage and transport boundaries must supply a verified caller, never a request-body identity. */
export interface KnowledgeCaller {
  domainId: string;
  principalId: string;
}

export interface KnowledgeIndexHit {
  passageId: string;
}

/** Only the fact owner can attest to visibility and current document/version state. */
export interface AuthorizedKnowledgePassage {
  passage: KnowledgePassage;
  documentState: "active" | "offline";
  currentVersionId: string;
  currentParseRevision: number;
}

export interface KnowledgeSearchHit {
  passage: KnowledgePassage;
  score: number;
}

export const knowledgeRetrievalSchema = z.object({
  mode: z.enum(["keyword", "vector", "hybrid"]).default("hybrid"),
  topK: z.number().int().min(1).max(50).default(12),
  candidateLimit: z.number().int().min(1).max(50).default(40),
  rerank: z.boolean().default(true),
  minRelevance: z.number().min(0).max(1).default(0.35),
  parentContext: z.boolean().default(true),
}).strict();
export type KnowledgeRetrieval = z.infer<typeof knowledgeRetrievalSchema>;

export const knowledgeAnswerRequestSchema = z.object({
  space_id: id,
  query: z.string().trim().min(1).max(4000),
  route: z.enum(["auto", "narrative", "fact", "mixed"]).default("auto"),
  version_scope: z.enum(["current", "history", "all"]).default("current"),
  object: z.object({ class_name: id, object_id: id }).strict().optional(),
  retrieval: knowledgeRetrievalSchema.optional(),
}).strict();

export const knowledgeCitationSchema = z.object({
  kind: z.enum(["passage", "fact"]),
  id,
  title: z.string(),
  href: z.string(),
  documentId: id.optional(),
  versionId: id.optional(),
  location: z.unknown().optional(),
  availability: z.literal("deleted").optional(),
}).strict();

export const knowledgeAnswerSchema = z.object({
  status: z.enum(["answered", "insufficient", "partial"]),
  route: z.enum(["narrative", "fact", "mixed"]),
  sentences: z.array(z.object({ text: z.string(), citations: z.array(knowledgeCitationSchema).min(1) }).strict()),
  recordId: id.optional(),
}).strict();

export type KnowledgeAnswerRequest = z.input<typeof knowledgeAnswerRequestSchema>;
export type KnowledgeAnswer = z.infer<typeof knowledgeAnswerSchema>;
export type KnowledgeCitation = z.infer<typeof knowledgeCitationSchema>;

const knowledgeParameters = z.record(z.unknown());
export const epistemeSearchSchema = z.object({
  query: z.string().trim().min(1).max(4000), space_id: z.string().min(1),
  mode: z.enum(["keyword", "vector", "hybrid"]).default("hybrid"), limit: z.number().int().min(1).max(50).default(10),
  rerank: z.boolean().optional(), min_relevance: z.number().min(0).max(1).optional(),
  candidate_limit: z.number().int().min(1).max(50).optional(),
  object_ids: z.array(z.string()).max(10000).optional(), object_type: z.string().optional(), predicate: z.string().trim().min(1).optional(),
  state: z.enum(["active", "draft", "offline"]).default("active"),
  neighborhood: z.boolean().default(false),
  version_scope: z.enum(["current", "history", "all"]).default("current"),
  version_ids: z.array(z.string().min(1)).max(100).optional(),
  definitionId: z.string().optional(), parameters: knowledgeParameters.optional(),
  document_type: z.string().optional(), from: z.string().datetime().optional(), to: z.string().datetime().optional(),
}).strict();
/** Lengths use UTF-16 code units; table and image blocks retain their source structure. */
export const knowledgeChunkingSchema = z.object({
  maxLength: z.number().int().min(200).max(16000).default(1600),
  overlap: z.number().int().min(0).max(2000).default(0),
  strategy: z.enum(["paragraph", "parent-child"]).default("paragraph"),
  cleanWhitespace: z.boolean().default(false),
  removeRepeatedHeaders: z.boolean().default(false),
  corrections: z.array(z.object({ ordinal: z.number().int().nonnegative(), text: z.string().max(16000).optional(), exclude: z.boolean().default(false) }).strict()).max(1000).default([]),
}).strict().refine(value => value.overlap < value.maxLength, "Overlap must be smaller than chunk length");
export type KnowledgeChunking = z.input<typeof knowledgeChunkingSchema>;

export const epistemeMetadataSchema = z.object({ space_id: z.string().min(1), title: z.string().min(1).max(500), document_id: z.string().optional(),
  activate: z.boolean().default(true),
  chunking: knowledgeChunkingSchema.optional(),
  owner_id: z.string().min(1).optional(),
  document_type: z.string().max(100).optional(), labels: z.array(z.string().max(100)).max(30).default([]),
  effective_from: z.string().datetime().optional(), effective_to: z.string().datetime().optional(), review_at: z.string().datetime().optional(),
}).strict();

export type EpistemeSearchRequest = z.input<typeof epistemeSearchSchema>;
export const epistemeIngestSchema = epistemeMetadataSchema.extend({
  filename: id,
  bytes: z.string().min(1).max(4 * Math.ceil(KNOWLEDGE_FILE_MAX_BYTES / 3)),
  idempotency_key: id,
});
export type EpistemeIngestRequest = z.input<typeof epistemeIngestSchema>;


/** A readable source span. Mention confirmation does not adopt a business fact. */
export interface KnowledgeBacklink {
  id: string;
  state: "confirmed" | "proposed";
  quote: string;
  quoteStart?: number;
  quoteEnd?: number;
  propertyName?: string;
  documentId: string;
  documentTitle: string;
  documentState: string;
  historical: boolean;
  documentType?: string;
  versionId: string;
  versionNo: number;
  passageId: string;
  text: string;
  location: unknown;
  context: { id: string; text: string; location: unknown; position: "before" | "after" }[];
}
export interface KnowledgeLinkedObject {
  className: string;
  objectId: string;
  label: string;
  description: string;
  links: KnowledgeBacklink[];
}
export interface KnowledgeBacklinks {
  object: Omit<KnowledgeLinkedObject, "links">;
  links: KnowledgeBacklink[];
  canReview: boolean;
  canAddAlias: boolean;
}

/** Current, readable evidence connecting documents through confirmed object mentions. */
export interface KnowledgeDocumentRelation {
  id: string;
  sourceId: string;
  targetId: string;
  kind: "related" | "references" | "supplements" | "supersedes";
  note: string;
  sourceTitle: string;
  targetTitle: string;
}

export interface KnowledgeDocumentGraph {
  relations?: KnowledgeDocumentRelation[];
  documents: { id: string; title: string; documentType: string; state: string }[];
  objects: {
    className: string;
    objectId: string;
    label: string;
    mentions: { documentId: string; versionId: string; passageId: string }[];
  }[];
}
