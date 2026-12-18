import { expect, it, vi } from "vitest";
import { ElMessage } from "element-plus";
import type { PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import en from "@ontomato/platform-core/locales/en";
import { analyst, boardPage, mountRegisteredConsumer, remember, sales, sessionRow } from "./registered-consumer";

/*
 * Editing a personal board with an agent is an explicit request: only "Edit with an agent" on one of the reader's own
 * board tabs (`?editBoard=<panelId>`) binds a board, and only the reader's next message carries that board's source.
 * An ordinary message never reads or uploads a board, whatever board is open beside the conversation.
 *
 * The mistakes this catches: a message sent beside `/home?board=…` fetching or attaching board source; the explicit edit
 * reading another board than the one bound; a failed source read or upload swallowed while the message goes without it;
 * the bound source re-sent with later ordinary messages.
 */
const eventually = vi.waitFor;
const prefill = "Rework this board for me.";

const row = (extra: Partial<PersonalBoardSummary> = {}): PersonalBoardSummary => ({
  panelId: "board-a", name: "Sales board", description: "", scope: "personal", layoutKind: "standard", revision: 3,
  editable: true, available: true, ...extra,
});

type BoardHost = {
  boards?: PersonalBoardSummary[];
  sourceFailure?: string;
  uploadFailure?: string;
};

/** The platform's board and input endpoints, answered here; everything else goes to the conversation's own double. */
function serveBoards(host: BoardHost = {}) {
  const sourceReads: string[] = [];
  const uploads: { sessionId: string; name: string }[] = [];
  const respond = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const url = new URL(String(input), window.location.href);
    if (url.pathname === "/api/platform/home/boards" && (init?.method ?? "GET") === "GET") {
      return Response.json({ boards: host.boards ?? [row()], selectedPanelId: null });
    }
    const source = /^\/api\/platform\/home\/boards\/([^/]+)\/source$/.exec(url.pathname);
    if (source) {
      const panelId = decodeURIComponent(source[1]!);
      sourceReads.push(panelId);
      if (host.sourceFailure) return Response.json({ success: false, error: { code: "SOURCE_UNAVAILABLE", message: host.sourceFailure } }, { status: 503 });
      return Response.json({
        panelId, name: "Sales board", revision: 3,
        content: { html: '<div id="app"></div>' }, manifest: { state: {}, members: {} }, projections: [],
      });
    }
    const upload = /^\/api\/assistant\/sessions\/([^/]+)\/inputs$/.exec(url.pathname);
    if (upload && init?.method === "POST") {
      const name = decodeURIComponent(new Headers(init.headers).get("X-File-Name") ?? "");
      uploads.push({ sessionId: decodeURIComponent(upload[1]!), name });
      if (host.uploadFailure) return Response.json({ success: false, error: { code: "UPLOAD_FAILED", message: host.uploadFailure } }, { status: 500 });
      return Response.json({ path: `inputs/${name}`, name, size: 10, mediaType: "application/json" });
    }
    return respond(input, init);
  });
  return { sourceReads, uploads };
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
  return { member, session, ...boards, submit, attachmentsOf };
}

it("never reads or attaches board source for an ordinary message sent beside an open board", async () => {
  const { member, sourceReads, uploads, submit, attachmentsOf } = await openConversationBesideBoard();
  expect(member.router.currentRoute.value.query.page).toBe(boardPage);
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("How did sales do last week?");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(member.operations("send")[0]?.call.input.message).toContain("How did sales do last week?");
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("hands the bound board's source to the one message after an explicit Edit with an agent, and to no later message", async () => {
  const info = vi.spyOn(ElMessage, "info");
  const { member, session, sourceReads, uploads, submit, attachmentsOf } = await openConversationBesideBoard();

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
  expect(uploads).toEqual([{ sessionId: session.id, name: "personal-board-board-a-r3.source.json" }]);
  expect(attachmentsOf(0)).toEqual([expect.objectContaining({ path: "inputs/personal-board-board-a-r3.source.json" })]);

  await submit("Also make the title shorter.");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(2));
  expect(attachmentsOf(1)).toBeUndefined();
  expect(sourceReads).toEqual(["board-a"]);
  expect(uploads).toHaveLength(1);
});

it("shows a visible cancelable indicator for pending board edit and restores ordinary send on cancel", async () => {
  const { member, sourceReads, uploads, submit, attachmentsOf } = await openConversationBesideBoard();

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(true));
  expect(member.app.get('[data-testid="pending-board-edit"]').text()).toContain("Sales board");

  await member.input().setValue("What were total sales this week?");
  await member.app.get('[data-testid="cancel-pending-board-edit"]').trigger("click");
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false));
  // Canceling the board attachment keeps whatever text the reader wrote in the composer.
  expect(member.input().element.value).toBe("What were total sales this week?");

  await submit();
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("clears the pending board edit when switching to another conversation", async () => {
  const other = sessionRow(sales.id, "Another conversation");
  const { member, sourceReads, uploads, submit, attachmentsOf } = await openConversationBesideBoard({}, [other]);

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(true));

  await member.arrive({ sessionId: other.id });
  await eventually(() => expect(member.publicState()?.sessionId, member.trace()).toBe(other.id));
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("An ordinary question in the other conversation");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it("clears the pending board edit when switching to another agent", async () => {
  const { member, sourceReads, uploads, submit, attachmentsOf } = await openConversationBesideBoard();

  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(true));

  await member.arrive({ agentId: analyst.id });
  await eventually(() => expect(member.selectedAgent(), member.trace()).toBe(analyst.id));
  expect(member.app.find('[data-testid="pending-board-edit"]').exists()).toBe(false);

  await submit("An ordinary question for the other agent");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
  expect(uploads).toEqual([]);
});

it.each([
  ["the source cannot be read", { sourceFailure: "Board source unavailable" }, "Board source unavailable"],
  ["the source cannot be uploaded", { uploadFailure: "Input store unavailable" }, "Input store unavailable"],
] as const)("does not send the edit message and says why when %s", async (_case, host, reason) => {
  const { member, sourceReads, submit } = await openConversationBesideBoard(host);
  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(member.publicState()?.draft, member.trace()).toBe(prefill));

  await submit();
  await eventually(() => expect(sourceReads).toEqual(["board-a"]));
  await eventually(() => expect(member.center().text(), member.trace()).toContain(reason));
  expect(member.operations("send")).toEqual([]);
  expect(member.input().element.value).toBe(prefill);
});

it("binds nothing for a board the reader may not edit", async () => {
  const error = vi.spyOn(ElMessage, "error");
  const { member, sourceReads, submit, attachmentsOf } = await openConversationBesideBoard({
    boards: [row({ scope: "domain", editable: false })],
  });
  await member.arrive({ editBoard: "board-a", editBoardPrefill: prefill });
  await eventually(() => expect(error).toHaveBeenCalledWith(en.personalBoard.edit.notEditable));

  await submit("Just a question");
  await eventually(() => expect(member.operations("send"), member.trace()).toHaveLength(1));
  expect(attachmentsOf(0)).toBeUndefined();
  expect(sourceReads).toEqual([]);
});
