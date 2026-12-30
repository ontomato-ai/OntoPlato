import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, reactive } from "vue";
import type { AgentHostAgent } from "@ontomato/contracts/agent-host";
import type { AgentSessionMessageRecord } from "@ontomato/contracts/agent-session-read-values";
import type { AgentAvailableSkill, AgentReferencedSkills } from "@ontomato/contracts/agent-runtime-skills";
import AgentChat from "../components/AgentChat.vue";
import type { ConversationArtifacts, RegisteredConversation, RegisteredConversationActions, ShellLabels } from "../types";

const LABELS = {
  placeholder: "Ask anything",
  send: "Send",
  stop: "Stop",
  greeting: "How can I help?",
  working: "Working",
  queuedWaiting: "Queued",
  copy: "Copy",
  copied: "Copied",
  copyFailedManual: "Copy failed",
  copyPrompt: "Copy question",
  editPrompt: "Edit question",
  overwriteDraftTitle: "Replace current draft?",
  overwriteDraftMessage: "Replace it?",
  overwriteDraftConfirm: "Replace",
  cancel: "Cancel",
  skillMenu: "Skills",
  availableSkills: "Available skills",
  skillMenuEmpty: "No matching skills",
  skillSelected: "Selected",
  skillRequiresMessage: "Say what you want first.",
  removeSkill: (title: string) => `Remove ${title}`,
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

function availableSkill(name: string, overrides: Partial<AgentAvailableSkill> = {}): AgentAvailableSkill {
  return {
    skill: { namespace: { kind: "provider", provider: "platform" }, name },
    title: overrides.title ?? name,
    description: overrides.description ?? `${name} description`,
    preload: overrides.preload ?? false,
    surface: overrides.surface ?? "intent",
    ...overrides,
  };
}

const ANALYSIS = availableSkill("deep-analysis", { title: "Deep analysis", description: "Analyze deeply" });
const PRELOADED = availableSkill("preloaded-guide", { preload: true });
const INTERNAL = availableSkill("internal-support", { surface: "internal" });
const OTHER = availableSkill("data-retrieval", { title: "Data retrieval" });

const mounted: Array<() => void> = [];
afterEach(() => {
  for (const unmount of mounted.splice(0)) unmount();
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

function makeAgent(overrides: Partial<AgentHostAgent> = {}): AgentHostAgent {
  return {
    id: "agent-1",
    name: "Analyst",
    description: "Analyzes data",
    icon: null,
    enabled: true,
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
  agent?: AgentHostAgent;
  conversation?: Partial<RegisteredConversation>;
  availableSkills?: AgentAvailableSkill[] | null;
  showStarterPrompts?: boolean;
} = {}) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const state = reactive({
    conversation: makeConversation(options.conversation),
    draft: "",
    referencedSkills: [] as AgentReferencedSkills,
  });
  const send = vi.fn(async (_text: string, _attachments?: unknown, _referencedSkills?: unknown) => {
    state.conversation.pendingInput = _text;
    state.conversation.sending = true;
    return "session-1";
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
  const app = createApp(() => h(AgentChat, {
    conversation: state.conversation,
    actions,
    artifacts,
    agent: options.agent ?? makeAgent(),
    labels: LABELS,
    draftScope: "test",
    showStarterPrompts: options.showStarterPrompts ?? false,
    availableSkills: options.availableSkills,
    draft: state.draft,
    "onUpdate:draft": (value: string | undefined) => { state.draft = value ?? ""; },
    referencedSkills: state.referencedSkills,
    "onUpdate:referencedSkills": (value: AgentReferencedSkills | undefined) => { state.referencedSkills = value ?? []; },
  }));
  app.mount(host);
  mounted.push(() => {
    app.unmount();
    host.remove();
  });
  return { host, state, send };
}

async function settle(times = 2) {
  for (let index = 0; index < times; index++) await nextTick();
  await new Promise(resolve => setTimeout(resolve, 0));
}

function userMessage(id: string, text: string, referencedSkills?: AgentReferencedSkills): AgentSessionMessageRecord {
  return {
    id,
    runId: null,
    messageSeq: 1,
    contextSeq: 1,
    message: { role: "user", content: text, timestamp: 1, ...(referencedSkills ? { referencedSkills } : {}) },
  } as unknown as AgentSessionMessageRecord;
}

describe("conversation skill hints and message chips", () => {
  it("shows only non-preloaded intent skills beside starter prompts, inserts a chip without sending, and passes it with the first send", async () => {
    const { host, state, send } = mountChat({
      agent: makeAgent({ starterPrompts: ["Summarize revenue"] }),
      availableSkills: [PRELOADED, INTERNAL, ANALYSIS],
      showStarterPrompts: true,
    });
    await settle();

    expect([...host.querySelectorAll(".skill-hint-pill")].map(button => button.textContent)).toHaveLength(1);
    expect(host.querySelector(".skill-hint-pill")?.textContent).toContain("Deep analysis");
    expect(host.querySelector(".skill-hint-pill")?.getAttribute("data-tooltip")).toBe("Analyze deeply");
    expect(host.querySelector(".starter-prompt")?.textContent).toBe("Summarize revenue");

    host.querySelector<HTMLButtonElement>(".skill-hint-pill")!.click();
    await settle();
    const textarea = host.querySelector<HTMLTextAreaElement>("textarea")!;
    expect(state.referencedSkills).toMatchObject([{ title: "Deep analysis" }]);
    expect(document.activeElement).toBe(textarea);
    expect(send).not.toHaveBeenCalled();

    textarea.value = "Analyze the pipeline";
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
    await settle();
    host.querySelector<HTMLFormElement>("form.composer")!.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
    await settle();

    expect(send).toHaveBeenCalledTimes(1);
    expect(send.mock.calls[0]?.[0]).toBe("Analyze the pipeline");
    expect(send.mock.calls[0]?.[2]).toEqual([ANALYSIS.skill]);
    expect(host.querySelector(".skill-hints")).toBeNull();
  });

  it("shows at most six non-preloaded intent hints while the composer's menu lists every skill, intent first", async () => {
    const extras = Array.from({ length: 7 }, (_, index) => availableSkill(`intent-${index}`, { title: `Intent ${index}` }));
    const { host } = mountChat({
      availableSkills: [INTERNAL, ANALYSIS, ...extras, PRELOADED],
      showStarterPrompts: true,
    });
    await settle();

    expect([...host.querySelectorAll(".skill-hint-pill")].map(pill => pill.textContent?.trim()))
      .toEqual(["/Deep analysis", "/Intent 0", "/Intent 1", "/Intent 2", "/Intent 3", "/Intent 4"]);
    host.querySelector<HTMLButtonElement>(".composer-skill-trigger")!.click();
    await settle();
    expect([...host.querySelectorAll(".skill-menu-option .skill-menu-title")].map(option => option.textContent)).toEqual([
      "/Deep analysis",
      ...extras.map(skill => `/${skill.title}`),
      `/${PRELOADED.title}`,
      `/${INTERNAL.title}`,
    ]);
  });

  it("renders history and optimistic chips, copies only the written text, and edit-refills only currently available references", async () => {
    const invalid = {
      skill: { namespace: { kind: "provider" as const, provider: "platform" }, name: "retired-skill" },
      title: "Retired skill",
    };
    const historyRefs: AgentReferencedSkills = [
      { skill: ANALYSIS.skill, title: "Old analysis title" },
      invalid,
    ];
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.spyOn(navigator, "clipboard", "get").mockReturnValue({ writeText } as unknown as Clipboard);
    const { host, state } = mountChat({
      availableSkills: [availableSkill("deep-analysis", { title: "Deep analysis", description: "Analyze deeply" }), OTHER],
      conversation: {
        sessionId: "session-1",
        messages: [userMessage("message-1", "Analyze quality", historyRefs)],
        pendingInput: "Check the latest batch",
        pendingInputSkills: [{ skill: OTHER.skill, title: OTHER.title }],
      },
    });
    await settle();

    const turns = [...host.querySelectorAll<HTMLElement>(".user-turn")];
    expect(turns).toHaveLength(2);
    expect(turns[0]!.querySelector(".user-bubble")?.textContent).toContain("Old analysis title");
    expect(turns[0]!.querySelector(".user-bubble")?.textContent).toContain("Analyze quality");
    expect(turns[0]!.querySelector(".user-bubble")?.textContent).toContain("Retired skill");
    expect(turns[1]!.querySelector(".user-bubble.pending")?.textContent).toContain("Data retrieval");
    expect(turns[1]!.querySelector(".user-bubble.pending")?.textContent).toContain("Check the latest batch");

    turns[0]!.querySelector<HTMLButtonElement>(".prompt-action[aria-label='Copy question']")!.click();
    await settle();
    expect(writeText).toHaveBeenCalledWith("Analyze quality");

    turns[0]!.querySelector<HTMLButtonElement>(".prompt-action[aria-label='Edit question']")!.click();
    await settle();
    expect(state.draft).toBe("Analyze quality");
    expect(state.referencedSkills).toHaveLength(1);
    expect(state.referencedSkills[0]).toMatchObject({ skill: ANALYSIS.skill, title: "Deep analysis" });
    expect(host.querySelector(".composer-skill-chips")?.textContent).toContain("Deep analysis");
    expect(document.activeElement).toBe(host.querySelector("textarea"));
  });

  it("edit-refills every history reference when the available list could not be read", async () => {
    const historyRefs: AgentReferencedSkills = [
      { skill: ANALYSIS.skill, title: "Deep analysis" },
      { skill: OTHER.skill, title: "Data retrieval" },
    ];
    const { host, state } = mountChat({
      availableSkills: null,
      conversation: { sessionId: "session-1", messages: [userMessage("message-1", "Analyze quality", historyRefs)] },
    });
    await settle();

    host.querySelector<HTMLButtonElement>(".user-turn .prompt-action[aria-label='Edit question']")!.click();
    await settle();
    expect(state.draft).toBe("Analyze quality");
    expect(state.referencedSkills).toEqual(historyRefs);
    expect(host.querySelector(".composer-skill-trigger")).toBeNull();
  });
});
