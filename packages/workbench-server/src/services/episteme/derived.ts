import { randomUUID } from "node:crypto";
import { knowledgeAnswerRequestSchema, knowledgeAnswerSchema, knowledgeRetrievalSchema, type KnowledgeRetrieval } from "@ontomato/contracts/episteme";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { z } from "zod";
import { evidenceOutcome, retrievalMetrics } from "./retrieval-metrics";
import { answerKnowledge } from "./answer";
import { sourcePassageIds } from "./governance";
import { epistemeError } from "./errors";
import { HttpError } from "../../utils/errors";
import { knowledgeAction, queryKnowledge, type EpistemeCaller } from "./service";

const eq = (field: string, value: string) => ({ field, operator: "=", value });

export async function evaluateKnowledge(caller: EpistemeCaller, space: string, id: string, signal?: AbortSignal, retrieval?: KnowledgeRetrieval) {
  const [evaluation] = await queryKnowledge(caller, "evaluation", eq("id", id));
  if (evaluation?.space_id !== space) throw new HttpError(404, "Evaluation is unavailable");
  const input = knowledgeAnswerRequestSchema.parse({ space_id: space, query: evaluation.question, route: "narrative", retrieval: retrieval ?? knowledgeRetrievalSchema.parse({}) });
  const options = z.object({ defaultModel: z.string().nullable(), embeddingModel: z.string().nullable(), defaultReasoningLevel: z.string().optional() })
    .parse(await new RuntimeClient(caller.domainId, undefined, caller.userId).request("/v1/models/options"));
  const started = performance.now();
  const answer = await answerKnowledge(caller, input, "ui", signal, false);
  const expected = sourcePassageIds(evaluation);
  const actual = [...new Set(answer.sentences.flatMap(sentence => sentence.citations.map(item => item.id)))];
  const hits = expected.filter(id => actual.includes(id));
  const snapshots = JSON.parse(String(evaluation.sources_json ?? "[]")) as { alternative_group?: string }[];
  const mode = snapshots.length && snapshots.every(source => source.alternative_group === "equivalent") ? "any" : "all";
  const outcome = evidenceOutcome(expected, answer.retrievedPassageIds ?? [], actual, answer.status, mode);
  const state = outcome.passed ? "passed" : "failed";
  const ids = [...new Set([...expected, ...actual, ...(answer.contextPassageIds ?? []), ...(answer.retrievedPassageIds ?? [])])].slice(0, 100);
  const sources = ids.length ? await queryKnowledge(caller, "passage", { field: "id", operator: "in", value: ids }) : [];
  const versionIds = [...new Set(sources.map(row => row.version_id))];
  const versions = versionIds.length ? await queryKnowledge(caller, "version", { field: "id", operator: "in", value: versionIds }) : [];
  return knowledgeAction(caller, "save-evaluation-run", {
    space_id: space, evaluation_id: id, passage_ids: ids, state,
    result: { expected, actual, hits, ...outcome, latencyMs: Math.round(performance.now() - started), status: answer.status, retrieved: answer.retrievedPassageIds,
      metrics: retrievalMetrics(expected, answer.retrievedPassageIds ?? [], actual, answer.status) },
    configuration: { answerPolicy: "cited-sentences/v1", models: options, retrieval: input.retrieval, retrievalMode: answer.effectiveRetrievalMode, route: input.route, versionScope: input.version_scope,
      sources: versions.map(version => ({ id: version.id, parser: version.parser_version, revision: version.parse_revision })) },
  }, randomUUID());
}

export async function generateKnowledgeArticle(caller: EpistemeCaller, input: {
  space_id: string; title: string; query: string; object?: { class_name: string; object_id: string };
}, signal?: AbortSignal) {
  const answer = await answerKnowledge(caller,
    knowledgeAnswerRequestSchema.parse({ space_id: input.space_id, query: input.query, object: input.object, route: "narrative" }),
    "ui", signal, false);
  if (!answer.sentences.length) throw epistemeError(422, "KNOWLEDGE_NO_EVIDENCE", caller.credentials.locale);
  return knowledgeAction(caller, "save-article", {
    space_id: input.space_id, title: input.title, text: answer.sentences.map(row => row.text).join("\n"), context: { sentences: answer.sentences, query: input.query },
    subject_class: input.object?.class_name, subject_id: input.object?.object_id,
    passage_ids: answer.contextPassageIds,
  }, randomUUID());
}

export async function editKnowledgeArticle(caller: EpistemeCaller, space: string, id: string, title: string, sentences: string[]) {
  const [article] = await queryKnowledge(caller, "article", eq("id", id));
  if (article?.space_id !== space) throw new HttpError(404, "Article is unavailable");
  const context = JSON.parse(String(article.context_json));
  const current = knowledgeAnswerSchema.shape.sentences.parse(context.sentences);
  if (current.length !== sentences.length || article.state !== "current")
    throw new HttpError(409, "The article sources changed. Regenerate the article before editing.");
  const revised = current.map((row, index) => ({ ...row, text: sentences[index] }));
  return knowledgeAction(caller, "save-article", {
    id, space_id: space, title, text: sentences.join("\n"), context: { ...context, sentences: revised },
    passage_ids: sourcePassageIds(article), human_edited: true,
    subject_class: article.subject_class, subject_id: article.subject_id,
    expected_context: article.context_json,
  }, randomUUID());
}
