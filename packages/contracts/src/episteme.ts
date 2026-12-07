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
