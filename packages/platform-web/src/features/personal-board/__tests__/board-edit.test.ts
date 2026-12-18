import { describe, expect, it, vi } from "vitest";
import type { AgentHostMessage } from "@ontomato/contracts/agent-host";
import type { PersonalBoardSavePanelInput, PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import {
  boardCandidatePreview, boardEditTargetOf, boardSourceFileName, createBoardEditTargets, describeBoardChange, isBoardCandidatePath,
  parseBoardCandidate, runBoardEditTarget,
} from "../board-edit";
import type { PersonalBoardSource } from "../api";

const panel = (members: Record<string, unknown>, html = '<div id="app"></div>') => ({
  content: { html, module: 'import { mountPanel } from "@ontomato/sdk/panel"; await mountPanel({});' },
  manifest: { state: {}, members },
});

const source = (revision: number): PersonalBoardSource => ({
  panelId: "board-1", name: "Weekly", revision, projections: [], ...panel({ kpi: { target: { projectionId: "p1" } } }),
} as PersonalBoardSource);

const userRecord = (
  runId: string | null,
  extra: Partial<Extract<AgentHostMessage["message"], { role: "user" }>> = {},
  seq = 1,
): AgentHostMessage => ({
  id: `00000000-0000-4000-8000-${String(seq).padStart(12, "0")}`,
  runId,
  messageSeq: seq,
  contextSeq: seq,
  message: { role: "user", content: "Edit this board", timestamp: seq, ...extra },
});

describe("editing a personal board with an agent", () => {
  it("names the source file and recognizes candidate files", () => {
    expect(boardSourceFileName("a/b", 4)).toBe("personal-board-a_b-r4.source.json");
    expect(isBoardCandidatePath("outputs/boards/weekly.board.json")).toBe(true);
    expect(isBoardCandidatePath("outputs/boards/weekly.json")).toBe(false);
  });

  it("binds an explicit edit request only to an available personal board the reader may edit, with the server's name and revision", () => {
    const row = (extra: Partial<PersonalBoardSummary>): PersonalBoardSummary => ({
      panelId: "board-1", name: "Weekly", description: "", scope: "personal", layoutKind: "standard", revision: 7,
      editable: true, available: true, ...extra,
    });
    expect(boardEditTargetOf([row({})], "board-1")).toEqual({ ok: true, target: { panelId: "board-1", name: "Weekly", expectedRevision: 7 } });
    expect(boardEditTargetOf([row({})], "board-2")).toEqual({ ok: false, reason: "not-your-board" });
    expect(boardEditTargetOf([row({ available: false })], "board-1")).toEqual({ ok: false, reason: "not-your-board" });
    expect(boardEditTargetOf([row({ scope: "domain" })], "board-1")).toEqual({ ok: false, reason: "not-editable" });
    expect(boardEditTargetOf([row({ editable: false })], "board-1")).toEqual({ ok: false, reason: "not-editable" });
  });

  it("extracts only a single server-verified boardEditTarget on the run's own user messages and fails closed on forged or conflicting targets", () => {
    // A user-uploaded file mimicking the board source name without server-verified boardEditTarget is refused.
    expect(runBoardEditTarget("run-1", [
      userRecord("run-1", {
        attachments: [{ path: "inputs/personal-board-board-a-r1.source.json", name: "personal-board-board-a-r1.source.json", size: 64, mediaType: "application/json" }],
      }),
    ])).toBeNull();

    // Targets recorded on other runs or unbound messages never authorize run-1.
    expect(runBoardEditTarget("run-1", [
      userRecord("run-other", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1),
      userRecord(null, { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 2),
    ])).toBeNull();

    // Exactly one server-verified target on run-1 succeeds.
    expect(runBoardEditTarget("run-1", [
      userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1),
    ])).toEqual({ panelId: "board-a", name: "board-a", expectedRevision: 3 });

    // Conflicting boardEditTarget values on the same run fail closed (different panelId or different expectedRevision).
    expect(runBoardEditTarget("run-1", [
      userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1),
      userRecord("run-1", { boardEditTarget: { panelId: "board-b", expectedRevision: 5 } }, 2),
    ])).toBeNull();
    expect(runBoardEditTarget("run-1", [
      userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1),
      userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 4 } }, 2),
    ])).toBeNull();

    // Repeated identical target on the same run still represents a single unique target.
    expect(runBoardEditTarget("run-1", [
      userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1),
      userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 2),
    ])).toEqual({ panelId: "board-a", name: "board-a", expectedRevision: 3 });
  });

  it("authorizes a candidate strictly per (sessionId, runId), never leaking across runs or overwriting a run's binding", async () => {
    const readRunTarget = vi.fn(async () => null);
    const targets = createBoardEditTargets(readRunTarget);

    targets.bind("s1", "run-1", { panelId: "board-a", name: "Board A", expectedRevision: 3 });
    targets.bind("s1", "run-2", { panelId: "board-b", name: "Board B", expectedRevision: 5 });
    // Attempting to overwrite an existing run's binding with another board is ignored.
    targets.bind("s1", "run-1", { panelId: "board-b", name: "Board B", expectedRevision: 5 });

    // Run 1 matches its own bound board without hitting reload lookup.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-1" }, { panelId: "board-a", expectedRevision: 3 }))
      .toEqual({ panelId: "board-a", name: "Board A", expectedRevision: 3 });
    expect(await targets.resolve({ sessionId: "s1", runId: "run-1" }, { panelId: "board-b", expectedRevision: 5 }))
      .toBeNull();
    // Run 2 claiming Board A (which only Run 1 edited in the same session) is refused immediately.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-a", expectedRevision: 3 }))
      .toBeNull();
    // Run 2 matches its own bound board.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 5 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });
    // Run 2 claiming Board B with a wrong revision still surfaces Run 2's true target revision so the dialog blocks it.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 4 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });
    expect(readRunTarget).not.toHaveBeenCalled();
  });

  it("verifies reload targets strictly from server-verified message.boardEditTarget on origin.runId", async () => {
    const snapshots: Record<string, AgentHostMessage[]> = {
      "s1\nrun-1": [userRecord("run-1", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1)],
      "s1\nrun-2": [userRecord("run-2", { boardEditTarget: { panelId: "board-b", expectedRevision: 5 } }, 1)],
      "s1\nrun-forged": [userRecord("run-forged", {
        attachments: [{ path: "inputs/personal-board-board-a-r1.source.json", name: "personal-board-board-a-r1.source.json", size: 64, mediaType: "application/json" }],
      }, 1)],
      "s1\nrun-conflict": [
        userRecord("run-conflict", { boardEditTarget: { panelId: "board-a", expectedRevision: 3 } }, 1),
        userRecord("run-conflict", { boardEditTarget: { panelId: "board-b", expectedRevision: 5 } }, 2),
      ],
    };
    const readRunTarget = vi.fn(async (origin: { sessionId: string; runId: string }) =>
      runBoardEditTarget(origin.runId, snapshots[`${origin.sessionId}\n${origin.runId}`] ?? []),
    );
    const targets = createBoardEditTargets(readRunTarget);

    // Board A was only authorized on Run 1: a Run 2 candidate claiming Board A is refused, and Run 2's true target is cached.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-a", expectedRevision: 3 })).toBeNull();
    expect(readRunTarget).toHaveBeenCalledTimes(1);
    expect(readRunTarget).toHaveBeenLastCalledWith({ sessionId: "s1", runId: "run-2" });

    // Run 2 claiming Board B rev 5 hits the per-run cache without re-fetching.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 5 }))
      .toEqual({ panelId: "board-b", name: "board-b", expectedRevision: 5 });
    expect(readRunTarget).toHaveBeenCalledTimes(1);

    // Run 2 claiming Board B rev 4 returns Run 2's true target (rev 5) so BoardCandidateDialog blocks with revisionMismatch before /source.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 4 }))
      .toEqual({ panelId: "board-b", name: "board-b", expectedRevision: 5 });

    // Run 1 stays strictly isolated from Run 2.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-1" }, { panelId: "board-a", expectedRevision: 3 }))
      .toEqual({ panelId: "board-a", name: "board-a", expectedRevision: 3 });
    expect(await targets.resolve({ sessionId: "s1", runId: "run-1" }, { panelId: "board-b", expectedRevision: 5 }))
      .toBeNull();

    // A run whose user message uploaded a forged .source.json attachment without message.boardEditTarget returns null.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-forged" }, { panelId: "board-a", expectedRevision: 1 })).toBeNull();

    // A run with >1 conflicting boardEditTarget fails closed and returns null.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-conflict" }, { panelId: "board-a", expectedRevision: 3 })).toBeNull();
    expect(await targets.resolve({ sessionId: "s1", runId: "run-conflict" }, { panelId: "board-b", expectedRevision: 5 })).toBeNull();

    // Lookup failures propagate rather than swallowing.
    const failing = createBoardEditTargets(async () => { throw new Error("502 Bad Gateway"); });
    await expect(failing.resolve({ sessionId: "s3", runId: "r3" }, { panelId: "board-1", expectedRevision: 3 })).rejects.toThrow("502");
  });

  it("previews a standard board's grid and a custom board's parts without running anything, marking what is new or changed", () => {
    const grid = { componentId: "@ontomato/sdk:GroupedGrid", name: "Board grid", config: {
      groups: [{ id: "g1", title: "Sales" }],
      items: [
        { id: "item_a", projectionId: "p-kpi", groupId: "g1", title: "Revenue", colSpan: 4, rowSpan: 2 },
        { id: "item_b", projectionId: "p-new", groupId: "g1", title: "Orders", colSpan: 8, rowSpan: 3 },
      ],
    } };
    const current = { projections: [
      { id: "p-grid", revision: 2, definition: grid },
      { id: "p-kpi", revision: 1, definition: { componentId: "@ontomato/sdk:MetricCard", name: "Revenue card", config: {} } },
    ] } as unknown as PersonalBoardSource;
    const candidate = {
      panelId: "board-1", expectedRevision: 3,
      ...panel({ boardGrid: { target: { projectionId: "p-grid" } }, item_a: { target: { projectionId: "p-kpi" } }, item_b: { target: { projectionId: "p-new" } } }),
      projections: [{ id: "p-new", expectedRevision: 0, definition: { componentId: "@ontomato/sdk:MetricChart", name: "Orders chart", config: {} } }],
    } as unknown as PersonalBoardSavePanelInput;
    const preview = boardCandidatePreview(current, candidate, { addedMembers: ["item_b"], changedMembers: [] });
    expect(preview).toMatchObject({ kind: "grid", columns: 12, groups: [{ id: "g1", title: "Sales" }] });
    expect(preview.cards).toEqual([
      { key: "item_a", title: "Revenue", type: "MetricCard", status: "same", colSpan: 4, rowSpan: 2 },
      { key: "item_b", title: "Orders", type: "MetricChart", status: "new", colSpan: 8, rowSpan: 3 },
    ]);

    const custom = { panelId: "board-1", expectedRevision: 3, ...panel({ kpi: { target: { projectionId: "p-kpi" } } }), projections: [
      { id: "p-kpi", expectedRevision: 1, definition: { componentId: "@ontomato/sdk:MetricCard", name: "Revenue card", config: {} } },
    ] } as unknown as PersonalBoardSavePanelInput;
    expect(boardCandidatePreview(current, custom, { addedMembers: [], changedMembers: [] })).toEqual({
      kind: "parts",
      cards: [{ key: "kpi", title: "Revenue card", type: "MetricCard", status: "changed", colSpan: 1, rowSpan: 1 }],
    });
  });

  it("accepts only an exact savePanel input as a candidate and describes what it changes", () => {
    expect(parseBoardCandidate("not json").ok).toBe(false);
    const missing = parseBoardCandidate(JSON.stringify({ panelId: "board-1", content: { html: "" } }));
    expect(missing.ok).toBe(false);
    if (!missing.ok) expect(missing.issues.join("\n")).toMatch(/expectedRevision|manifest/);

    const candidate = parseBoardCandidate(JSON.stringify({
      panelId: "board-1", expectedRevision: 3,
      ...panel({ kpi: { target: { projectionId: "p2" } }, trend: { target: { projectionId: "p3" } } }, '<div id="app"><h1>Weekly</h1></div>'),
    }));
    expect(candidate.ok).toBe(true);
    if (!candidate.ok) return;
    expect(candidate.candidate.projections).toEqual([]);
    expect(describeBoardChange(source(3), candidate.candidate)).toEqual({
      addedMembers: ["trend"], removedMembers: [], changedMembers: ["kpi"], layoutChanged: true, scriptChanged: false,
      styleChanged: false, textChanged: false, newProjections: 0, changedProjections: 0,
    });
  });
});
