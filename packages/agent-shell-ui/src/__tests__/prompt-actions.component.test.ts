import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, reactive } from "vue";
import type { AgentHostAgent } from "@ontomato/contracts/agent-host";
import type { AgentSessionMessageRecord } from "@ontomato/contracts/agent-session-read-values";
import { confirmDanger } from "@ontomato/foundation-ui/overlay";
import AgentChat from "../components/AgentChat.vue";
import type {
  ConversationArtifacts,
  RegisteredConversation,
  RegisteredConversationActions,
  ShellLabels,
} from "../types";

vi.mock("@ontomato/foundation-ui/overlay", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@ontomato/foundation-ui/overlay")>();
  return { ...actual, confirmDanger: vi.fn() };
});

const confirmDangerMock = vi.mocked(confirmDanger);

const LABELS = {
  placeholder: "Ask anything",
  send: "Send",
  stop: "Stop",
  greeting: "How can I help?",
  working: "Working",
  queuedWaiting: "Queued",
  copy: "Copy",
  copied: "Copied",
  copyFailedManual: "Copy failed. Select and copy it manually.",
  copyPrompt: "Copy question",
  editPrompt: "Edit question",
  overwriteDraftTitle: "Replace current draft?",
  overwriteDraftMessage: "The input box already contains unsent text. Replace it with this question?",
  overwriteDraftConfirm: "Replace",
  cancel: "Cancel",
  answered: (text: string) => `Answer: ${text}`,
  elapsed: (time: string) => time,
  pageContext: (page: { label: string; url: string }) => `Current page: ${page.label} (${page.url})`,
  pageContextAddress: (url: string) => `Current page: ${url}`,
  selectionContext: (selection: string) => `Selected: ${selection}`,
  highlightContext: (highlight: string) => `Highlight: ${highlight}`,
  stateContext: (state: string) => `State: ${state}`,
  formsContext: (forms: string) => `Forms: ${forms}`,
  fileContext: (file: { label: string; path: string }) => `Current file: ${file.label} (${file.path})`,
  pageContextClosed: "Page closed",
} as unknown as ShellLabels;

const mounted: Array<() => void> = [];

afterEach(() => {
  for (const unmount of mounted.splice(0)) unmount();
  vi.restoreAllMocks();
  confirmDangerMock.mockReset();
  document.body.innerHTML = "";
});

function makeAgent(): AgentHostAgent {
  return {
    id: "agent-1",
    name: "Sales Helper",
    description: "Helps with sales questions",
    icon: null,
    enabled: true,
    applicationId: "agents",
    attachments: { files: true, images: false },
  };
}

function makeConversation(overrides: Partial<RegisteredConversation> = {}): RegisteredConversation {
  return {
    sessionId: "session-1",
    session: null,
    messages: [],
    runs: [],
    artifacts: [],
    pendingQuestions: [],
    pendingMessages: [],
    tasks: null,
    loading: false,
    loadError: null,
    hasOlder: false,
    loadingOlder: false,
    olderError: null,
    historyRevision: 0,
    sendError: null,
    pendingInput: null,
    busy: false,
    sending: false,
    ...overrides,
  };
}

function userMessage(id: string, text: string): AgentSessionMessageRecord {
  return {
    id,
    runId: null,
    messageSeq: 1,
    contextSeq: 1,
    message: { role: "user", content: text, timestamp: 1 },
  };
}

