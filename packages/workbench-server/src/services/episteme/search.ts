import {
  knowledgeSearchRequestSchema,
  type AuthorizedKnowledgePassage,
  type KnowledgeCaller,
  type KnowledgeIndexHit,
  type KnowledgeSearchHit,
  type KnowledgeSearchRequest,
} from "@ontomato/contracts/episteme";

/** A scope is resolved by the fact owner under this caller, never supplied by the index or client. */
export interface KnowledgeSearchScope {
  handle: string;
  empty: boolean;
}

export interface KnowledgeSearchPorts {
  authorizeScope(caller: KnowledgeCaller, request: KnowledgeSearchRequest): Promise<KnowledgeSearchScope>;
  recall(channel: "keyword" | "vector", caller: KnowledgeCaller, request: KnowledgeSearchRequest,
    scope: KnowledgeSearchScope, candidateLimit: number): Promise<KnowledgeIndexHit[]>;
  /** Rechecks scope, visibility, and lifecycle against authoritative facts on every call. */
  readAuthorized(caller: KnowledgeCaller, request: KnowledgeSearchRequest, scope: KnowledgeSearchScope,
    passageIds: string[]): Promise<AuthorizedKnowledgePassage[]>;
  /** Includes model egress authorization. It only receives already authorized, current passages. */
  rerank?(caller: KnowledgeCaller, query: string, hits: KnowledgeSearchHit[]): Promise<string[]>;
}

/** Index scores are not comparable across channels; fuse ranks and count each ID once per channel. */
export function fuseKnowledgeRanks(channels: readonly (readonly KnowledgeIndexHit[])[]): Map<string, number> {
  const scores = new Map<string, number>();
  for (const channel of channels) {
    const seen = new Set<string>();
    let rank = 0;
    for (const hit of channel) {
      if (seen.has(hit.passageId)) continue;
      seen.add(hit.passageId);
      rank++;
      scores.set(hit.passageId, (scores.get(hit.passageId) ?? 0) + 1 / (60 + rank));
    }
  }
  return scores;
}

export async function searchKnowledge(caller: KnowledgeCaller, input: unknown, ports: KnowledgeSearchPorts): Promise<KnowledgeSearchHit[]> {
  const request = knowledgeSearchRequestSchema.parse(input);
  if (!caller.domainId || !caller.principalId) throw new Error("KNOWLEDGE_CALLER_REQUIRED");
  if (request.scope?.kind === "object" && request.scope.object.domainId !== caller.domainId) {
    throw new Error("KNOWLEDGE_SCOPE_DOMAIN_MISMATCH");
  }
  const scope = await ports.authorizeScope(caller, request);
  if (scope.empty) return [];
  if (!scope.handle) throw new Error("KNOWLEDGE_SCOPE_REQUIRED");
  const channels: ("keyword" | "vector")[] = request.mode === "hybrid" ? ["keyword", "vector"] : [request.mode];
  const candidateLimit = Math.min(250, request.limit * 5);
  const recalled = await Promise.all(channels.map(async channel =>
    (await ports.recall(channel, caller, request, scope, candidateLimit)).slice(0, candidateLimit)));
  const scores = fuseKnowledgeRanks(recalled);
  const ids = [...scores.keys()].sort((a, b) => scores.get(b)! - scores.get(a)! || (a < b ? -1 : a > b ? 1 : 0));
  if (!ids.length) return [];

  function current(rows: AuthorizedKnowledgePassage[], allowed: Set<string>): Map<string, KnowledgeSearchHit> {
    const hits = new Map<string, KnowledgeSearchHit>();
    for (const row of rows) {
      const passage = row.passage;
      if (allowed.has(passage.id) && passage.domainId === caller.domainId && passage.spaceId === request.spaceId
        && row.documentState === "active" && row.currentVersionId === passage.versionId
        && row.currentParseRevision === passage.parseRevision) {
        hits.set(passage.id, { passage, score: scores.get(passage.id)! });
      }
    }
    return hits;
  }
  const authorized = current(await ports.readAuthorized(caller, request, scope, ids), new Set(ids));
  let ordered = ids.filter(id => authorized.has(id));
  if (ports.rerank && ordered.length) {
    const ranked = await ports.rerank(caller, request.query, ordered.map(id => authorized.get(id)!));
    // A model cannot introduce IDs or duplicate passages into the result.
    ordered = [...new Set(ranked.filter(id => authorized.has(id)))];
  }
  if (!ordered.length) return [];
  // A version can be superseded, or permission revoked, while an external reranker runs.
  const refreshed = current(await ports.readAuthorized(caller, request, scope, ordered), new Set(ordered));
  return ordered.filter(id => refreshed.has(id)).slice(0, request.limit).map(id => refreshed.get(id)!);
}
