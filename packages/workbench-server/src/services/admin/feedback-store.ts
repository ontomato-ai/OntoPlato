import type {
  FeedbackFilters,
  FeedbackRecord,
  FeedbackSourceType,
  FeedbackRating,
  FeedbackPage,
} from "@ontomato/contracts/feedback";
import type { RuntimeRunMessages } from "@ontomato/contracts/agent-runtime";
import {
  getPostgresPool,
  qualifiedTable as table,
} from "../../infrastructure/postgres";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { messageText, questionText } from "../../platform/agent-runtime/runtime";
import { tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { assistantStore } from "../assistant/store";
import { readPrincipalDirectory } from "../identity/principal-directory";

export interface ListFeedbackOptions {
  domainId?: string;
  userId?: string;
  sourceType?: FeedbackSourceType;
  rating?: FeedbackRating;
  threadId?: string;
  taskId?: string;
  targetIds?: string[];
  feedbackId?: string;
  keyword?: string;
  limit?: number;
  offset?: number;
  /** Every record of the filter, unpaged: the export reads the whole set rather than a page of it. */
  all?: boolean;
  /** The request's language for the record labels and the filter choices. */
  locale?: string;
  viewer: AssistantCredentials;
}

/** The feedback owner's own row facts before the runtime messages and member names are joined. */
export interface FeedbackRow {
  id: string;
  domainId: string;
  sourceType: FeedbackSourceType;
  targetId: string;
  threadId?: string;
  runId: string;
  rating: FeedbackRating;
  userId: string;
  feedbackText?: string;
  turnKey: string;
  updatedAt: number;
}

export interface FeedbackRowPage {
  rows: FeedbackRow[];
  total: number;
  limit: number;
  offset: number;
  filters: FeedbackFilters;
}

type RuntimeMessages = RuntimeRunMessages[number]["messages"];
export type FeedbackRunMessageMap = ReadonlyMap<string, RuntimeMessages>;

/**
 * The turn the feedback belongs to: the target when it is a turn, or one built from the conversation and its turn
 * number. The admin page used to derive this itself; the owner now answers it.
 */
export function feedbackTurnKey(input: {
  targetId?: string | null;
  threadId?: string | null;
  requestSeq?: number | null;
}): string {
  if (input.targetId?.startsWith("turn.")) return input.targetId;
  if (input.threadId && Number.isInteger(input.requestSeq))
    return `turn.${input.threadId}.${input.requestSeq}`;
  return "";
}

const FEEDBACK_FROM = () =>
  `FROM ${table("assistant_feedback")} f JOIN ${table("assistant_sessions")} s ON s.id=f.session_id JOIN ${table("assistant_turns")} t ON t.id=f.run_id`;
// A keyword ($5) matches the feedback text here, or the facts its owners matched: members ($10), runs whose question
// matched ($11) and matched answer messages ($12). Regular agent IDs ($13) distinguish QA vs analysis_task feedback.
const FEEDBACK_WHERE =
  `WHERE s.domain_id=$1 AND ($2::text IS NULL OR s.owner_id=$2) AND ($3::text IS NULL OR f.rating=$3) AND ($4::uuid IS NULL OR f.session_id=$4) AND ($5::text IS NULL OR f.text ILIKE '%'||$5||'%' OR s.owner_id=ANY($10::text[]) OR f.run_id=ANY($11::uuid[]) OR f.target_id=ANY($12::uuid[])) AND ($6::text IS NULL OR CASE WHEN s.agent_id=ANY($13::uuid[]) THEN 'qa' ELSE 'analysis_task' END=$6) AND ($7::uuid[] IS NULL OR f.target_id=ANY($7)) AND ($8::uuid IS NULL OR f.run_id=$8) AND ($9::uuid IS NULL OR f.id=$9)`;

/** The most members the member directory answers for one search. */
const MEMBER_SEARCH_LIMIT = 100;

type FeedbackFilterOptions = Pick<
  ListFeedbackOptions,
  "domainId" | "userId" | "rating" | "threadId" | "keyword" | "sourceType" | "targetIds" | "taskId" | "feedbackId" | "viewer"
>;
type WhereParameter = string | number | string[] | null;

interface KeywordMatches {
  memberIds: string[];
  questionRunIds: string[];
  answerIds: string[];
}

function whereParams(
  o: FeedbackFilterOptions,
  regularAgentIds: string[],
  keyword: string | null,
  matches?: KeywordMatches,
): WhereParameter[] {
  return [
    o.domainId ?? null,
    o.userId ?? null,
    o.rating ?? null,
    o.threadId ?? null,
    keyword,
    o.sourceType ?? null,
    o.targetIds ?? null,
    o.taskId ?? null,
    o.feedbackId ?? null,
    matches?.memberIds ?? null,
    matches?.questionRunIds ?? null,
    matches?.answerIds ?? null,
    regularAgentIds,
  ];
}

async function resolveRegularAgentIds(domainId: string | undefined): Promise<string[]> {
  if (!domainId) return [];
  const agents = await assistantStore.channelAgents(domainId);
  return agents.filter(agent => agent.kind === "regular").map(agent => agent.id);
}

/**
 * The one filter of the list, the counts and the export. A keyword is matched by each fact's owner: the member
 * directory matches member names, and the agent runtime matches the question (a run's first user message) and the
 * rated answer within the runs the other filters leave.
 */
async function filterParams(o: FeedbackFilterOptions, regularAgentIds: string[]): Promise<WhereParameter[]> {
  const keyword = o.keyword?.trim() || null;
  const others = whereParams(o, regularAgentIds, null);
  if (!keyword) return others;
  const [members, candidates] = await Promise.all([
    readPrincipalDirectory(o.viewer, { kind: "member", keyword, limit: MEMBER_SEARCH_LIMIT }),
    getPostgresPool().query<{ run_id: string }>(`SELECT DISTINCT f.run_id ${FEEDBACK_FROM()} ${FEEDBACK_WHERE}`, others),
  ]);
  const runIds = candidates.rows.map((row) => row.run_id);
  const messages = runIds.length
    ? await new RuntimeClient(o.domainId).searchRunMessages(runIds, keyword)
    : { firstUserMessageRunIds: [], messageIds: [] };
  return whereParams(o, regularAgentIds, keyword, {
    memberIds: members.options.map(({ id }) => id),
    questionRunIds: messages.firstUserMessageRunIds,
    answerIds: messages.messageIds,
  });
}

/** Select the owner's feedback rows; a keyword is first matched at the owners of the names and messages. */
export async function selectFeedbackRows(
  o: ListFeedbackOptions,
): Promise<FeedbackRowPage> {
  const limit = Math.min(500, Math.max(1, o.limit ?? 20)),
    offset = Math.max(0, o.offset ?? 0);
  const regularAgentIds = await resolveRegularAgentIds(o.domainId);
  const regularIdSet = new Set(regularAgentIds);
  const params = await filterParams(o, regularAgentIds);
  let paging = "";
  if (!o.all) {
    params.push(limit, offset);
    paging = " LIMIT $14 OFFSET $15";
  }
  const result = await getPostgresPool().query(
    `SELECT f.*,s.owner_id,s.domain_id,s.agent_id,t.request_seq,count(*) OVER() AS total ${FEEDBACK_FROM()} ${FEEDBACK_WHERE} ORDER BY f.updated_at DESC,f.id DESC${paging}`,
    params,
  );
  const rows = result.rows.map((row): FeedbackRow => {
    const sourceType = regularIdSet.has(row.agent_id) ? "qa" : "analysis_task";
    return {
      id: row.id,
      domainId: row.domain_id,
      sourceType,
      targetId: row.target_id,
      threadId: row.session_id,
      runId: row.run_id,
      rating: row.rating as FeedbackRating,
      userId: row.owner_id,
      feedbackText: row.text,
      turnKey: feedbackTurnKey({
        targetId: row.target_id,
        threadId: row.session_id,
        requestSeq: row.request_seq,
      }),
      updatedAt: new Date(row.updated_at).getTime(),
    };
  });
  return {
    rows,
    total: Number(result.rows[0]?.total ?? 0),
    limit,
    offset,
    filters: feedbackFilters(o.locale),
  };
}

const runKey = (domainId: string, runId: string) => `${domainId}/${runId}`;

/** Read every distinct run's settled messages once per domain; an empty selection makes no runtime call. */
export async function readFeedbackRunMessages(rows: readonly FeedbackRow[]): Promise<FeedbackRunMessageMap> {
  const runIdsByDomain = new Map<string, Set<string>>();
  for (const row of rows) {
    const ids = runIdsByDomain.get(row.domainId) ?? new Set<string>();
    ids.add(row.runId);
    runIdsByDomain.set(row.domainId, ids);
  }
  const messages = new Map<string, RuntimeMessages>();
  for (const [domainId, runIds] of runIdsByDomain) {
    const runs = await new RuntimeClient(domainId).runMessages([...runIds]);
    for (const run of runs) messages.set(runKey(domainId, run.runId), run.messages);
  }
  return messages;
}

export function feedbackUserIds(rows: readonly FeedbackRow[]): string[] {
  return [...new Set(rows.map(row => row.userId))];
}

function completeFeedbackRecordRows(
  rows: readonly FeedbackRow[],
  facts: { runMessages: FeedbackRunMessageMap; userNames: ReadonlyMap<string, string> },
  locale?: string,
): FeedbackRecord[] {
  return rows.map((row): FeedbackRecord => {
    const messages = facts.runMessages.get(runKey(row.domainId, row.runId))!;
    const target = messages.find((m) => m.id === row.targetId);
    const userName = facts.userNames.get(row.userId);
    return {
      id: row.id,
      sourceType: row.sourceType,
      sourceTypeLabel: tForLocale(locale, `api.feedback.sources.${row.sourceType}`),
      targetId: row.targetId,
      threadId: row.threadId,
      taskId: row.runId,
      rating: row.rating,
      ratingLabel: tForLocale(locale, `api.feedback.ratings.${row.rating}`),
      userId: row.userId,
      ...(userName ? { userName } : {}),
      userInput: questionText(messages),
      assistantOutput: target ? messageText(target.message) : undefined,
      feedbackText: row.feedbackText,
      turnKey: row.turnKey,
      updatedAt: row.updatedAt,
    };
  });
}

/** Join the owner's rows with runtime message facts and member names, preserving the owner's row order. */
export function completeFeedbackRows(
  page: FeedbackRowPage,
  facts: { runMessages: FeedbackRunMessageMap; userNames: ReadonlyMap<string, string> },
  locale?: string,
): FeedbackPage {
  return {
    records: completeFeedbackRecordRows(page.rows, facts, locale),
    total: page.total,
    limit: page.limit,
    offset: page.offset,
    filters: page.filters,
  };
}

/** Administration is a projection of assistant feedback, never a second write owner. */
export async function listFeedback(
  o: ListFeedbackOptions,
): Promise<FeedbackPage> {
  const selected = await selectFeedbackRows(o);
  const userNames = new Map<string, string>();
  if (selected.rows.length > 0) {
    const names = await readPrincipalDirectory(o.viewer, { kind: "member", ids: feedbackUserIds(selected.rows) });
    for (const { id, name } of names.options) userNames.set(id, name);
  }
  if (!o.all) {
    const runMessages = await readFeedbackRunMessages(selected.rows);
    return completeFeedbackRows(selected, { runMessages, userNames }, o.locale);
  }
  const records: FeedbackRecord[] = [];
  for (let offset = 0; offset < selected.rows.length; offset += 500) {
    const rows = selected.rows.slice(offset, offset + 500);
    const runMessages = await readFeedbackRunMessages(rows);
    records.push(...completeFeedbackRecordRows(rows, { runMessages, userNames }, o.locale));
  }
  return {
    records,
    total: selected.total,
    limit: selected.limit,
    offset: selected.offset,
    filters: selected.filters,
  };
}

/** Counts feedback rows grouped by one filter dimension while applying search and the other filter. */
export async function countFeedback(o: {
  domainId: string;
  by: "sourceType" | "rating";
  sourceType?: FeedbackSourceType;
  rating?: FeedbackRating;
  keyword?: string;
  viewer: AssistantCredentials;
}): Promise<Record<string, number>> {
  const regularAgentIds = await resolveRegularAgentIds(o.domainId);
  const column =
    o.by === "sourceType"
      ? "CASE WHEN s.agent_id=ANY($13::uuid[]) THEN 'qa' ELSE 'analysis_task' END"
      : "f.rating";
  const params = await filterParams({
    domainId: o.domainId,
    keyword: o.keyword,
    sourceType: o.by === "sourceType" ? undefined : o.sourceType,
    rating: o.by === "rating" ? undefined : o.rating,
    viewer: o.viewer,
  }, regularAgentIds);
  const result = await getPostgresPool().query<{ key: string; count: string }>(
    `SELECT ${column} AS key, count(*)::text AS count ${FEEDBACK_FROM()} ${FEEDBACK_WHERE} GROUP BY 1`,
    params,
  );
  return Object.fromEntries(result.rows.map((row) => [row.key, Number(row.count)]));
}

/** The names, values and display names of the two feedback filters. */
function feedbackFilters(locale: string | undefined): FeedbackFilters {
  return {
    sourceType: {
      label: tForLocale(locale, "api.feedback.filters.sourceType"),
      options: [
        { value: "qa", label: tForLocale(locale, "api.feedback.sources.qa") },
        { value: "analysis_task", label: tForLocale(locale, "api.feedback.sources.analysis_task") },
      ],
    },
    rating: {
      label: tForLocale(locale, "api.feedback.filters.rating"),
      options: [
        { value: "like", label: tForLocale(locale, "api.feedback.ratings.like") },
        { value: "dislike", label: tForLocale(locale, "api.feedback.ratings.dislike") },
      ],
    },
  };
}