function mountChat(options: {
  conversation?: Partial<RegisteredConversation>;
  draft?: string;
  overlayRoot?: HTMLElement;
  overlayOpen?: boolean;
  draftScope?: string;
} = {}) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const state = reactive({
    conversation: makeConversation(options.conversation),
    draft: options.draft ?? "",
    overlayOpen: options.overlayOpen ?? true,
    draftScope: options.draftScope ?? "test-draft-scope",
  });
  const send = vi.fn(async (_text: string) => "session-1");
  const actions: RegisteredConversationActions = {
    send,
    cancel: vi.fn(async () => {}),
    loadOlder: vi.fn(async () => {}),
    retry: vi.fn(async () => {}),
    answerQuestion: vi.fn(async () => true),
    observeTaskProcess: vi.fn(() => () => {}),
  };
  const artifacts: ConversationArtifacts = {
    resolveArtifact: vi.fn(async () => null),
    readArtifact: vi.fn(async () => new Blob()),
    uploadInput: vi.fn(),
  };
  const app = createApp(() =>
    h(AgentChat, {
      conversation: state.conversation,
      actions,
      artifacts,
      agent: makeAgent(),
      labels: LABELS,
      overlayRoot: options.overlayRoot ?? null,
      overlayOpen: state.overlayOpen,
      draftScope: state.draftScope,
      draft: state.draft,
      "onUpdate:draft": (value: string | undefined) => { state.draft = value ?? ""; },
    }),
  );
  app.mount(host);
  let disposed = false;
  const dispose = () => {
    if (disposed) return;
    disposed = true;
    app.unmount();
    host.remove();
  };
  mounted.push(dispose);
  return { host, state, send, unmount: dispose };
}

function controlledConfirmation() {
  let resolveConfirm: (value: boolean) => void = () => undefined;
  const promise = new Promise<boolean>((resolve) => { resolveConfirm = resolve; });
  const cancel = vi.fn(() => resolveConfirm(false));
  return { confirmation: Object.assign(promise, { cancel }), resolveConfirm, cancel };
}

function promptButton(host: HTMLElement, label: string): HTMLButtonElement {
  const button = [...host.querySelectorAll<HTMLButtonElement>(".prompt-action")]
    .find((candidate) => candidate.getAttribute("aria-label") === label);
  expect(button, label).toBeTruthy();
  return button!;
}

async function settle(times = 2) {
  for (let index = 0; index < times; index++) await nextTick();
  await new Promise(resolve => setTimeout(resolve, 0));
}

