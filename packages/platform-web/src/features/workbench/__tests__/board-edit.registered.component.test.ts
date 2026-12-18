import { flushPromises } from "@vue/test-utils";
import { expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import type { BoardEditTargetRef } from "@ontomato/contracts/agent-host";
import type { PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import en from "@ontomato/platform-core/locales/en";
import { analyst, boardPage, deferred, mountRegisteredConsumer, remember, sales, sessionRow } from "./registered-consumer";

/*
 * Editing a personal board with an agent is an explicit request: only "Edit with an agent" on one of the reader's own
 * board tabs (`?editBoard=<panelId>`) binds a board, and only the reader's next message carries `boardEditTarget` for
 * the host server to verify and attach the board's source. An ordinary message never reads `/source` or carries a board
 * edit target, whatever board is open beside the conversation.
 *
 * The mistakes this catches: a message sent beside `/home?board=…` fetching `/source` or sending `boardEditTarget`;
 * the client uploading `.source.json` directly instead of passing `boardEditTarget`; an explicit edit reading another
 * board than the one bound; a failed source read swallowed while the message goes without it; an in-flight
 * `beginBoardEdit` leaking onto a switched conversation, switched agent, or new chat; the bound target re-sent with
 * later ordinary messages.
 */
const eventually = vi.waitFor;
const prefill = "Rework this board for me.";

const row = (extra: Partial<PersonalBoardSummary> = {}): PersonalBoardSummary => ({
  panelId: "board-a", name: "Sales board", description: "", scope: "personal", layoutKind: "standard", revision: 3,
  editable: true, available: true, ...extra,
});

type BoardHost = {
  boards?: PersonalBoardSummary[];
  boardsWait?: Promise<void>;
  sourceWait?: Promise<void>;
  sourceFailure?: string;
  sourcePanelId?: string;
};

/** The platform's board and input endpoints, answered here; everything else goes to the conversation's own double. */
function serveBoards(host: BoardHost = {}) {
  let boardsReads = 0;
  const sourceReads: string[] = [];
  const uploads: { sessionId: string; name: string }[] = [];
  const respond = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const url = new URL(String(input), window.location.href);
    if (url.pathname === "/api/platform/home/boards" && (init?.method ?? "GET") === "GET") {
      boardsReads++;
      await host.boardsWait;
      return Response.json({ boards: host.boards ?? [row()], selectedPanelId: null });
    }
    const source = /^\/api\/platform\/home\/boards\/([^/]+)\/source$/.exec(url.pathname);
    if (source) {
      const panelId = decodeURIComponent(source[1]!);
      sourceReads.push(panelId);
      await host.sourceWait;
      if (host.sourceFailure) return Response.json({ success: false, error: { code: "SOURCE_UNAVAILABLE", message: host.sourceFailure } }, { status: 503 });
      return Response.json({
        panelId: host.sourcePanelId ?? panelId, name: "Sales board", revision: 3,
        content: { html: '<div id="app"></div>' }, manifest: { state: {}, members: {} }, projections: [],
      });
    }
    const upload = /^\/api\/assistant\/sessions\/([^/]+)\/inputs$/.exec(url.pathname);
    if (upload && init?.method === "POST") {
      const name = decodeURIComponent(new Headers(init.headers).get("X-File-Name") ?? "");
      uploads.push({ sessionId: decodeURIComponent(upload[1]!), name });
      return Response.json({ path: `inputs/${name}`, name, size: 10, mediaType: "application/json" });
    }
    return respond(input, init);
  });
  return { boardsReads: () => boardsReads, sourceReads, uploads };
}

async function openConversationBesideBoard(host: BoardHost = {}, extraSessions: ReturnType<typeof sessionRow>[] = []) {
  const session = sessionRow();
  remember(session);
  const member = await mountRegisteredConsumer({
    query: { agentId: sales.id, sessionId: session.id, page: boardPage },
    sessions: [session, ...extraSessions],
  });
  await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBe(session.id));
  const boards = serveBoards(host);
  const submit = async (text?: string) => {
    if (text !== undefined) await member.input().setValue(text);
    await member.center().get(".composer-button:not(.stop)").trigger("click");
  };
  const attachmentsOf = (index: number) =>
    (member.operations("send")[index]?.call.input as { attachments?: { path: string }[] } | undefined)?.attachments;
  const boardEditTargetOf = (index: number) =>
    (member.operations("send")[index]?.call.input as { boardEditTarget?: BoardEditTargetRef } | undefined)?.boardEditTarget;
  return { member, session, ...boards, submit, attachmentsOf, boardEditTargetOf };
}

