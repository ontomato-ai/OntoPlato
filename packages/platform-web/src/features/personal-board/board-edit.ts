import type { AgentHostMessage, BoardEditTargetRef } from "@ontomato/contracts/agent-host";
import {
  personalBoardSavePanelInputSchema,
  type PersonalBoardSavePanelInput,
  type PersonalBoardSummary,
} from "@ontomato/contracts/platform-home";
import type { PersonalBoardSource } from "./api";

/**
 * Editing a personal board with an agent, as the signed-in host sees it:
 *
 * 1. The reader explicitly asks for it: **Edit with an agent** on one of their own personal board tabs opens the
 *    workbench conversation at `?editBoard=<panelId>`. The host checks that tab against the reader's boards and binds
 *    that one board as the edit target of the conversation's next message. An ordinary message never carries a board,
 *    whatever page is beside it.
 * 2. Only that bound message sends `boardEditTarget: { panelId, expectedRevision }` to the host; the server verifies
 *    ownership and revision, attaches the authoritative source file (`personal-board-<panelId>-r<revision>.source.json`)
 *    into the session's inputs, persists the server-verified `boardEditTarget` on the user message, and starts an
 *    independent run for it. The agent's own run never reads or saves a personal board.
 * 3. The agent edits it in its workspace, runs `panel check`, and writes the candidate as `outputs/…/<name>.board.json`:
 *    exactly the input of `personalBoards.savePanel`, with the revision it started from.
 * 4. The reader opens that result, which is checked against the server-verified target its own run holds, previews it
 *    and what changes, and only their confirmation saves it through the registered operation. Until then the candidate
 *    is a draft in the conversation and nothing is saved.
 */

/** The file name ending of a candidate board an agent turn produced. */
export const BOARD_CANDIDATE_SUFFIX = ".board.json";
/** The `kind` written into the source file a turn receives, so the agent can tell what it is. */
export const BOARD_SOURCE_KIND = "ontoplato.personal-board-source";
/** The workbench conversation address parameter carrying an explicit "Edit with an agent" request. */
export const BOARD_EDIT_QUERY = "editBoard";
/** The opening sentence the request puts in the composer for the reader to review (never sent by itself). */
export const BOARD_EDIT_PREFILL_QUERY = "editBoardPrefill";

export function isBoardCandidatePath(path: string): boolean {
  return path.endsWith(BOARD_CANDIDATE_SUFFIX);
}

/** One path segment naming the source file a turn receives. */
export function boardSourceFileName(panelId: string, revision: number): string {
  return `personal-board-${panelId.replace(/[^A-Za-z0-9_-]/g, "_")}-r${revision}.source.json`;
}

/** The board a conversation was explicitly given to edit, and the revision of the source it was given. */
export interface BoardEditTarget {
  panelId: string;
  name: string;
  expectedRevision: number;
}

/** Why an explicit edit request cannot bind the board it names. */
export type BoardEditRefusal = "not-your-board" | "not-editable";

/**
 * Checks an explicit edit request against the reader's own boards: only an available personal board they may edit can
 * be handed to an agent. The name and revision are the server's, never the request's.
 */
export function boardEditTargetOf(boards: readonly PersonalBoardSummary[], panelId: string):
  | { ok: true; target: BoardEditTarget }
  | { ok: false; reason: BoardEditRefusal } {
  const board = boards.find((item) => item.panelId === panelId);
  if (!board || !board.available) return { ok: false, reason: "not-your-board" };
  if (!board.editable || board.scope !== "personal") return { ok: false, reason: "not-editable" };
  return { ok: true, target: { panelId: board.panelId, name: board.name, expectedRevision: board.revision } };
}

/** The conversation (and the run in it) a candidate came from. */
export interface BoardCandidateOrigin {
  sessionId: string;
  runId: string;
}

/** Reads the single server-verified edit target recorded on `origin.runId`, or null when the run holds none. */
export type ReadRunBoardEditTarget = (origin: BoardCandidateOrigin) => Promise<BoardEditTarget | null>;

const runKey = (sessionId: string, runId: string) => `${sessionId}\n${runId}`;

/**
 * Extracts the single server-verified `boardEditTarget` recorded on `runId`'s user messages.
 * User-uploaded attachment files never authorize a board edit; if the run carries zero or more
 * than one distinct `boardEditTarget`, fails closed by returning `null`.
 */
