import { epistemePost, queryKnowledge, type EpistemeCaller } from "./service";
import { HttpError } from "../../utils/errors";

export type KnowledgeRow = Record<string, any>;
const parse = (value: unknown): any[] => { try { return JSON.parse(String(value ?? "[]")); } catch { return []; } };

/** Metrics are derived only from the caller's readable evidence, never raw database totals. */
export function knowledgeHealth(input: {
  documents: KnowledgeRow[]; versions: KnowledgeRow[]; passages: KnowledgeRow[];
  mentions: KnowledgeRow[]; assertions: KnowledgeRow[]; qa: KnowledgeRow[];
}, now = Date.now()) {
  const { documents, versions, passages, mentions, assertions, qa } = input;
  const docs = new Map(documents.map(row => [row.id, row]));
  const current = new Set(passages.filter(row => docs.get(row.document_id)?.current_version_id === row.version_id && (!docs.get(row.document_id)?.current_parse_revision || docs.get(row.document_id)?.current_parse_revision === row.parse_revision)).map(row => row.id));
  const active = documents.filter(row => row.state === "active");
  const expired = (row: KnowledgeRow) => [row.review_at, row.effective_to].some(value => value && Date.parse(value) <= now);
  const issues: KnowledgeRow[] = [];
  for (const row of documents) {
    if (!row.owner_id) issues.push({ kind: "unowned", documentId: row.id, title: row.title });
    if (row.state === "active" && expired(row)) issues.push({ kind: "expired", documentId: row.id, title: row.title });
    if (!mentions.some(item => item.document_id === row.id && item.state === "confirmed" && current.has(item.passage_id)))
      issues.push({ kind: "isolated", documentId: row.id, title: row.title });
  }
  const hashes = new Map<string, string>();
  for (const row of versions) {
    if (!row.file_hash || !docs.has(row.document_id)) continue;
    const prior = hashes.get(row.file_hash);
    if (prior && prior !== row.document_id) issues.push({ kind: "duplicate", documentId: row.document_id, title: docs.get(row.document_id)?.title, relatedDocumentId: prior });
    else hashes.set(row.file_hash, row.document_id);
  }
  const claims = new Map<string, KnowledgeRow[]>();
  for (const row of assertions) {
    if (row.state === "rejected") continue;
    const supportedElsewhere = assertions.some(other => other.id !== row.id && ["confirmed", "applied"].includes(other.state)
      && current.has(other.passage_id) && docs.get(other.document_id)?.state === "active"
      && !["lost", "changed"].includes(other.evidence_state) && other.subject_class === row.subject_class
      && other.subject_id === row.subject_id && other.predicate === row.predicate
      && other.value_json === row.value_json && other.object_class === row.object_class && other.object_id === row.object_id);
    if (row.state === "applied" && !supportedElsewhere && (!current.has(row.passage_id) || docs.get(row.document_id)?.state !== "active" || row.evidence_state === "lost" || row.evidence_state === "changed"))
      issues.push({ kind: "unsupported", documentId: row.document_id, assertionId: row.id, title: docs.get(row.document_id)?.title });
    if (!current.has(row.passage_id) || docs.get(row.document_id)?.state !== "active") continue;
    if (row.state === "conflict")
      issues.push({ kind: "conflict", title: `${row.subject_class} · ${row.subject_id} · ${row.predicate}`, assertionId: row.id, documentId: row.document_id });
    const key = JSON.stringify([row.subject_class, row.subject_id, row.predicate]);
    claims.set(key, [...(claims.get(key) ?? []), row]);
  }
  for (const rows of claims.values()) {
    if (new Set(rows.map(row => JSON.stringify([row.value_json, row.object_class, row.object_id]))).size > 1)
      issues.push({ kind: "conflict", title: `${rows[0].subject_class} · ${rows[0].subject_id} · ${rows[0].predicate}`, assertionIds: rows.map(row => row.id), documentId: rows[0].document_id });
  }
  const gaps = new Map<string, { question: string; count: number }>();
  for (const row of qa.filter(row => row.state === "unanswered")) {
    const key = String(row.question).trim().toLocaleLowerCase().replace(/\s+/g, " ");
    gaps.set(key, { question: row.question, count: (gaps.get(key)?.count ?? 0) + 1 });
  }
  const covered = active.filter(row => mentions.some(item => item.document_id === row.id && item.state === "confirmed" && current.has(item.passage_id))).length;
  return { issues, gaps: [...gaps.values()].sort((a, b) => b.count - a.count), metrics: {
    documents: documents.length, active: active.length, coveredDocuments: covered,
    coverage: active.length ? covered / active.length : null,
    freshness: active.length ? active.filter(row => !expired(row)).length / active.length : null,
    adoption: assertions.length ? assertions.filter(row => row.state === "applied").length / assertions.length : null,
    unanswered: qa.length ? qa.filter(row => row.state === "unanswered").length / qa.length : null,
    conflicts: issues.filter(row => row.kind === "conflict").length,
  } };
}

export async function readKnowledgeHealth(caller: EpistemeCaller, space: string, destination: "ui" | "external" = "ui") {
  if (destination === "external") await epistemePost(caller, "space-egress", { space_id: space, destination });
  const condition = { field: "space_id", operator: "=", value: space };
  const visible = await epistemePost(caller, "read-capabilities", {});
  const documents = [];
  for (const document of await queryKnowledge(caller, "document", condition)) {
    try {
      if (destination === "external") await epistemePost(caller, "egress", { document_id: document.id, destination });
      documents.push(document);
    } catch (reason) {
      if (!(reason instanceof HttpError) || ![403, 404].includes(reason.status)) throw reason;
    }
  }
  const ids = documents.map(row => row.id);
  const scope = { field: "document_id", operator: "in", value: ids };
  const [versions, passages, mentions, assertions, qa] = await Promise.all([
    ids.length ? queryKnowledge(caller, "version", scope) : [], ids.length ? queryKnowledge(caller, "passage", scope) : [],
    ids.length && visible.objectKnowledge ? queryKnowledge(caller, "mention", scope) : [],
    ids.length && visible.objectKnowledge ? queryKnowledge(caller, "assertion", scope) : [],
    destination === "ui" && visible.qa ? queryKnowledge(caller, "qa", condition) : [],
  ]);
  return knowledgeHealth({ documents, versions, passages, mentions, assertions, qa });
}

export function sourcePassageIds(record: KnowledgeRow): string[] {
  return parse(record.sources_json).map(source => String(source.passage_id));
}
