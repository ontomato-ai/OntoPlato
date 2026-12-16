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
} = {}) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const state = reactive({
    conversation: makeConversation(options.conversation),
    draft: options.draft ?? "",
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
      draft: state.draft,
      "onUpdate:draft": (value: string | undefined) => { state.draft = value ?? ""; },
    }),
  );
  app.mount(host);
  mounted.push(() => {
    app.unmount();
    host.remove();
  });
  return { host, state, send };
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
    expect(copy.title).toBe("Copy question");
    expect(edit.title).toBe("Edit question");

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
});