export function runBoardEditTarget(
  runId: string,
  messages: readonly AgentHostMessage[],
): BoardEditTarget | null {
  let matched: BoardEditTargetRef | null = null;
  for (const record of messages) {
    if (record.runId !== runId || record.message.role !== "user" || record.message.boardEditTarget === undefined) {
      continue;
    }
    const target = record.message.boardEditTarget;
    if (!matched) {
      matched = target;
    } else if (matched.panelId !== target.panelId || matched.expectedRevision !== target.expectedRevision) {
      return null;
    }
  }
  return matched ? { panelId: matched.panelId, name: matched.panelId, expectedRevision: matched.expectedRevision } : null;
}

/**
 * The personal board each run was explicitly given to edit, keyed strictly by `(sessionId, runId)`.
 * A candidate is reviewed against the target its own run holds: the one bound when that run's edit message
 * was sent in this page, or, after a reload, the single server-verified `boardEditTarget` recorded on that
 * run's user message. Another run in the same conversation never authorizes reading or saving a board.
 */
export function createBoardEditTargets(readRunTarget: ReadRunBoardEditTarget) {
  const bound = new Map<string, BoardEditTarget>();
  function bind(sessionId: string, runId: string, target: BoardEditTarget) {
    const key = runKey(sessionId, runId);
    if (!bound.has(key)) bound.set(key, target);
  }
  return {
    bind,
    /** The edit target `origin.runId` holds for the board `candidate` names, or null when it holds none. */
    async resolve(
      origin: BoardCandidateOrigin,
      candidate: Pick<PersonalBoardSavePanelInput, "panelId" | "expectedRevision">,
    ): Promise<BoardEditTarget | null> {
      const key = runKey(origin.sessionId, origin.runId);
      let target = bound.get(key) ?? null;
      if (!target) {
        target = await readRunTarget(origin);
        if (target) bind(origin.sessionId, origin.runId, target);
      }
      if (!target || target.panelId !== candidate.panelId) return null;
      return target;
    },
  };
}
export type BoardEditTargets = ReturnType<typeof createBoardEditTargets>;

export type BoardCandidateParse =
  | { ok: true; candidate: PersonalBoardSavePanelInput }
  | { ok: false; issues: string[] };

/** Reads a candidate file; anything that is not exactly a `personalBoards.savePanel` input is refused with its issues. */
export function parseBoardCandidate(text: string): BoardCandidateParse {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch (error) {
    return { ok: false, issues: [error instanceof Error ? error.message : String(error)] };
  }
  const parsed = personalBoardSavePanelInputSchema.safeParse(raw);
  if (parsed.success) return { ok: true, candidate: parsed.data };
  return {
    ok: false,
    issues: parsed.error.issues.slice(0, 8).map((issue) => `${issue.path.join(".") || "(root)"}: ${issue.message}`),
  };
}

export interface BoardChange {
  addedMembers: string[];
  removedMembers: string[];
  changedMembers: string[];
  layoutChanged: boolean;
  scriptChanged: boolean;
  styleChanged: boolean;
  textChanged: boolean;
  newProjections: number;
  changedProjections: number;
}

const same = (left: unknown, right: unknown) => JSON.stringify(left ?? null) === JSON.stringify(right ?? null);

/** What saving the candidate would change on the board as it is stored now. */
export function describeBoardChange(current: Pick<PersonalBoardSource, "content" | "manifest">, candidate: PersonalBoardSavePanelInput): BoardChange {
  const before = current.manifest.members as Record<string, unknown>;
  const after = candidate.manifest.members as Record<string, unknown>;
  return {
    addedMembers: Object.keys(after).filter((key) => !Object.hasOwn(before, key)),
    removedMembers: Object.keys(before).filter((key) => !Object.hasOwn(after, key)),
    changedMembers: Object.keys(after).filter((key) => Object.hasOwn(before, key) && !same(before[key], after[key])),
    layoutChanged: current.content.html !== candidate.content.html || !same(current.manifest.state, candidate.manifest.state),
    scriptChanged: (current.content.module ?? "") !== (candidate.content.module ?? ""),
    styleChanged: (current.content.style ?? "") !== (candidate.content.style ?? ""),
    textChanged: !same(current.content.messages, candidate.content.messages),
    newProjections: candidate.projections.filter((projection) => projection.expectedRevision === 0).length,
    changedProjections: candidate.projections.filter((projection) => projection.expectedRevision > 0).length,
  };
}

