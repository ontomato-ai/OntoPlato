import { platformRoutes } from "@ontomato/platform-shell/routes";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createMemoryHistory, createRouter } from "vue-router";
import { mount } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { pilotPageKey, platformPageAccessKey, type PilotPage } from "@ontomato/platform-shell";
import { workbenchI18n } from "@ontomato/platform-core/i18n";

import BusinessWorkbench from "../components/BusinessWorkbench.vue";
import { displayOf } from "./shell";

/*
 * A personal board beside a conversation is a page, and what its reader chose in it rides on the message: the page
 * context the conversation sends carries the board tab. The personal workspace panel reports that selection, so the page
 * reads it here; what the board draws is the panel's own tests.
 */
const i18n = workbenchI18n();
const agents = vi.hoisted(() => [{ id: "11111111-1111-4111-8111-111111111111", name: "Sales", description: "", icon: null, enabled: true, applicationId: "agents", attachments: { files: true, images: true } }]);

// The shell is the real one; only the list notice stream, which needs a live host, stays out.
vi.mock("@ontomato/agent-shell-ui", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@ontomato/agent-shell-ui")>()),
  useSessionRunFeed: () => {},
}));
vi.mock("../api", () => ({ getWorkbenchAppearance: async () => ({ brand: { name: "", logo: "", subtitle: "" } }) }));
vi.mock("@ontomato/platform-core/assistant-host", async () => {
  const { assistantHostDouble } = await import("./host-double");
  return {
    createAssistantClient: () => assistantHostDouble({ agents }),
    createAssistantFeedback: () => undefined,
    createPanelOperationSettings: () => undefined,
  };
});
vi.mock("../components/DatasetActions.vue", () => ({ default: { template: "<div />" } }));
vi.mock("../components/WorkbenchAppearanceDialog.vue", () => ({ default: { template: "<div />" } }));

const wrappers: ReturnType<typeof mount>[] = [];
afterEach(() => {
  wrappers.splice(0).forEach((wrapper) => wrapper.unmount());
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

async function openBoard(page: string) {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [{ ...platformRoutes.chat, component: { render: () => null } }, { path: "/home", component: { render: () => null } }],
  });
  await router.push({ path: platformRoutes.chat.path, query: { page } });
  const wrapper = mount(BusinessWorkbench, {
    props: { defaultLogo: "", defaultBrandName: "Ontomato" },
    global: {
      plugins: [i18n, ElementPlus, router],
      provide: {
        [platformPageAccessKey as symbol]: () => true,
        // Personal boards are the home page's panel-application entry at `/home`.
        [pilotPageKey as symbol]: () => (address: string): PilotPage | null =>
          address.startsWith("/home") ? { id: "panel-application", component: { render: () => null } } : null,
      },
    },
  });
  wrappers.push(wrapper);
  for (let index = 0; index < 3; index += 1) await new Promise((resolve) => setTimeout(resolve, 0));
  return displayOf(wrapper);
}

describe("the personal board's page context", () => {
  it("forwards the panel-reported board tab and selection beside a conversation", async () => {
    const page = "/home?board=board-a";
    const display = await openBoard(page);
    display.context({
      url: page,
      label: "Personal workspace",
      selection: [{ kind: "platform:ProductPanel", id: "board-a", label: "Sales board" }],
    });
    expect(display.pageContext.value).toMatchObject({
      url: page,
      label: "Personal workspace",
      selection: [{ kind: "platform:ProductPanel", id: "board-a", label: "Sales board" }],
    });
  });

  it("carries the overview with no selection when no board tab is open", async () => {
    const page = "/home";
    const display = await openBoard(page);
    display.context({ url: page, label: "Personal workspace", selection: [] });
    expect(display.pageContext.value).toMatchObject({ url: page, selection: [] });
  });
});
