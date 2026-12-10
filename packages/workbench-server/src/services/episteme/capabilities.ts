import { epistemeIngestSchema, knowledgeAnswerRequestSchema } from "@ontomato/contracts/episteme";
import { answerKnowledge } from "./answer";
import { z } from "zod";
import { HttpError } from "../../utils/errors";
import { epistemeSearchSchema } from "./schemas";
import { readKnowledgeHealth } from "./governance";
import { epistemePost, knowledgeAction, queryKnowledge, searchKnowledgeService, uploadKnowledge, type EpistemeCaller } from "./service";

const id = z.string().min(1).max(200);
const eq = (field: string, value: unknown) => ({ field, operator: "=", value });
type Row = Record<string, any>;
export interface KnowledgeCapability {
  name: string;
  title: string;
  input: z.ZodObject<any>;
  execute: (input: Row) => Promise<unknown>;
}

/** Protocol adapters compile this capability surface after kernel authorization. */
export function knowledgeCapabilities(caller: EpistemeCaller, visible: Record<string, boolean>, actions: Record<string, string>, destination: "ui" | "external" = "external"): KnowledgeCapability[] {
  const capabilities: KnowledgeCapability[] = [];
  async function exportRows(rows: Row[]) {
    if (destination === "ui") return rows;
    for (const document of new Set(rows.map(row => String(row.document_id ?? row.id))))
      await epistemePost(caller, "egress", { document_id: document, destination: "external" });
    return rows;
  }
  if (visible.search) capabilities.push({ name: "search_knowledge", title: "Search knowledge", input: epistemeSearchSchema,
    execute: async input => exportRows(await searchKnowledgeService(caller, input)) });
  if (visible.search) capabilities.push({ name: "ask_knowledge", title: "Ask knowledge with source citations", input: knowledgeAnswerRequestSchema,
    execute: input => answerKnowledge(caller, knowledgeAnswerRequestSchema.parse(input), destination) });
  if (visible.objectKnowledge) capabilities.push({ name: "inspect_knowledge_health", title: "Inspect readable knowledge health, conflicts and missing evidence",
    input: z.object({ space_id: id }).strict(), execute: input => readKnowledgeHealth(caller, input.space_id, destination) });
  if (visible.passage) capabilities.push({ name: "get_passage", title: "Get a current passage with neighboring context and source location", input: z.object({ id }), execute: async input => {
    const [passage] = await queryKnowledge(caller, "passage", eq("id", input.id));
    if (!passage) throw new HttpError(404, "Knowledge unavailable");
    const [document] = await queryKnowledge(caller, "document", eq("id", passage.document_id));
    if (!document || document.state !== "active" || document.current_version_id !== passage.version_id
      || Number(document.current_parse_revision) !== Number(passage.parse_revision))
      throw new HttpError(404, "Current passage unavailable");
    const current: Array<{ id: string }> = await epistemePost(caller, "revalidate", {
      space_id: passage.space_id, passage_ids: [passage.id],
    });
    if (!current.some(row => row.id === passage.id)) throw new HttpError(404, "Current passage unavailable");
    const all = await queryKnowledge(caller, "passage", eq("version_id", passage.version_id));
    const revisionRows = all.filter(row => Number(row.parse_revision) === Number(passage.parse_revision));
    const ordinal = Number(passage.ordinal);
    const previous = revisionRows.find(row => Number(row.ordinal) === ordinal - 1);
    const next = revisionRows.find(row => Number(row.ordinal) === ordinal + 1);
    const contextIds = [previous?.id, next?.id].filter((value): value is string => typeof value === "string");
    const readable: Array<{ id: string }> = contextIds.length ? await epistemePost(caller, "revalidate", {
      space_id: passage.space_id, passage_ids: contextIds,
    }) : [];
    const readableIds = new Set(readable.map(row => row.id));
    if (destination === "external") await epistemePost(caller, "egress", { document_id: document.id, destination: "external" });
    return { passage, document: { id: document.id, title: document.title }, context: {
      previous: previous && readableIds.has(String(previous.id)) ? previous : null,
      next: next && readableIds.has(String(next.id)) ? next : null,
    } };
  } });
  if (visible.document) capabilities.push({ name: "get_document", title: "Get document and its current passage directory", input: z.object({ id }), execute: async input => {
    const [document] = await queryKnowledge(caller, "document", eq("id", input.id));
    if (!document) throw new HttpError(404, "Knowledge unavailable");
    const versionId = String(document.current_version_id ?? "");
    const version = versionId ? (await queryKnowledge(caller, "version", eq("id", versionId)))[0] : undefined;
    let passages: Row[] = [];
    if (version && version.document_id === document.id) {
      passages = await queryKnowledge(caller, "passage", eq("version_id", versionId));
      passages = passages.filter(passage => Number(passage.parse_revision) === Number(document.current_parse_revision));
    }
    if (destination === "external") {
      await epistemePost(caller, "egress", { document_id: document.id, destination: "external" });
    }
    return { document, version: version && version.document_id === document.id ? version : null,
      passages };
  } });
  if (visible.objectKnowledge) capabilities.push({ name: "get_object_knowledge", title: "Get object knowledge",
    input: z.object({ space_id: id, class_name: id, object_id: id }), execute: async input => {
      const result = await epistemePost(caller, "object-knowledge", input);
      await exportRows(result.passages);
      return result;
    } });
  if (visible.term) capabilities.push({ name: "resolve_term", title: "Resolve term", input: z.object({ space_id: id, term: id }), execute: async input => {
    if (destination === "external") await epistemePost(caller, "space-egress", { space_id: input.space_id });
    return queryKnowledge(caller, "term", { operator: "logic", and: [eq("space_id", input.space_id), eq("text", input.term)] });
  } });
  if (actions.register && actions["submit-parsed"] && actions["submit-extracted"] && actions.index && actions.publish)
    capabilities.push({ name: "ingest_document", title: "Ingest document", input: epistemeIngestSchema,
      execute: async ({ filename, bytes, idempotency_key, ...metadata }) => uploadKnowledge(caller, Buffer.from(bytes, "base64"), filename, metadata, idempotency_key) });
  if (actions.feedback) capabilities.push({ name: "submit_feedback", title: "Submit feedback", input: z.object({
    space_id: id, passage_id: id, helpful: z.boolean(), comment: z.string().max(4000).default(""), idempotency_key: id,
  }), execute: input => knowledgeAction(caller, "feedback", { space_id: input.space_id, passage_id: input.passage_id, helpful: String(input.helpful), comment: input.comment }, input.idempotency_key) });
  return capabilities;
}
