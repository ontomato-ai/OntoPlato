import { afterEach, describe, expect, it, vi } from "vitest";
import { createApp, h, nextTick, reactive } from "vue";
import type { AgentAvailableSkill } from "@ontomato/contracts/agent-runtime-skills";
import ShellComposer from "../components/ShellComposer.vue";

const LABELS = {
  placeholder: "Ask anything",
  send: "Send",
  stop: "Stop",
  skillMenu: "Skills",
  availableSkills: "Available skills",
  skillMenuEmpty: "No matching skills",
  skillSelected: "Selected",
  skillRequiresMessage: "Say what you want first.",
  skillLoadFailed: "Failed to load available skills.",
  removeSkill: (title: string) => `Remove ${title}`,
};

function availableSkill(name: string, overrides: Partial<AgentAvailableSkill> = {}): AgentAvailableSkill {
  return {
    skill: { namespace: { kind: "provider", provider: "platform" }, name },
    title: overrides.title ?? name.split("-").map(part => part[0]!.toUpperCase() + part.slice(1)).join(" "),
    description: overrides.description ?? `${name} description`,
    preload: overrides.preload ?? false,
    surface: overrides.surface ?? "intent",
    ...overrides,
  };
}

const INTENT = availableSkill("report-writer", { title: "Report writer", description: "Writes a report" });
const INTERNAL = availableSkill("report-trace", {
  title: "Report trace",
  description: "Internal report support",
  surface: "internal",
});
const OTHER = availableSkill("data-retrieval", { title: "Data retrieval", description: "Finds data" });

const mounted: Array<() => void> = [];
afterEach(() => {
  for (const unmount of mounted.splice(0)) unmount();
  document.body.innerHTML = "";
});

async function settle(times = 2) {
  for (let index = 0; index < times; index++) await nextTick();
  await new Promise(resolve => setTimeout(resolve, 0));
}

function mountComposer(initialAvailable: AgentAvailableSkill[] = [INTERNAL, INTENT, OTHER]) {
  const host = document.createElement("div");
  document.body.appendChild(host);
  const state = reactive({
    available: initialAvailable as AgentAvailableSkill[] | undefined,
    referencedSkills: [] as Array<{ skill: AgentAvailableSkill["skill"]; title?: string }>,
  });
  const sent: Array<{ text: string; skills: unknown }> = [];
  const app = createApp(() => h(ShellComposer, {
    busy: false,
    labels: LABELS,
    availableSkills: state.available,
    referencedSkills: state.referencedSkills,
    "onUpdate:referencedSkills": (value: typeof state.referencedSkills) => { state.referencedSkills = value ?? []; },
    onSend: (text: string, skills: unknown) => sent.push({ text, skills }),
  }));
  app.mount(host);
  mounted.push(() => {
    app.unmount();
    host.remove();
  });
  const input = () => host.querySelector<HTMLTextAreaElement>("textarea")!;
  async function type(value: string) {
    input().focus();
    input().value = value;
    input().setSelectionRange(value.length, value.length);
    input().dispatchEvent(new Event("input", { bubbles: true }));
    await settle();
  }
  function key(keyValue: string) {
    input().dispatchEvent(new KeyboardEvent("keydown", { key: keyValue, bubbles: true, cancelable: true }));
  }
  return { host, state, sent, input, type, key };
}

