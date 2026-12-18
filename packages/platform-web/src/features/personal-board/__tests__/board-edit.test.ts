import { describe, expect, it, vi } from "vitest";
import type { UserAttachment } from "@ontomato/contracts/user-attachments";
import type { PersonalBoardSavePanelInput, PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import {
  boardCandidatePreview, boardEditTargetOf, boardSourceFileName, createBoardEditTargets, describeBoardChange, isBoardCandidatePath,
  parseBoardCandidate, uploadBoardSource,
} from "../board-edit";
import type { PersonalBoardSource } from "../api";

const panel = (members: Record<string, unknown>, html = '<div id="app"></div>') => ({
  content: { html, module: 'import { mountPanel } from "@ontomato/sdk/panel"; await mountPanel({});' },
  manifest: { state: {}, members },
});

const source = (revision: number): PersonalBoardSource => ({
  panelId: "board-1", name: "Weekly", revision, projections: [], ...panel({ kpi: { target: { projectionId: "p1" } } }),
} as PersonalBoardSource);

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

  it("uploads exactly the bound board's source and reports the target at the revision it was given", async () => {
    const read = vi.fn(async (panelId: string) => ({ ...source(4), panelId }));
    const uploads: { sessionId: string; name: string; body: Record<string, unknown> }[] = [];
    const upload = vi.fn(async (sessionId: string, file: Blob, name: string): Promise<UserAttachment> => {
      uploads.push({ sessionId, name, body: JSON.parse(await file.text()) });
      return { path: `inputs/${name}`, name, size: file.size, mediaType: "application/json" };
    });
    const sent = await uploadBoardSource({ read, upload }, "s1", { panelId: "board-1", name: "Weekly", expectedRevision: 3 });
    expect(read.mock.calls).toEqual([["board-1"]]);
    expect(sent.attachment.path).toBe("inputs/personal-board-board-1-r4.source.json");
    expect(sent.target).toEqual({ panelId: "board-1", name: "Weekly", expectedRevision: 4 });
    expect(uploads[0]).toMatchObject({ sessionId: "s1", body: { kind: "ontoplato.personal-board-source", panelId: "board-1", revision: 4 } });
  });

  it("fails loudly when the bound board's source cannot be read, answers for another board, or cannot be uploaded", async () => {
    const target = { panelId: "board-1", name: "Weekly", expectedRevision: 3 };
    const upload = vi.fn(async (): Promise<UserAttachment> => { throw new Error("upload refused"); });
    await expect(uploadBoardSource({ read: async () => { throw new Error("403 Forbidden"); }, upload }, "s1", target)).rejects.toThrow("403 Forbidden");
    expect(upload).not.toHaveBeenCalled();
    await expect(uploadBoardSource({ read: async () => ({ ...source(3), panelId: "board-9" }), upload }, "s1", target)).rejects.toThrow("board-9");
    await expect(uploadBoardSource({ read: async () => source(3), upload }, "s1", target)).rejects.toThrow("upload refused");
  });

  it("authorizes a candidate strictly per (sessionId, runId), never leaking across runs in the same conversation", async () => {
    const readRunAttachments = vi.fn(async () => [] as UserAttachment[]);
    const readInputText = vi.fn(async () => null as string | null);
    const targets = createBoardEditTargets({ readRunAttachments, readInputText });

    targets.bind("s1", "run-1", { panelId: "board-a", name: "Board A", expectedRevision: 3 });
    targets.bind("s1", "run-2", { panelId: "board-b", name: "Board B", expectedRevision: 5 });

    // Run 1 matches its own bound board without hitting reload lookup.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-1" }, { panelId: "board-a", expectedRevision: 3 }))
      .toEqual({ panelId: "board-a", name: "Board A", expectedRevision: 3 });
    // Run 2 claiming Board A (which only Run 1 edited in the same session) is refused immediately.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-a", expectedRevision: 3 }))
      .toBeNull();
    // Run 2 matches its own bound board.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 5 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });
    // Run 2 claiming Board B with a wrong revision still surfaces Run 2's true target revision so the dialog blocks it.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 4 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });
    expect(readRunAttachments).not.toHaveBeenCalled();
    expect(readInputText).not.toHaveBeenCalled();
  });

  it("verifies reload targets strictly against origin.runId's accepted user-message attachments and JSON header", async () => {
    const runAttachments: Record<string, UserAttachment[]> = {
      "s1\nrun-1": [{ path: "inputs/personal-board-board-a-r3.source.json", name: "personal-board-board-a-r3.source.json", size: 64, mediaType: "application/json" }],
      "s1\nrun-2": [{ path: "inputs/personal-board-board-b-r5.source.json", name: "personal-board-board-b-r5.source.json", size: 64, mediaType: "application/json" }],
      "s1\nrun-3": [{ path: "inputs/personal-board-a_b-r4.source.json", name: "personal-board-a_b-r4.source.json", size: 64, mediaType: "application/json" }],
      "s1\nrun-4": [{ path: "inputs/personal-board-board-b-r5.source (1).json", name: "personal-board-board-b-r5.source.json", size: 64, mediaType: "application/json" }],
    };
    const inputTexts: Record<string, string> = {
      "inputs/personal-board-board-a-r3.source.json": JSON.stringify({ kind: "ontoplato.personal-board-source", panelId: "board-a", name: "Board A", revision: 3 }),
      "inputs/personal-board-board-b-r5.source.json": JSON.stringify({ kind: "ontoplato.personal-board-source", panelId: "board-b", name: "Board B", revision: 5 }),
      "inputs/personal-board-a_b-r4.source.json": JSON.stringify({ kind: "ontoplato.personal-board-source", panelId: "a/b", name: "Slash Board", revision: 4 }),
      "inputs/personal-board-board-b-r5.source (1).json": JSON.stringify({ kind: "ontoplato.personal-board-source", panelId: "board-b", name: "Board B", revision: 5 }),
    };
    const readRunAttachments = vi.fn(async (origin: { sessionId: string; runId: string }) => runAttachments[`${origin.sessionId}\n${origin.runId}`] ?? []);
    const readInputText = vi.fn(async (_origin: { sessionId: string; runId: string }, path: string) => inputTexts[path] ?? null);
    const targets = createBoardEditTargets({ readRunAttachments, readInputText });

    // Board A was only attached on Run 1: a Run 2 candidate claiming Board A is refused without reading Board A's input file.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-a", expectedRevision: 3 })).toBeNull();
    expect(readRunAttachments).toHaveBeenLastCalledWith({ sessionId: "s1", runId: "run-2" });
    expect(readInputText).not.toHaveBeenCalled();

    // Run 2 candidate claiming Board B rev 4 (wrong revision) is refused without reading rev 5's input file.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 4 })).toBeNull();
    expect(readInputText).not.toHaveBeenCalled();

    // Run 2 candidate claiming Board B rev 5 matches Run 2's attachment and JSON header, then caches per (sessionId, runId).
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 5 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });
    expect(readInputText).toHaveBeenCalledWith({ sessionId: "s1", runId: "run-2" }, "inputs/personal-board-board-b-r5.source.json");
    const callsBeforeCache = readRunAttachments.mock.calls.length;
    expect(await targets.resolve({ sessionId: "s1", runId: "run-2" }, { panelId: "board-b", expectedRevision: 5 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });
    expect(readRunAttachments.mock.calls.length).toBe(callsBeforeCache);

    // Sanitized panelId collision: Run 3 received "a/b" (stored as personal-board-a_b-r4.source.json); claiming "a_b" is refused.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-3" }, { panelId: "a_b", expectedRevision: 4 })).toBeNull();
    expect(await targets.resolve({ sessionId: "s1", runId: "run-3" }, { panelId: "a/b", expectedRevision: 4 }))
      .toEqual({ panelId: "a/b", name: "Slash Board", expectedRevision: 4 });

    // Deduplicated upload path in the same session still matches by attachment name and verified JSON header.
    expect(await targets.resolve({ sessionId: "s1", runId: "run-4" }, { panelId: "board-b", expectedRevision: 5 }))
      .toEqual({ panelId: "board-b", name: "Board B", expectedRevision: 5 });

    // Wrong kind in JSON header is refused.
    const spoofed = createBoardEditTargets({
      readRunAttachments: async () => [{ path: "inputs/personal-board-board-b-r5.source.json", name: "personal-board-board-b-r5.source.json", size: 32, mediaType: "application/json" }],
      readInputText: async () => JSON.stringify({ kind: "other.kind", panelId: "board-b", name: "Board B", revision: 5 }),
    });
    expect(await spoofed.resolve({ sessionId: "s2", runId: "r1" }, { panelId: "board-b", expectedRevision: 5 })).toBeNull();

    // Lookup failures propagate rather than swallowing.
    const failing = createBoardEditTargets({
      readRunAttachments: async () => { throw new Error("502 Bad Gateway"); },
      readInputText: async () => null,
    });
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
