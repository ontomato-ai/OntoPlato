import { flushPromises, mount } from "@vue/test-utils";
import { ref } from "vue";
import { createI18n } from "vue-i18n";
import { describe, expect, it, vi } from "vitest";
import { pageCounterKey, servePageComposerKey, type AgentHostAgent, type PageComposerExpand, type PageCounter } from "@ontomato/agent-shell-ui";
import type { PageSkillContext } from "@ontomato/contracts/page-context";
import type { ProductProjection } from "@ontomato/contracts/product-panels";
import type { PanelContext } from "@ontomato/panel-runtime/core/context";
import { panelContextKey, projectionKey } from "@ontomato/panel-runtime/core/context";
import ConversationEntry from "../../../apps-sdk/src/base/ConversationEntry.vue";
import en from "@ontomato/platform-core/locales/en";

/*
 * The inline conversation entry's agent picker: the generic entry draws the standard pill picker, and a page whose own
 * composer skin differs (the platform home's) supplies its picker through the `#agent-picker` slot instead — the entry
 * keeps no variant of its own.
 *
 * One judgment serves every composer of the page (overall design "Applications and shells"): the inline entry reads the
 * same page candidates the foot composer reads — through the placement the panel instance is the page of — so an entry
 * naming the page's default or a preset resolves here exactly as it would at the page's foot, and is refused here only
 * when it would be refused there.
 */

const i18n = createI18n({ legacy: false, locale: "en", messages: { en } });
const regular: AgentHostAgent = { id: "agent-regular", name: "Regular assistant", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } };
const governor: AgentHostAgent = { id: "agent-governance", name: "Governance", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } };

/** The placement of the registered page this panel instance is shown as, as the host derives it from the use relation. */
const placement: PageSkillContext = {
  applicationId: "home", entryKey: "home", pageKey: "home", useId: "home", panelId: "panel-home", path: "/home", memberPath: [],
};

const projection: ProductProjection = {
  id: "proj-composer",
  domainId: "d",
  ownerId: "o",
  name: "Quick ask",
  description: "",
  visibility: "domain",
  revision: 1,
  editable: true,
  createdAt: "",
  updatedAt: "",
  componentId: "@ontomato/sdk:ConversationEntry",
  inputs: {},
  outputs: {},
  data: {},
  config: { presentation: "inline" },
};

type PageCounterAsk = PageCounter["ask"];
function askMock(implementation?: PageCounterAsk) {
  return implementation
    ? vi.fn<Parameters<PageCounterAsk>, ReturnType<PageCounterAsk>>(implementation)
    : vi.fn<Parameters<PageCounterAsk>, ReturnType<PageCounterAsk>>();
}

function counter(ask: PageCounterAsk = askMock()): PageCounter {
  return {
    agents: vi.fn(async () => [regular, governor]),
    pageAgents: vi.fn(async () => ({ agents: [regular, governor], defaultAgentId: regular.id })),
    preferredAgentId: ref(null),
    ask,
  };
}

function mountEntry(
  slots: Record<string, string>,
  options: {
    ask?: PageCounterAsk;
    served?: PageComposerExpand[];
    pageSkill?: PageSkillContext | null;
    counter?: ReturnType<typeof counter>;
    projectionOverride?: ProductProjection;
  } = {},
) {
  const served = options.served ?? [];
  const pageSkill = options.pageSkill === undefined ? placement : options.pageSkill;
  const usedCounter = options.counter ?? counter(options.ask);
  const wrapper = mount(ConversationEntry, {
    props: { presentation: "inline" },
    slots,
    global: {
      plugins: [i18n],
      provide: {
        [panelContextKey as symbol]: {
          t: (key: string) => key,
          instance: {
            pageSkill,
            pageContext: ref({ pageKey: "home", url: "/home", label: "Home", selection: [] }),
          },
        } as unknown as PanelContext,
        [projectionKey as symbol]: { slot: "askInline", projection: options.projectionOverride ?? projection },
        [pageCounterKey as symbol]: usedCounter,
        [servePageComposerKey as symbol]: (expand: PageComposerExpand) => {
          served.push(expand);
          return () => void served.splice(served.indexOf(expand), 1);
        },
      },
    },
  });
  return { wrapper, counter: usedCounter };
}