it("never reads or sends boardEditTarget for an ordinary message sent beside an open board", async () => {
  const { member, sourceReads, uploads, submit, attachmentsOf, boardEditTargetOf } = await openConversationBesideBoard();
  expect(member.router.currentRoute.value.query.page).toBe(boardPage);
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("How did sales do last week?");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("send")[0]?.call.input.message).toContain("How did sales do last week?");
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("sends boardEditTarget on the one message after an explicit Edit with an agent without client upload, and omits it on later messages", async () => {
  const info = vi.spyOn(ElMessage, "info");
  const { member, sourceReads, uploads, submit, attachmentsOf, boardEditTargetOf } = await openConversationBesideBoard();

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe(prefill));
  expect(info).toHaveBeenCalledWith(en.personalBoard.edit.started.replace("{name}", "Sales board"));
  expect(member.router.currentRoute.value.query.editBoard).toBeUndefined();
  const banner = member.app.get('[data-testid="pending-board-edit"]');
  expect(banner.text()).toContain("Sales board");
  // Binding reads nothing of the board yet.
  expect(sourceReads).toEqual([]);

  await submit();
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);
  expect(sourceReads).toEqual(["board-a"]);
  expect(uploads).toEqual([]);
  expect(attachmentsOf(0)).toBeUndefined();
  expect(boardEditTargetOf(0)).toEqual({ panelId: "board-a", expectedRevision: 3 });

  await submit("Also make the title shorter.");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(2));
  expect(boardEditTargetOf(1)).toBeUndefined();
  expect(attachmentsOf(1)).toBeUndefined();
  expect(sourceReads).toEqual(["board-a"]);
  expect(uploads).toEqual([]);
});

it("shows a visible cancelable indicator for pending board edit and restores ordinary send on cancel", async () => {
  const { member, sourceReads, uploads, submit, attachmentsOf, boardEditTargetOf } = await openConversationBesideBoard();

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(true));
  expect(member.app.get('[data-testid="pending-board-edit"]').text()).toContain("Sales board");

  await member.input().setValue("What were total sales this week?");
  await member.app.get('[data-testid="cancel-pending-board-edit"]').trigger("click");
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false));
  // Canceling the board target keeps whatever text the reader wrote in the composer.
  expect(member.input().element.value).toBe("What were total sales this week?");

  await submit();
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("clears the pending board edit when switching to another conversation", async () => {
  const other = sessionRow(sales.id, "Another conversation");
  const { member, sourceReads, uploads, submit, attachmentsOf, boardEditTargetOf } = await openConversationBesideBoard({}, [other]);

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(true));

  await member.arrive({ sessionId: other.id });
  await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBe(other.id));
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("An ordinary question in the other conversation");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("clears the pending board edit when switching to another agent", async () => {
  const { member, sourceReads, uploads, submit, attachmentsOf, boardEditTargetOf } = await openConversationBesideBoard();

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(true));

  await member.arrive({ agentId: analyst.id });
  await eventually(() => expect(member.selectedAgent(), member.trace()).toBe(analyst.id));
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("An ordinary question for the other agent");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("invalidates an in-flight beginBoardEdit when switching conversation before readPersonalBoards settles", async () => {
  const info = vi.spyOn(ElMessage, "info");
  const boardsGate = deferred<void>();
  const other = sessionRow(sales.id, "Another conversation");
  const { member, boardsReads, sourceReads, uploads, submit, boardEditTargetOf } = await openConversationBesideBoard(
    { boardsWait: boardsGate.promise },
    [other],
  );

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(boardsReads()).toBe(1));

  await member.arrive({ sessionId: other.id });
  await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBe(other.id));

  boardsGate.resolve();
  await flushPromises();

  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);
  expect(member.input().element.value).toBe("");
  expect(info).not.toHaveBeenCalled();

  await submit("Ordinary question after switching mid-load");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("invalidates an in-flight beginBoardEdit when switching agent before readPersonalBoards settles", async () => {
  const info = vi.spyOn(ElMessage, "info");
  const boardsGate = deferred<void>();
  const { member, boardsReads, sourceReads, uploads, submit, boardEditTargetOf } = await openConversationBesideBoard({
    boardsWait: boardsGate.promise,
  });

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(boardsReads()).toBe(1));

  await member.arrive({ agentId: analyst.id });
  await eventually(() => expect(member.selectedAgent(), member.trace()).toBe(analyst.id));

  boardsGate.resolve();
  await flushPromises();

  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);
  expect(member.input().element.value).toBe("");
  expect(info).not.toHaveBeenCalled();

  await submit("Ordinary question for switched agent");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("invalidates an in-flight beginBoardEdit when starting a new conversation before readPersonalBoards settles", async () => {
  const info = vi.spyOn(ElMessage, "info");
  const boardsGate = deferred<void>();
  const { member, boardsReads, sourceReads, uploads, submit, boardEditTargetOf } = await openConversationBesideBoard({
    boardsWait: boardsGate.promise,
  });

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(boardsReads()).toBe(1));

  await member.app.get(".nav-item.primary").trigger("click");
  await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBeNull());

  boardsGate.resolve();
  await flushPromises();

  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);
  expect(member.input().element.value).toBe("");
  expect(info).not.toHaveBeenCalled();

  await submit("Ordinary question in new conversation");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("invalidates an in-flight beginBoardEdit when starting a new conversation while display.navigate is pending", async () => {
  const info = vi.spyOn(ElMessage, "info");
  const navEntered = deferred<void>();
  const navGate = deferred<void>();
  const { member, sourceReads, uploads, submit, boardEditTargetOf } = await openConversationBesideBoard();

  const removeGuard = member.router.beforeEach(async (to) => {
    if (to.query.page === boardPage) {
      navEntered.resolve();
      await navGate.promise;
    }
  });
  try {
    await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
    await navEntered.promise;

    await member.app.get(".nav-item.primary").trigger("click");
    await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBeNull());

    navGate.resolve();
    await flushPromises();

    expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);
    expect(member.input().element.value).toBe("");
    expect(info).not.toHaveBeenCalled();

    await submit("Ordinary question after new chat during navigate");
    await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
    expect(boardEditTargetOf(0)).toBeUndefined();
    expect(sourceReads).toEqual([]);
    expect(uploads).toEqual([]);
  } finally {
    removeGuard();
  }
});