export type BoardPreviewStatus = "new" | "changed" | "same";
export interface BoardPreviewCard {
  key: string;
  title: string;
  /** The component the card shows, by its catalogue name. */
  type: string;
  status: BoardPreviewStatus;
  colSpan: number;
  rowSpan: number;
}
export type BoardCandidatePreview =
  | { kind: "grid"; columns: number; groups: { id: string; title: string; cards: BoardPreviewCard[] }[]; cards: BoardPreviewCard[] }
  | { kind: "parts"; cards: BoardPreviewCard[] };

const GRID_COMPONENTS = new Set(["@ontomato/sdk:GroupedGrid", "GroupedGrid"]);
const PREVIEW_MAX_ROWS = 6;

type ProjectionDefinition = PersonalBoardSavePanelInput["projections"][number]["definition"];
type PreviewMember = { target?: unknown; component?: unknown; name?: unknown };

const record = (value: unknown): Record<string, unknown> | null =>
  value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : null;
const text = (value: unknown): string | null => (typeof value === "string" && value.trim() ? value : null);
const span = (value: unknown, max: number, fallback: number) =>
  typeof value === "number" && Number.isFinite(value) ? Math.max(1, Math.min(max, Math.floor(value))) : fallback;
const componentName = (id: string) => id.replace(/^@ontomato\/sdk:/u, "");

/**
 * The still layout of a candidate, for the reader to look at before saving: a standard board's grid groups and cards, or
 * a custom board's parts in order. It is computed from the candidate's declaration alone — the stored board only supplies
 * the projections the candidate keeps unchanged — and reads nothing.
 */
export function boardCandidatePreview(
  current: Pick<PersonalBoardSource, "projections">,
  candidate: PersonalBoardSavePanelInput,
  change: Pick<BoardChange, "addedMembers" | "changedMembers">,
): BoardCandidatePreview {
  const definitions = new Map<string, ProjectionDefinition>(current.projections.map((item) => [item.id, item.definition]));
  const candidateRevisions = new Map<string, number>();
  for (const item of candidate.projections) {
    definitions.set(item.id, item.definition);
    candidateRevisions.set(item.id, item.expectedRevision);
  }
  const members = candidate.manifest.members as Record<string, PreviewMember>;
  const projectionOf = (slot: string) => {
    const target = record(members[slot]?.target);
    return text(target?.projectionId);
  };
  const statusOf = (slot: string): BoardPreviewStatus => {
    const projectionId = projectionOf(slot);
    const revision = projectionId ? candidateRevisions.get(projectionId) : undefined;
    if (change.addedMembers.includes(slot) || revision === 0) return "new";
    if (change.changedMembers.includes(slot) || (revision !== undefined && revision > 0)) return "changed";
    return "same";
  };
  const describe = (slot: string, title: string | null, colSpan: number, rowSpan: number): BoardPreviewCard => {
    const member = members[slot];
    const projectionId = projectionOf(slot);
    const definition = projectionId ? definitions.get(projectionId) : undefined;
    const target = record(member?.target);
    const type = definition
      ? componentName(definition.componentId)
      : text(member?.component) ?? (text(target?.panelId) ? "Panel" : text(target?.fromState) ? "Placement" : "—");
    return {
      key: slot,
      title: title ?? text(definition?.name) ?? text(member?.name) ?? slot,
      type,
      status: statusOf(slot),
      colSpan,
      rowSpan,
    };
  };

  const gridSlot = Object.keys(members).find((slot) => {
    const projectionId = projectionOf(slot);
    const definition = projectionId ? definitions.get(projectionId) : undefined;
    return Boolean(definition && GRID_COMPONENTS.has(definition.componentId)
      && Array.isArray(record(definition.config)?.groups) && Array.isArray(record(definition.config)?.items));
  });
  if (gridSlot) {
    const config = record(definitions.get(projectionOf(gridSlot)!)!.config)!;
    const columns = span(config.columns, 24, 12);
    const items = (config.items as unknown[]).map(record).filter((item): item is Record<string, unknown> => Boolean(item && text(item.id)));
    const groups = (config.groups as unknown[]).map(record).filter((group): group is Record<string, unknown> => Boolean(group && text(group.id)))
      .map((group) => ({
        id: group.id as string,
        title: typeof group.title === "string" ? group.title : "",
        cards: items.filter((item) => item.groupId === group.id)
          .map((item) => describe(item.id as string, text(item.title), span(item.colSpan, columns, columns), span(item.rowSpan, PREVIEW_MAX_ROWS, 2))),
      }));
    return { kind: "grid", columns, groups, cards: groups.flatMap((group) => group.cards) };
  }
  return { kind: "parts", cards: Object.keys(members).map((slot) => describe(slot, null, 1, 1)) };
}