describe("the inline conversation entry's agent picker", () => {
  it("draws the standard pill picker when the page supplies none", async () => {
    const { wrapper } = mountEntry({});
    await flushPromises();
    expect(wrapper.find(".agent-switch.pill").exists()).toBe(true);
    expect(wrapper.text()).toContain(regular.name);
    wrapper.unmount();
  });

  it("draws the page's own picker instead, with its agents, current agent, label and way to choose", async () => {
    const { wrapper } = mountEntry({
      "agent-picker": `<template #agent-picker="{ agents, agentId, label, select }">
        <button type="button" class="page-own-picker" @click="select(agents[1].id)">{{ label }}|{{ agentId }}|{{ agents.length }}</button>
      </template>`,
    });
    await flushPromises();
    expect(wrapper.find(".agent-switch").exists()).toBe(false);
    const own = wrapper.get("button.page-own-picker");
    expect(own.text()).toBe("Agent|agent-regular|2");
    await own.trigger("click");
    await flushPromises();
    expect(wrapper.get("button.page-own-picker").text()).toBe("Agent|agent-governance|2");
    wrapper.unmount();
  });

  it("refuses a sibling entry whose target agent is unavailable without prefilling, switching, or submitting", async () => {
    const ask = askMock();
    const served: PageComposerExpand[] = [];
    const { wrapper } = mountEntry({}, { ask, served });
    await flushPromises();
    expect(served).toHaveLength(1);

    await served[0]!({ target: { kind: "id", id: "missing-agent" }, prefill: "Do not send", submit: true });
    await flushPromises();

    expect(wrapper.get("textarea").element.value).toBe("");
    expect(wrapper.text()).toContain(regular.name);
    expect(wrapper.get('[role="alert"]').text()).toBe(en.assistant.pageAgentUnavailable);
    expect(wrapper.emitted("error")?.[0]?.[0]).toBeInstanceOf(Error);
    expect(ask).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("keeps the inline draft and shows exactly one localized network failure without emitting a duplicate error", async () => {
    const ask = askMock(async () => { throw new TypeError("Failed to fetch"); });
    const { wrapper } = mountEntry({}, { ask });
    await flushPromises();
    const text = "Ask from the inline composer";
    const textarea = wrapper.get("textarea");
    textarea.setValue(text);
    await flushPromises();

    textarea.trigger("keydown", { key: "Enter" });
    await flushPromises();

    expect(ask).toHaveBeenCalledTimes(1);
    expect(wrapper.findAll("[data-error-display]")).toHaveLength(1);
    expect(wrapper.find(".fui-error-display-headline").text()).toBe(en.assistant.sendNetworkUnreachable);
    expect(wrapper.text()).not.toContain("Failed to fetch");
    expect(wrapper.get("textarea").element.value).toBe(text);
    expect(wrapper.emitted("error")).toBeUndefined();
    wrapper.unmount();
  });

  it("keeps an unrelated inline draft when a sibling entry programmatically sends another message", async () => {
    const ask = askMock(async () => true);
    const served: PageComposerExpand[] = [];
    const { wrapper } = mountEntry({}, { ask, served });
    await flushPromises();
    const handwritten = "Draft the reader is still writing";
    const textarea = wrapper.get("textarea");
    textarea.setValue(handwritten);
    await flushPromises();

    await served[0]!({ target: { kind: "page-default" }, prefill: "Send this entry", submit: true });
    await flushPromises();

    expect(ask).toHaveBeenCalledWith(regular.id, "Send this entry", undefined, {
      submit: true, newSession: false, pageSkill: placement,
    });
    expect(wrapper.get("textarea").element.value).toBe(handwritten);
    wrapper.unmount();
  });

});

/*
 * What the personal workspace regression reported: a page whose entries name the page's default agent opened them
 * against no candidates at all, so every one of them was refused even while the picker itself already showed that very
 * agent. The inline composer is the page's composer: it reads the page's candidates with the page's own placement and
 * resolves the same entries the foot composer resolves.
 */
describe("the inline conversation entry sharing the page's agent judgment", () => {
  const picker = `<template #agent-picker="{ agentId }"><span class="shown-agent">{{ agentId }}</span></template>`;

  it("reads the page's candidates through the instance's placement, as the foot composer does", async () => {
    const used = counter();
    const { wrapper } = mountEntry({ "agent-picker": picker }, { counter: used });
    await flushPromises();

    expect(used.pageAgents).toHaveBeenCalledTimes(1);
    expect(used.pageAgents).toHaveBeenCalledWith(placement);
    expect(used.agents).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("starts on the page's registered default rather than the counter's remembered agent", async () => {
    const used = {
      ...counter(),
      preferredAgentId: ref(governor.id),
    };
    const { wrapper } = mountEntry({ "agent-picker": picker }, { counter: used });
    await flushPromises();

    expect(wrapper.get(".shown-agent").text()).toBe(regular.id);
    wrapper.unmount();
  });

  it("resolves a sibling entry naming the page's default to the page's default agent", async () => {
    const served: PageComposerExpand[] = [];
    const { wrapper } = mountEntry({ "agent-picker": picker }, { served });
    await flushPromises();

    await served[0]!({ target: { kind: "page-default" }, prefill: "Adjust my workspace" });
    await flushPromises();

    expect(wrapper.get(".shown-agent").text()).toBe(regular.id);
    expect(wrapper.get("textarea").element.value).toBe("Adjust my workspace");
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("resolves a sibling entry naming a preset through the page's preset mapping", async () => {
    const used = counter();
    used.pageAgents = vi.fn(async () => ({
      agents: [regular, governor],
      defaultAgentId: regular.id,
      presetAgentIds: { "knowledge-governance": governor.id },
    }));
    const served: PageComposerExpand[] = [];
    const { wrapper } = mountEntry({ "agent-picker": picker }, { served, counter: used });
    await flushPromises();

    await served[0]!({ target: { kind: "preset", agentKind: "knowledge-governance" }, prefill: "Review the pending knowledge" });
    await flushPromises();

    expect(wrapper.get(".shown-agent").text()).toBe(governor.id);
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
    wrapper.unmount();
  });

  it("still refuses an entry whose target is no candidate of this page, without substituting another agent", async () => {
    const served: PageComposerExpand[] = [];
    const ask = vi.fn();
    const { wrapper } = mountEntry({ "agent-picker": picker }, { served, ask });
    await flushPromises();

    // The page's default exists but the entry names a stranger: no silent fallback to the current or default agent.
    await served[0]!({ target: { kind: "page-default" }, prefill: "Fine" });
    await flushPromises();
    expect(wrapper.find('[role="alert"]').exists()).toBe(false);
    await served[0]!({ target: { kind: "preset", agentKind: "stranger" }, prefill: "Not sent", submit: true });
    await flushPromises();

    expect(wrapper.get('[role="alert"]').text()).toBe(en.assistant.pageAgentUnavailable);
    expect(wrapper.get("textarea").element.value).toBe("Fine");
    expect(ask).not.toHaveBeenCalled();
    wrapper.unmount();
  });

  it("hands a submitted entry the page's placement like the foot composer's send", async () => {
    const ask = vi.fn();
    const served: PageComposerExpand[] = [];
    const { wrapper } = mountEntry({}, { ask, served });
    await flushPromises();

    await served[0]!({ target: { kind: "page-default" }, prefill: "Adjust my workspace", submit: true, newSession: true });
    await flushPromises();

    expect(ask).toHaveBeenCalledTimes(1);
    expect(ask).toHaveBeenCalledWith(regular.id, "Adjust my workspace", undefined, {
      submit: true, newSession: true, pageSkill: placement,
    });
    wrapper.unmount();
  });

  it("offers the counter's whole list where the panel is no registered page", async () => {
    const used = counter();
    const { wrapper } = mountEntry({ "agent-picker": picker }, { counter: used, pageSkill: null });
    await flushPromises();

    expect(used.pageAgents).not.toHaveBeenCalled();
    expect(used.agents).toHaveBeenCalledTimes(1);
    expect(wrapper.get(".shown-agent").text()).toBe(regular.id);
    wrapper.unmount();
  });

  it("keeps entry parameters including preview when retrying exact restored text, and drops them if edited or retargeted", async () => {
    const ask = askMock();
    const served: PageComposerExpand[] = [];
    const { wrapper } = mountEntry({ "agent-picker": picker }, { ask, served });
    await flushPromises();

    ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await served[0]!({
      target: { kind: "page-default" }, prefill: "Preview this workspace", submit: true, newSession: true, preview: true,
    });
    await flushPromises();

    expect(ask).toHaveBeenCalledWith(regular.id, "Preview this workspace", undefined, {
      submit: true, newSession: true, preview: true, pageSkill: placement,
    });
    expect(wrapper.get("textarea").element.value).toBe("Preview this workspace");
    expect(wrapper.find('[data-error-code="NETWORK_UNREACHABLE"]').exists()).toBe(true);

    // Retrying the exact restored text keeps submit, newSession, preview, and pageSkill intact.
    ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(ask).toHaveBeenCalledTimes(2);
    expect(ask).toHaveBeenLastCalledWith(regular.id, "Preview this workspace", undefined, {
      submit: true, newSession: true, preview: true, pageSkill: placement,
    });
    expect(wrapper.get("textarea").element.value).toBe("Preview this workspace");

    // Editing the restored text (even while keeping the entry text as a substring) drops the entry binding
    // permanently — even if the edited send fails and the user later re-enters the original text.
    await wrapper.get("textarea").setValue("Do not Preview this workspace");
    ask.mockRejectedValueOnce(new TypeError("Failed to fetch"));
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(ask).toHaveBeenCalledTimes(3);
    expect(ask).toHaveBeenLastCalledWith(regular.id, "Do not Preview this workspace", undefined);

    await wrapper.get("textarea").setValue("Preview this workspace");
    ask.mockResolvedValueOnce(true);
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(ask).toHaveBeenCalledTimes(4);
    expect(ask).toHaveBeenLastCalledWith(regular.id, "Preview this workspace", undefined);
    wrapper.unmount();
  });

  it("does not write an in-flight failed entry's error or draft into another agent's composer", async () => {
    let rejectFirst!: (reason: unknown) => void;
    const ask = askMock(() => new Promise<boolean>((_resolve, reject) => { rejectFirst = reject; }));
    const served: PageComposerExpand[] = [];
    const selectablePicker = `<template #agent-picker="{ agents, agentId, select }">
      <span class="shown-agent">{{ agentId }}</span>
      <button v-for="one in agents" :key="one.id" type="button" :data-pick="one.id" @click="select(one.id)">{{ one.id }}</button>
    </template>`;
    const { wrapper } = mountEntry({ "agent-picker": selectablePicker }, { ask, served });
    await flushPromises();

    const pending = served[0]!({
      target: { kind: "id", id: regular.id }, prefill: "Draft for regular", submit: true, newSession: true,
    });
    await flushPromises();
    expect(wrapper.get(".shown-agent").text()).toBe(regular.id);

    // Switch to governor while regular's auto-submit is still pending, then let regular fail.
    await wrapper.get(`[data-pick="${governor.id}"]`).trigger("click");
    await flushPromises();
    expect(wrapper.get(".shown-agent").text()).toBe(governor.id);

    rejectFirst(new TypeError("Failed to fetch"));
    await pending;
    await flushPromises();

    expect(wrapper.find("[data-error-display]").exists()).toBe(false);
    expect(wrapper.get("textarea").element.value).toBe("");

    ask.mockResolvedValueOnce(true);
    await wrapper.get("textarea").setValue("Governor question");
    await wrapper.get("form").trigger("submit");
    await flushPromises();
    expect(ask).toHaveBeenLastCalledWith(governor.id, "Governor question", undefined);
    wrapper.unmount();
  });
});