describe("question copy and refill actions", () => {
  it("copies the question as written, without its machine-added page context, and shows light feedback", async () => {
    const question = "What was Q4 revenue?";
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(navigator, "clipboard", "get").mockReturnValue({ writeText } as unknown as Clipboard);
    const { host } = mountChat({
      conversation: {
        messages: [userMessage("message-1", `${question}\n\nCurrent page: Sales (/sales)`)],
      },
    });
    await nextTick();

    const copy = promptButton(host, "Copy question");
    const edit = promptButton(host, "Edit question");
    expect(copy.getAttribute("data-tooltip")).toBe("Copy question");
    expect(edit.getAttribute("data-tooltip")).toBe("Edit question");

    copy.click();
    await settle();

    expect(writeText).toHaveBeenCalledWith(question);
    expect(host.querySelector(".prompt-copy-feedback.copied")?.textContent).toBe("Copied");
    expect(host.querySelector(".prompt-actions")?.classList.contains("feedback")).toBe(true);
  });

  it("refills an empty composer, keeps the history unchanged, and lets the edited text send as a new message", async () => {
    const question = "Show open orders";
    const { host, state, send } = mountChat({
      conversation: { messages: [userMessage("message-1", question)] },
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();

    const textarea = host.querySelector<HTMLTextAreaElement>("textarea")!;
    expect(confirmDangerMock).not.toHaveBeenCalled();
    expect(state.draft).toBe(question);
    expect(textarea.value).toBe(question);
    expect(document.activeElement).toBe(textarea);
    expect(host.querySelector(".user-bubble")?.textContent).toBe(question);

    textarea.value = `${question} in Europe`;
    textarea.dispatchEvent(new Event("input"));
    await nextTick();
    host.querySelector<HTMLFormElement>("form.composer")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await nextTick();

    expect(send).toHaveBeenCalledTimes(1);
    expect(send.mock.calls[0]?.[0]).toBe(`${question} in Europe`);
    expect(host.querySelector(".user-bubble")?.textContent).toBe(question);
  });

  it("also offers the actions for a question still being sent", async () => {
    const { host } = mountChat({ conversation: { pendingInput: "Pending question", sending: true } });
    await nextTick();

    expect(promptButton(host, "Copy question")).toBeTruthy();
    expect(promptButton(host, "Edit question")).toBeTruthy();
    expect(host.querySelector(".user-bubble.pending")?.textContent).toBe("Pending question");
  });



  it("does not offer question actions for a pending answer to an agent question", async () => {
    const { host } = mountChat({
      conversation: { pendingInput: "2024\n\nState: California", pendingInputAnswer: true, sending: true },
    });
    await nextTick();

    expect(host.querySelector(".user-bubble.pending")?.textContent).toBe("2024\n\nState: California");
    expect(host.querySelector(".prompt-action")).toBeNull();
  });

  it("leaves an existing draft unchanged when overwriting is cancelled", async () => {
    confirmDangerMock.mockResolvedValue(false);
    const { host, state } = mountChat({
      conversation: { messages: [userMessage("message-1", "Original question")] },
      draft: "Unsent draft",
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();

    expect(confirmDangerMock).toHaveBeenCalledWith(
      "The input box already contains unsent text. Replace it with this question?",
      "Replace current draft?",
      expect.objectContaining({ confirmButtonText: "Replace", cancelButtonText: "Cancel" }),
    );
    expect(state.draft).toBe("Unsent draft");
    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe("Unsent draft");
  });

  it("replaces an existing draft after confirmation", async () => {
    confirmDangerMock.mockResolvedValue(true);
    const { host, state } = mountChat({
      conversation: { messages: [userMessage("message-1", "Original question")] },
      draft: "Unsent draft",
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();

    expect(confirmDangerMock).toHaveBeenCalledTimes(1);
    expect(state.draft).toBe("Original question");
    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe("Original question");
  });

  it("does not offer question actions on a recorded answer to an agent question", async () => {
    const { host } = mountChat({
      conversation: {
        messages: [{
          id: "answer-1",
          runId: null,
          messageSeq: 1,
          contextSeq: null,
          message: {
            role: "notification",
            kind: "agent-answer",
            source: { kind: "user" },
            replyTo: "question-1",
            content: "2024\n\nState: California",
            timestamp: 1,
          },
        }],
      },
    });
    await nextTick();

    expect(host.querySelector(".user-bubble")?.textContent).toContain("2024");
    expect(host.querySelector(".user-bubble")?.textContent).toContain("State: California");
    expect(host.querySelector(".prompt-action")).toBeNull();
  });

  it("offers the actions for a follow-up inside the running reply's process and refills its written text", async () => {
    const writtenQuestion = "Follow up";
    const rawQuestion = `${writtenQuestion}

Current page: Sales (/sales)`;
    const input = { ...userMessage("input-1", rawQuestion), runId: "run-1", contextSeq: 1 };
    const { host, state } = mountChat({
      conversation: {
        messages: [input],
        runs: [{
          id: "run-1",
          status: "running",
          stopReason: null,
          errorMessage: null,
          answerMessageId: null,
          createdAt: new Date(0).toISOString(),
          finishedAt: null,
          process: [{
            key: "input:input-1",
            kind: "input",
            runId: "run-1",
            messageId: "input-1",
            text: rawQuestion,
            order: 1,
          }],
        }],
      },
    });
    await nextTick();

    expect(host.querySelector(".process-bubble")?.textContent).toBe(writtenQuestion);
    promptButton(host, "Edit question").click();
    await settle();

    expect(state.draft).toBe(writtenQuestion);
    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe(writtenQuestion);
  });



  it("does not offer question actions for an answer inside the reply's process", async () => {
    const answer = {
      id: "answer-input-1",
      runId: "run-1",
      messageSeq: 1,
      contextSeq: 1,
      message: {
        role: "notification" as const,
        kind: "agent-answer" as const,
        source: { kind: "user" as const },
        replyTo: "question-1",
        content: "2024",
        timestamp: 1,
      },
    };
    const { host } = mountChat({
      conversation: {
        messages: [answer],
        runs: [{
          id: "run-1",
          status: "running",
          stopReason: null,
          errorMessage: null,
          answerMessageId: null,
          createdAt: new Date(0).toISOString(),
          finishedAt: null,
          process: [{
            key: "input:answer-input-1",
            kind: "input",
            runId: "run-1",
            messageId: "answer-input-1",
            text: "2024\n\nState: California",
            replyTo: "question-1",
            order: 1,
          }],
        }],
      },
    });
    await nextTick();

    expect(host.querySelector(".process-bubble")?.textContent).toContain("2024");
    expect(host.querySelector(".process-bubble")?.textContent).toContain("State: California");
    expect(host.querySelector(".prompt-action")).toBeNull();
  });

  it("keeps a confirmed refill when the first session is created while the confirmation is open", async () => {
    const pending = controlledConfirmation();
    confirmDangerMock.mockImplementation(() => pending.confirmation);
    const { host, state } = mountChat({
      conversation: { sessionId: null, pendingInput: "First question", sending: true },
      draft: "Unsent draft",
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();
    state.conversation = makeConversation({ sessionId: "session-1", pendingInput: "First question", sending: true });
    await nextTick();
    pending.resolveConfirm(true);
    await settle();

    expect(state.draft).toBe("First question");
    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe("First question");
  });


  it("does not refill a different draft scope even when its draft text is identical", async () => {
    const pending = controlledConfirmation();
    confirmDangerMock.mockImplementation(() => pending.confirmation);
    const { host, state } = mountChat({
      conversation: { messages: [userMessage("message-1", "Original question")] },
      draft: "Same draft",
      draftScope: "first-draft-scope",
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();
    state.draftScope = "another-draft-scope";
    await nextTick();
    pending.resolveConfirm(true);
    await settle();

    expect(state.draft).toBe("Same draft");
    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe("Same draft");
  });

  it("cancels a pending overwrite confirmation when its host overlay closes", async () => {
    const pending = controlledConfirmation();
    confirmDangerMock.mockImplementation(() => pending.confirmation);
    const { host, state } = mountChat({
      conversation: { messages: [userMessage("message-1", "Original question")] },
      draft: "Unsent draft",
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();
    state.overlayOpen = false;
    await settle();

    expect(pending.cancel).toHaveBeenCalledTimes(1);
    expect(state.draft).toBe("Unsent draft");
    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe("Unsent draft");
  });

  it("cancels a pending overwrite confirmation when the conversation unmounts", async () => {
    const pending = controlledConfirmation();
    confirmDangerMock.mockImplementation(() => pending.confirmation);
    const { host, state, unmount } = mountChat({
      conversation: { messages: [userMessage("message-1", "Original question")] },
      draft: "Unsent draft",
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();
    unmount();
    await settle();

    expect(pending.cancel).toHaveBeenCalledTimes(1);
    expect(state.draft).toBe("Unsent draft");
  });

  it("passes a connected host overlay root to the overwrite confirmation", async () => {
    confirmDangerMock.mockResolvedValue(false);
    const overlayRoot = document.createElement("section");
    document.body.append(overlayRoot);
    const { host } = mountChat({
      conversation: { messages: [userMessage("message-1", "Original question")] },
      draft: "Unsent draft",
      overlayRoot,
    });
    await nextTick();

    promptButton(host, "Edit question").click();
    await settle();

    expect(confirmDangerMock).toHaveBeenCalledWith(
      expect.any(String),
      expect.any(String),
      expect.objectContaining({ appendTo: overlayRoot }),
    );
  });

});
