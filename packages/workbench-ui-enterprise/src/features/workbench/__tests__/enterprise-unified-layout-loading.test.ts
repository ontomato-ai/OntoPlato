import { defineComponent, h, markRaw, type Component, type PropType } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

vi.mock("vue-router", () => ({
  useRoute: () => ({ path: "/agents/chat", query: {} }),
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const { verifySession } = vi.hoisted(() => ({
  verifySession: vi.fn((): Promise<string> => new Promise(() => {})),
}));

vi.mock("../../auth", () => ({
  getApiKey: () => null,
  getToken: () => "token",
  getUserInfo: () => ({ userName: "admin" }),
  isAuthenticated: () => true,
  platformAuth: () => ({
    verifySession,
    expire: vi.fn(),
    requireLogin: vi.fn(),
    fetchUserByApiKey: vi.fn(),
    signOut: vi.fn(),
  }),
  setApiKey: vi.fn(),
}));

vi.mock("@ontomato/workbench-ui", () => ({
  ApiRequestError: class ApiRequestError extends Error {},
}));

vi.mock("@ontomato/workbench-ui/features/workbench", () => ({
  BusinessWorkbench: defineComponent({
    name: "BusinessWorkbench",
    props: { conversationPanel: [Object, Function] as PropType<Component> },
    render() { return h("div", this.conversationPanel ? [h(this.conversationPanel)] : []); },
  }),
}));

vi.mock("@ontomato/workbench-ui/composables/useTheme", () => ({
  useTheme: () => ({ toggleTheme: vi.fn() }),
}));

vi.mock("@ontomato/workbench-ui/i18n", () => ({
  workbenchI18n: () => ({ global: { t: (key: string) => key, locale: { value: "zh-CN" } } }),
  workbenchLanguage: () => ({ supported: ["zh-CN", "en"], switchEnabled: true }),
}));

vi.mock("@ontomato/foundation-ui/theme", async () => {
  const { ref } = await import("vue");
  return { useDarkMode: () => ref(false) };
});

import EnterpriseUnifiedLayout from "../EnterpriseUnifiedLayout.vue";

describe("EnterpriseUnifiedLayout loading placeholder", () => {
  it("renders the shared skeleton bar without spinner or visible loading text while session verification is pending", () => {
    const wrapper = mount(EnterpriseUnifiedLayout);

    const placeholder = wrapper.find("[data-panel-loading-placeholder]");
    expect(placeholder.exists()).toBe(true);
    expect(placeholder.find(".el-skeleton").exists()).toBe(true);
    expect(placeholder.text()).toBe("");
    expect(wrapper.find(".loading-spinner").exists()).toBe(false);
    expect(wrapper.find(".loading-screen").exists()).toBe(false);

    wrapper.unmount();
  });
});


it("mounts the conversation panel provided by the chat route after admission", async () => {
  verifySession.mockResolvedValueOnce("valid");
  const conversationPanel = markRaw(defineComponent(() => () => h("div", { "data-chat-pane": "" })));
  const wrapper = mount(EnterpriseUnifiedLayout, { props: { conversationPanel } });
  try {
    await flushPromises();
    expect(wrapper.find("[data-chat-pane]").exists()).toBe(true);
  } finally {
    wrapper.unmount();
  }
});