it("clears the pending board-edit intent when switching to another existing session while /source is in flight", async () => {
  const sourceGate = deferred<void>();
  const otherSession = sessionRow(sales.id, "Other chat");
  const { member, sourceReads, uploads, submit, boardEditTargetOf } = await openConversationBesideBoard(
    { sourceWait: sourceGate.promise },
    [otherSession],
  );

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists(), member.trace()).toBe(true));

  await submit();
  await eventually(() => expect(sourceReads).toEqual(["board-a"]));

  // Switch to another existing conversation of the same agent while /source is still awaiting.
  await member.arrive({ sessionId: otherSession.id });
  await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBe(otherSession.id));
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  sourceGate.resolve();
  await flushPromises();

  expect(member.operations("send")).toEqual([]);
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("Ordinary question in switched session");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(sourceReads).toEqual(["board-a"]);
  expect(uploads).toEqual([]);
});

it.each([
  ["the source cannot be read", { sourceFailure: "Board source unavailable" }, "Board source unavailable"],
  ["the source answers for another board", { sourcePanelId: "board-z" }, "board-z"],
] as const)("does not send the edit message and says why when %s", async (_case, host, reason) => {
  const { member, sourceReads, uploads, submit } = await openConversationBesideBoard(host);
  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe(prefill));

  await submit();
  await eventually(() => expect(sourceReads).toEqual(["board-a"]));
  await eventually(() => expect(member.center().text(), member.trace()).toContain(reason));
  expect(member.operations("send")).toEqual([]);
  expect(uploads).toEqual([]);
  expect(member.input().element.value).toBe(prefill);
});

it("binds nothing for a board the reader may not edit", async () => {
  const error = vi.spyOn(ElMessage, "error");
  const { member, sourceReads, uploads, submit, attachmentsOf, boardEditTargetOf } = await openConversationBesideBoard({
    boards: [row({ scope: "domain", editable: false })],
  });
  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(error).toHaveBeenCalledWith(en.personalBoard.edit.notEditable));

  await submit("Just a question");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(boardEditTargetOf(0)).toBeUndefined();
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});