describe("composer skill references", () => {
  it("opens a prioritized searchable menu from slash, selects with the keyboard, and never duplicates a selected skill", async () => {
    const { host, state, input, type, key } = mountComposer();
    await settle();

    await type("/");
    expect(host.querySelector(".composer-skill-menu")).not.toBeNull();
    // Without a query the menu lists every mounted skill: intent ones first, the internal one after them.
    expect([...host.querySelectorAll(".skill-menu-option .skill-menu-title")].map(option => option.textContent))
      .toEqual(["/Report writer", "/Data retrieval", "/Report trace"]);

    await type("/rep");
    const options = [...host.querySelectorAll<HTMLElement>(".skill-menu-option")];
    expect(options).toHaveLength(2);
    // The intent surface comes first even when the internal skill was listed first by the host.
    expect(options[0]!.textContent).toContain("Report writer");
    expect(options[1]!.textContent).toContain("Report trace");
    expect(options[0]!.textContent).toContain("Writes a report");

    key("ArrowDown");
    key("ArrowUp");
    key("Enter");
    await settle();

    expect(input().value).toBe("");
    expect(document.activeElement).toBe(input());
    expect(host.querySelector(".composer-skill-menu")).toBeNull();
    expect(state.referencedSkills).toHaveLength(1);
    expect(state.referencedSkills[0]).toMatchObject({ title: "Report writer" });
    expect(host.querySelector(".composer-skill-chips")?.textContent).toContain("Report writer");

    host.querySelector<HTMLButtonElement>(".composer-skill-trigger")!.click();
    await settle();
    const selected = [...host.querySelectorAll<HTMLButtonElement>(".skill-menu-option")]
      .find(option => option.textContent?.includes("Report writer"));
    expect(selected?.classList.contains("selected")).toBe(true);
    expect(selected?.textContent).toContain("Selected");
    selected!.click();
    await settle();
    expect(state.referencedSkills).toHaveLength(1);

    host.querySelector<HTMLButtonElement>(".skill-chip-remove")!.click();
    await settle();
    expect(state.referencedSkills).toEqual([]);
  });

  it("removes the slash fragment while preserving surrounding text, removes the last chip on leading Backspace, and blocks a chip-only send gently", async () => {
    const { host, state, sent, input, type, key } = mountComposer([INTENT]);
    await type("Please /rep now");
    // Put the caret at the end of the slash token rather than at the end of the sentence.
    input().setSelectionRange(11, 11);
    input().dispatchEvent(new Event("input", { bubbles: true }));
    await settle();
    expect(host.querySelector(".composer-skill-menu")).not.toBeNull();

    key("Enter");
    await settle();
    expect(input().value).toBe("Please  now");
    expect(input().selectionStart).toBe(7);
    expect(state.referencedSkills).toHaveLength(1);

    input().setSelectionRange(0, 0);
    key("Backspace");
    await settle();
    expect(state.referencedSkills).toEqual([]);

    await type("/");
    key("Enter");
    await settle();
    expect(state.referencedSkills).toHaveLength(1);
    host.querySelector<HTMLFormElement>("form.composer")!.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
    await settle();
    expect(sent).toEqual([]);
    expect(host.querySelector(".skill-message-hint")?.textContent).toBe("Say what you want first.");
    expect(host.querySelector<HTMLButtonElement>(".composer-button")?.disabled).toBe(false);

    await type("Analyze this page");
    host.querySelector<HTMLFormElement>("form.composer")!.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
    await settle();
    expect(sent).toHaveLength(1);
    expect(sent[0]!.text).toBe("Analyze this page");
    expect(sent[0]!.skills).toEqual([INTENT.skill]);
    expect(state.referencedSkills).toEqual([]);
  });

  it("does not guess an empty menu while the available list is still loading", async () => {
    const { host, state, type } = mountComposer();
    state.available = undefined;
    await type("/");
    expect(host.querySelector(".composer-skill-menu")).toBeNull();

    state.available = [INTERNAL, INTENT, OTHER];
    await settle();
    expect(host.querySelector(".composer-skill-menu")).not.toBeNull();
    expect(host.querySelector(".skill-menu-option")?.textContent).toContain("Report writer");
  });

  it("searches descriptions and names, selects with Tab, and Escape dismisses the menu without deleting the query", async () => {
    const { host, state, input, type, key } = mountComposer();
    await type("/support");
    const internal = [...host.querySelectorAll<HTMLElement>(".skill-menu-option")]
      .find(option => option.textContent?.includes("Report trace"));
    expect(internal, "an internal skill can be found by its description even though it is not offered initially").toBeTruthy();

    key("Tab");
    await settle();
    expect(state.referencedSkills).toMatchObject([{ title: "Report trace" }]);
    expect(input().value).toBe("");

    host.querySelector<HTMLButtonElement>(".skill-chip-remove")!.click();
    await settle();
    await type("/retrieval");
    expect(host.querySelector(".composer-skill-menu")).not.toBeNull();
    key("Escape");
    await settle();
    expect(host.querySelector(".composer-skill-menu")).toBeNull();
    expect(input().value).toBe("/retrieval");
  });

  it("refreshes titles from a newly answered available list and drops references the new agent no longer offers", async () => {
    const { host, state, type, key } = mountComposer([INTENT]);
    await type("/");
    key("Enter");
    await settle();
    expect(state.referencedSkills[0]?.title).toBe("Report writer");

    state.available = [availableSkill("report-writer", { title: "Renamed writer", description: "Writes a report" }), OTHER];
    await settle();
    expect(state.referencedSkills).toHaveLength(1);
    expect(state.referencedSkills[0]?.title).toBe("Renamed writer");
    expect(host.querySelector(".composer-skill-chips")?.textContent).toContain("Renamed writer");

    state.available = [OTHER];
    await settle();
    expect(state.referencedSkills).toEqual([]);
    expect(host.querySelector(".composer-skill-chips")).toBeNull();
  });

  it("lists every mounted skill from the skill button without a query, intent first and uncapped", async () => {
    const intents = Array.from({ length: 7 }, (_, index) => availableSkill(`intent-${index}`, { title: `Intent ${index}` }));
    const internals = [
      availableSkill("internal-a", { title: "Internal A", surface: "internal" }),
      availableSkill("internal-b", { title: "Internal B", surface: "internal", preload: true }),
    ];
    const { host } = mountComposer([internals[0]!, ...intents, internals[1]!]);
    await settle();

    host.querySelector<HTMLButtonElement>(".composer-skill-trigger")!.click();
    await settle();
    expect([...host.querySelectorAll(".skill-menu-option .skill-menu-title")].map(option => option.textContent)).toEqual([
      ...intents.map(skill => `/${skill.title}`),
      "/Internal A",
      "/Internal B",
    ]);
  });

  it("keeps the reader's chips when the available list is re-read and that read fails", async () => {
    const { host, state, sent, type, key } = mountComposer([INTENT, OTHER]);
    await type("/");
    key("Enter");
    await settle();
    expect(state.referencedSkills).toMatchObject([{ title: "Report writer" }]);

    // A language switch re-reads the list (`undefined` while pending), and the read fails (`null`).
    state.available = undefined;
    await settle();
    expect(state.referencedSkills).toMatchObject([{ title: "Report writer" }]);
    state.available = null as never;
    await settle();
    expect(state.referencedSkills).toMatchObject([{ skill: INTENT.skill, title: "Report writer" }]);
    expect(host.querySelector(".composer-skill-chips")?.textContent).toContain("Report writer");

    // A failed read is not an empty answer: show the failure alert, omit the skill menu, and let ordinary chat go.
    const failureNotice = host.querySelector(".skill-load-failed");
    expect(failureNotice?.getAttribute("role")).toBe("alert");
    expect(failureNotice?.textContent).toContain("Failed to load available skills.");
    expect(host.querySelector(".composer-skill-trigger")).toBeNull();
    await type("/");
    expect(host.querySelector(".composer-skill-menu")).toBeNull();
    await type("Analyze this page");
    host.querySelector<HTMLFormElement>("form.composer")!.dispatchEvent(new Event("submit", { cancelable: true, bubbles: true }));
    await settle();
    expect(sent).toEqual([{ text: "Analyze this page", skills: [INTENT.skill] }]);

    // Only an answered list clears the failure alert and prunes chips.
    await type("/");
    state.available = [INTENT];
    await settle();
    expect(host.querySelector(".skill-load-failed")).toBeNull();
    key("Enter");
    await settle();
    state.available = [OTHER];
    await settle();
    expect(state.referencedSkills).toEqual([]);
  });

  it("hides the skill trigger and shows no failure alert when the answered list is empty", async () => {
    const { host } = mountComposer([]);
    await settle();
    expect(host.querySelector(".composer-skill-trigger")).toBeNull();
    expect(host.querySelector(".skill-load-failed")).toBeNull();
  });
});

