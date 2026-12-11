import { z } from "zod";

const id = z.string().trim().min(1).max(200);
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

export const knowledgeAnswerRequestSchema = z.object({
  space_id: id,
  query: z.string().trim().min(1).max(4000),
  route: z.enum(["auto", "narrative", "fact", "mixed"]).default("auto"),
  version_scope: z.enum(["current", "history", "all"]).default("current"),
  object: z.object({ class_name: id, object_id: id }).strict().optional(),
}).strict();

export const knowledgeCitationSchema = z.object({
  kind: z.enum(["passage", "fact"]),
  id,
  title: z.string(),
  href: z.string(),
  documentId: id.optional(),
  versionId: id.optional(),
  location: z.unknown().optional(),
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
  object_ids: z.array(z.string()).max(10000).optional(), object_type: z.string().optional(), predicate: z.string().trim().min(1).optional(),
  state: z.enum(["active", "draft", "offline"]).default("active"),
  neighborhood: z.boolean().default(false),
  version_scope: z.enum(["current", "history", "all"]).default("current"),
  version_ids: z.array(z.string().min(1)).max(100).optional(),
  definitionId: z.string().optional(), parameters: knowledgeParameters.optional(),
  document_type: z.string().optional(), from: z.string().datetime().optional(), to: z.string().datetime().optional(),
}).strict();
export const epistemeMetadataSchema = z.object({ space_id: z.string().min(1), title: z.string().min(1).max(500), document_id: z.string().optional(),
  activate: z.boolean().default(true),
  owner_id: z.string().min(1).optional(),
  document_type: z.string().max(100).optional(), labels: z.array(z.string().max(100)).max(30).default([]),
  effective_from: z.string().datetime().optional(), effective_to: z.string().datetime().optional(), review_at: z.string().datetime().optional(),
}).strict();

export type EpistemeSearchRequest = z.input<typeof epistemeSearchSchema>;
export const epistemeIngestSchema = epistemeMetadataSchema.extend({
  filename: id,
  bytes: z.string().min(1).max(64 * 1024 * 1024),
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
export interface KnowledgeDocumentGraph {
  documents: { id: string; title: string; documentType: string; state: string }[];
  objects: {
    className: string;
    objectId: string;
    label: string;
    mentions: { documentId: string; versionId: string; passageId: string }[];
  }[];
}
