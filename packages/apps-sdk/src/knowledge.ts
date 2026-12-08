import {
  knowledgeAnswerRequestSchema, knowledgeAnswerSchema, epistemeSearchSchema, epistemeIngestSchema,
  type KnowledgeAnswer, type KnowledgeAnswerRequest, type EpistemeSearchRequest, type EpistemeIngestRequest,
} from "@ontomato/contracts/episteme";

/** Uses the application's authenticated JSON transport and the shared knowledge contract. */
export function createKnowledgeClient(request: (path: string, body: unknown, signal?: AbortSignal) => Promise<unknown>) {
  const call = (name: string, input: unknown, signal?: AbortSignal) =>
    request(`/episteme/capabilities/${name}`, input, signal);
  return {
    search: (input: EpistemeSearchRequest, signal?: AbortSignal) =>
      call("search_knowledge", epistemeSearchSchema.parse(input), signal),
    ingest: (input: EpistemeIngestRequest, signal?: AbortSignal) =>
      call("ingest_document", epistemeIngestSchema.parse(input), signal),
    passage: (id: string, signal?: AbortSignal) => call("get_passage", { id }, signal),
    document: (id: string, signal?: AbortSignal) => call("get_document", { id }, signal),
    health: (spaceId: string, signal?: AbortSignal) => call("inspect_knowledge_health", { space_id: spaceId }, signal),
    object: (input: { space_id: string; class_name: string; object_id: string }, signal?: AbortSignal) =>
      call("get_object_knowledge", input, signal),
    term: (input: { space_id: string; term: string }, signal?: AbortSignal) => call("resolve_term", input, signal),
    feedback: (input: { space_id: string; passage_id: string; helpful: boolean; comment?: string; idempotency_key: string }, signal?: AbortSignal) =>
      call("submit_feedback", input, signal),
    async ask(input: KnowledgeAnswerRequest, signal?: AbortSignal): Promise<KnowledgeAnswer> {
      return knowledgeAnswerSchema.parse(await call("ask_knowledge", knowledgeAnswerRequestSchema.parse(input), signal));
    },
  };
}