describe("page entry skill-reference restoration", () => {
  it("passes references to the counter and leaves chips picked while the failed send was on its way", async () => {
    const { effectScope, ref } = await import("vue");
    const { usePageEntrySender } = await import("../page-entry-sender");
    const skill = { skill: INTENT.skill, title: INTENT.title };
    const newer = { skill: OTHER.skill, title: OTHER.title };
    let rejectSend!: (reason: unknown) => void;
    const ask = vi.fn(() => new Promise<boolean>((_resolve, reject) => { rejectSend = reject; }));
    const scope = effectScope();
    const sender = scope.run(() => usePageEntrySender({
      counter: () => ({ ask } as never),
      agentId: ref("agent-1"),
      page: () => "/reports",
      pageSkill: () => undefined,
    }))!;

    sender.referencedSkills.value = [skill];
    const pending = sender.submit("Analyze this", { referencedSkills: [skill.skill] });
    expect(ask).toHaveBeenCalledWith("agent-1", "Analyze this", "/reports", undefined, undefined, [skill.skill]);
    // The composer clears its accepted submission immediately; while the send is still failing later, the reader chooses another chip.
    sender.referencedSkills.value = [newer];
    rejectSend(new TypeError("Failed to fetch"));
    await expect(pending).resolves.toBe(false);

    expect(sender.referencedSkills.value).toEqual([newer]);
    expect(sender.draft.value).toBe("Analyze this");
    scope.stop();
  });

  it("gives a failed send back only into a box the reader has not started rewriting", async () => {
    const { effectScope, ref } = await import("vue");
    const { usePageEntrySender } = await import("../page-entry-sender");
    const skill = { skill: INTENT.skill, title: INTENT.title };
    const pendingSends: Array<(reason: unknown) => void> = [];
    const ask = vi.fn(() => new Promise<boolean>((_resolve, reject) => { pendingSends.push(reject); }));
    const scope = effectScope();
    const sender = scope.run(() => usePageEntrySender({
      counter: () => ({ ask } as never),
      agentId: ref("agent-1"),
      page: () => "/reports",
      pageSkill: () => undefined,
    }))!;

    // Untouched: the failed text and its chip come back together.
    sender.draft.value = "Analyze this";
    sender.referencedSkills.value = [skill];
    let pending = sender.submit("Analyze this", { referencedSkills: [skill.skill] });
    sender.referencedSkills.value = [];
    pendingSends.shift()!(new TypeError("Failed to fetch"));
    await expect(pending).resolves.toBe(false);
    expect(sender.draft.value).toBe("Analyze this");
    expect(sender.referencedSkills.value).toEqual([skill]);

    // Rewritten meanwhile: neither the old text nor its chip replaces the new draft.
    pending = sender.submit("Analyze this", { referencedSkills: [skill.skill] });
    sender.referencedSkills.value = [];
    sender.draft.value = "A different question";
    pendingSends.shift()!(new TypeError("Failed to fetch"));
    await expect(pending).resolves.toBe(false);
    expect(sender.draft.value).toBe("A different question");
    expect(sender.referencedSkills.value).toEqual([]);
    scope.stop();
  });

  it("keeps a draft begun while an accepted send was on its way", async () => {
    const { effectScope, ref } = await import("vue");
    const { usePageEntrySender } = await import("../page-entry-sender");
    const skill = { skill: INTENT.skill, title: INTENT.title };
    const newer = { skill: OTHER.skill, title: OTHER.title };
    let accept!: (value: boolean) => void;
    const ask = vi.fn(() => new Promise<boolean>((resolve) => { accept = resolve; }));
    const scope = effectScope();
    const sender = scope.run(() => usePageEntrySender({
      counter: () => ({ ask } as never),
      agentId: ref("agent-1"),
      page: () => "/reports",
      pageSkill: () => undefined,
    }))!;

    sender.draft.value = "Analyze this";
    sender.referencedSkills.value = [skill];
    const pending = sender.submit("Analyze this", { referencedSkills: [skill.skill] });
    sender.referencedSkills.value = [];
    sender.draft.value = "Next question";
    sender.referencedSkills.value = [newer];
    accept(true);
    await expect(pending).resolves.toBe(true);
    expect(sender.draft.value).toBe("Next question");
    expect(sender.referencedSkills.value).toEqual([newer]);
    scope.stop();
  });
});
