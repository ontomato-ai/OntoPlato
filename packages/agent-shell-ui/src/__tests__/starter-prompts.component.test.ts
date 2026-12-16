import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, reactive } from "vue";
import type { AgentHostAgent } from "@ontomato/contracts/agent-host";
import AgentChat from "../components/AgentChat.vue";
import type {
  ConversationArtifacts,
  RegisteredConversation,
  RegisteredConversationActions,
  ShellLabels,
} from "../types";

const LABELS = {
  placeholder: "Ask anything",
  send: "Send",
  stop: "Stop",
  greeting: "How can I help?",
  working: "Working",
  queuedWaiting: "Queued",
  close: "Close",
  backToFile: "Back",
  download: "Download",
  artifactMissing: "Artifact unavailable",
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
});

function makeAgent(overrides: Partial<AgentHostAgent> = {}): AgentHostAgent {
  return {
    id: overrides.id ?? "agent-1",
    name: overrides.name ?? "Sales Helper",
    description: overrides.description ?? "Helps with sales questions",
    icon: null,
    enabled: overrides.enabled ?? true,
    applicationId: "agents",
    attachments: { files: true, images: false },
    ...overrides,
  };
}

function makeConversation(overrides: Partial<RegisteredConversation> = {}): RegisteredConversation {
  return {
    sessionId: null,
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

function mountChat(options: {
  agent?: AgentHostAgent | null;
  conversation?: Partial<RegisteredConversation>;
  showStarterPrompts?: boolean;
  collapsed?: boolean;
}) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const state = reactive({
    agent: options.agent === undefined ? makeAgent() : options.agent,
    conversation: makeConversation(options.conversation),
    showStarterPrompts: options.showStarterPrompts ?? false,
    collapsed: options.collapsed ?? false,
    draft: "",
  });
  const send = vi.fn(async (text: string) => {
    state.conversation.pendingInput = text;
    state.conversation.sending = true;
    return "sess-1";
  });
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
      agent: state.agent,
      labels: LABELS,
      draftScope: "test",
      showStarterPrompts: state.showStarterPrompts,
      collapsed: state.collapsed,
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

describe("Agent starter prompts on full-page empty conversation", () => {
  it("renders starter prompts on full-page empty conversation, fills composer without sending, allows editing, and hides after first send", async () => {
    const prompts = ["Summarize Q4 revenue by region", "List top 5 overdue orders"];
    const { host, state, send } = mountChat({
      agent: makeAgent({ starterPrompts: prompts }),
      showStarterPrompts: true,
    });
    await nextTick();

    const buttons = [...host.querySelectorAll<HTMLButtonElement>(".starter-prompt")];
    expect(buttons.map((button) => button.textContent?.trim())).toEqual(prompts);

    // Clicking a starter prompt prefills the composer without sending.
    buttons[0]!.click();
    await nextTick();
    const textarea = host.querySelector<HTMLTextAreaElement>("textarea")!;
    expect(textarea.value).toBe(prompts[0]);
    expect(state.draft).toBe(prompts[0]);
    expect(send).not.toHaveBeenCalled();

    // User can edit the filled prompt before sending.
    textarea.value = `${prompts[0]} for Europe`;
    textarea.dispatchEvent(new Event("input"));
    await nextTick();
    expect(state.draft).toBe(`${prompts[0]} for Europe`);

    // Sending hides starter prompts immediately.
    host.querySelector<HTMLFormElement>("form.composer")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await nextTick();
    expect(send).toHaveBeenCalledTimes(1);
    expect(send.mock.calls[0]?.[0]).toBe(`${prompts[0]} for Europe`);
    expect(host.querySelectorAll(".starter-prompt")).toHaveLength(0);
  });

  it("does not render starter prompts in embedded/drawer mode or when collapsed", async () => {
    const prompts = ["Summarize Q4 revenue by region"];
    const embedded = mountChat({
      agent: makeAgent({ starterPrompts: prompts }),
      showStarterPrompts: false,
    });
    await nextTick();
    expect(embedded.host.querySelectorAll(".starter-prompt")).toHaveLength(0);

    const collapsed = mountChat({
      agent: makeAgent({ starterPrompts: prompts }),
      showStarterPrompts: true,
      collapsed: true,
    });
    await nextTick();
    expect(collapsed.host.querySelectorAll(".starter-prompt")).toHaveLength(0);
  });

  it("renders nothing when the agent has no starter prompts configured", async () => {
    const none = mountChat({
      agent: makeAgent({ starterPrompts: undefined }),
      showStarterPrompts: true,
    });
    await nextTick();
    expect(none.host.querySelector(".starter-prompts")).toBeNull();

    const empty = mountChat({
      agent: makeAgent({ starterPrompts: [] }),
      showStarterPrompts: true,
    });
    await nextTick();
    expect(empty.host.querySelector(".starter-prompts")).toBeNull();
  });

  it("does not leak a previously clicked starter prompt when switching to another agent", async () => {
    const { host, state } = mountChat({
      agent: makeAgent({ id: "agent-a", starterPrompts: ["Prompt A"] }),
      showStarterPrompts: true,
    });
    await nextTick();

    host.querySelector<HTMLButtonElement>(".starter-prompt")!.click();
    await nextTick();
    expect(state.draft).toBe("Prompt A");

    // Switch to agent B with cleared draft (as host does on agent switch).
    state.draft = "";
    state.agent = makeAgent({ id: "agent-b", starterPrompts: ["Prompt B"] });
    await nextTick();
    await nextTick();

    expect(host.querySelector<HTMLTextAreaElement>("textarea")!.value).toBe("");
    const buttons = [...host.querySelectorAll<HTMLButtonElement>(".starter-prompt")];
    expect(buttons.map((button) => button.textContent?.trim())).toEqual(["Prompt B"]);
  });

  it("keeps starter prompts when a session exists with no accepted messages yet, and hides them once a message arrives", async () => {
    const { host, state } = mountChat({
      agent: makeAgent({ starterPrompts: ["Prompt A"] }),
      conversation: { sessionId: "sess-empty" },
      showStarterPrompts: true,
    });
    await nextTick();
    expect(host.querySelectorAll(".starter-prompt")).toHaveLength(1);

    state.conversation.messages = [{
      id: "msg-1",
      runId: "run-1",
      messageSeq: 1,
      contextSeq: 1,
      message: { role: "user", content: "Hello", timestamp: 1 },
    }];
    await nextTick();
    expect(host.querySelector(".starter-prompts")).toBeNull();
  });
});
