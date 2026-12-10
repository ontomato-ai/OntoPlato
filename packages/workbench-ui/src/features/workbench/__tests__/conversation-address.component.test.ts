import { afterEach, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { defineComponent, h, markRaw, onMounted, type PropType } from "vue";
import { AgentShell } from "@ontomato/agent-shell-ui";
import { pilotPageKey, platformPageAccessKey } from "@ontomato/platform-shell";
import { workbenchI18n } from "@ontomato/platform-core/i18n";
import type { RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { ontologyServiceAccessKey, openOntologyServiceAccess } from "../../../app/ontology-service";
import BusinessWorkbench from "../components/BusinessWorkbench.vue";
import { displayOf } from "./shell";

/*
 * A page of an application's conversation shell may open that conversation's entry with a session and itself beside it
 * (a feedback record's diagnosis). That address is the conversation, not a page beside it: the browser goes there, the
 * named session opens, and the page that asked stays beside it as the reader left it — from full width or from beside.
 */
vi.mock("@ontomato/agent-shell-ui", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@ontomato/agent-shell-ui")>()),
  useSessionRunFeed: () => {},
}));
vi.mock("../api", () => ({ getWorkbenchAppearance: async () => ({ brand: { name: "", logo: "", subtitle: "" } }) }));
vi.mock("@ontomato/platform-core/assistant-host", async () => {
  const { assistantHostDouble } = await import("./host-double");
  return {
    createAssistantClient: () => assistantHostDouble(),
    createAssistantFeedback: () => undefined,
    createPanelOperationSettings: () => undefined,
  };
});
vi.mock("../components/DatasetActions.vue", () => ({ default: { template: "<div />" } }));
vi.mock("../components/WorkbenchAppearanceDialog.vue", () => ({ default: { template: "<div />" } }));

const conversationPath = "/ops/diagnosis";
const pagePath = "/ops/feedback";
const first = "11111111-1111-4111-8111-111111111111";
const second = "22222222-2222-4222-8222-222222222222";

const wrappers: VueWrapper[] = [];
afterEach(() => {
  wrappers.splice(0).forEach(wrapper => wrapper.unmount());
});

/** The conversation member as the shell drives it: it opens the session it is asked for and reports it. */
const ConversationMember = markRaw(defineComponent({
  emits: ["ready", "state"],
  setup(_props, { emit, expose }) {
    let state: Record<string, RuntimeJsonValue> = { status: "ready", sessionId: null, sessionTarget: null, requestedSessionId: null };
    expose({
      applyState(patch: Record<string, RuntimeJsonValue>) {
        const requested = patch.requestedSessionId;
        state = typeof requested === "string"
          ? { ...state, requestedSessionId: requested, sessionId: requested, sessionTarget: { className: "platform:AgentSession", primaryKey: requested } }
          : { ...state, ...patch };
        emit("state", state);
      },
      invoke: async () => undefined,
    });
    onMounted(() => {
      emit("state", state);
      emit("ready", true);
    });
    return () => h("div");
  },
}));

async function openFeedbackPage() {
  const view = { render: () => null };
  const router = createRouter({ history: createMemoryHistory(), routes: [
    { path: conversationPath, component: view }, { path: pagePath, component: view },
  ] });
  await router.push(pagePath);
  let opens: ((address: string) => void) | null = null;
  const mounts: string[] = [];
  const page = defineComponent({
    props: { address: { type: String, required: true }, navigate: { type: Function as PropType<(address: string) => void>, required: true } },
    setup(props) {
      opens = props.navigate;
      onMounted(() => mounts.push(props.address));
      return () => h("div", "User feedback");
    },
  });
  const wrapper = mount(BusinessWorkbench, {
    props: {
      defaultLogo: "", defaultBrandName: "Quality diagnosis", conversationPath, conversationPanel: ConversationMember,
      features: [{ id: "user-feedback", label: "User feedback", icon: "diagnosis", availability: "page", listed: true,
        withConversation: true, scrollsItself: true, address: pagePath }],
    },
    global: { plugins: [workbenchI18n(), ElementPlus, router], provide: {
      [ontologyServiceAccessKey as symbol]: openOntologyServiceAccess,
      [platformPageAccessKey as symbol]: () => true,
      // The assembly's pages beside this conversation: the feedback page, by its own navigation; never the conversation.
      [pilotPageKey as symbol]: (setPage: (address: string) => void) => (address: string) => address.split("?")[0] === pagePath
        ? { id: "panel-application", instance: pagePath, component: page, props: { address, navigate: setPage } }
        : null,
    } },
  });
  wrappers.push(wrapper);
  await flushPromises();
  return {
    router, wrapper, mounts,
    async diagnose(sessionId: string) {
      opens!(`${conversationPath}?sessionId=${sessionId}&page=${encodeURIComponent(pagePath)}`);
      await flushPromises();
    },
    session: () => wrapper.findComponent(AgentShell).props("sessionId"),
  };
}

it("opens each diagnosis session a page asks for, keeping that page beside the conversation", async () => {
  const feedback = await openFeedbackPage();
  const display = displayOf(feedback.wrapper);
  expect(display.page.value?.address).toBe(pagePath);
  expect(display.view.value).toBe("full");

  await feedback.diagnose(first);
  expect(feedback.router.currentRoute.value.path).toBe(conversationPath);
  expect(feedback.router.currentRoute.value.query).toEqual({ sessionId: first, page: pagePath });
  await vi.waitFor(() => expect(feedback.session()).toBe(first));
  expect(display.page.value?.address).toBe(pagePath);
  expect(display.view.value).toBe("side");

  await feedback.diagnose(second);
  expect(feedback.router.currentRoute.value.query).toEqual({ sessionId: second, page: pagePath });
  await vi.waitFor(() => expect(feedback.session()).toBe(second));
  expect(display.page.value?.address).toBe(pagePath);
  expect(display.view.value).toBe("side");
  expect(feedback.mounts).toEqual([pagePath]);
});
