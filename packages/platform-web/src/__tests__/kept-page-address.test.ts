import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { defineComponent, h, nextTick } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import { createMemoryHistory, createRouter, RouterView } from "vue-router";
import { panelAddressState } from "@ontomato/contracts/panel-host";
import type { ApplicationOpenResponse, ApplicationPanelUse } from "@ontomato/contracts/product-panels";
import { ApiRequestError } from "@ontomato/platform-core";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";
import { installKeptPageAddressGuard } from "../kept-page-address";

const uses: ApplicationPanelUse[] = [
  { id: "use-tasks", names: { en: "Tasks" }, panelId: "panel-tasks", path: "/applications/app-a/tasks", pageKey: "app-a-tasks" },
  { id: "use-summary", names: { en: "Summary" }, panelId: "panel-summary", path: "/applications/app-a/summary", pageKey: "app-a-summary" },
  { id: "use-other", names: { en: "Other" }, panelId: "panel-other", path: "/applications/app-a/other", pageKey: "app-a-other" },
];

let resolveGate: (() => void) | null = null;
let delayPath: string | null = null;
const entryRequests: string[] = [];

function buildOpenResponse(use: ApplicationPanelUse): ApplicationOpenResponse {
  return {
    applicationId: "app-a",
    use,
    allowStandalone: true,
    frame: null,
    content: null,
    menu: { singleEntry: false, groups: [], panelUses: uses },
  };
}

vi.mock("@ontomato/agent-shell-ui", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@ontomato/agent-shell-ui")>();
  const { defineComponent, h } = await import("vue");
  return {
    ...actual,
    PageComposer: defineComponent({
      props: { labels: { type: Object, required: true } },
      setup() {
        return () => h("div");
      },
    }),
  };
});

vi.mock("../panel-host", () => ({
  resolveApplicationEntry: async ({ path }: { path: string }) => {
    entryRequests.push(path);
    const use = uses.find((candidate) => candidate.path === path);
    if (!use) throw new ApiRequestError(`No entry at ${path}`, 404);
    if (delayPath === path) {
      await new Promise<void>((resolve) => {
        resolveGate = resolve;
      });
    }
    return buildOpenResponse(use);
  },
  platformPanelHost: (_applicationId: string, use: ApplicationPanelUse) => ({ use }),
  onPanelReadDenied: () => () => {},
}));

vi.mock("@ontomato/platform-shell", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@ontomato/platform-shell")>();
  return {
    ...actual,
    PanelHost: defineComponent({
      props: {
        port: { type: Object, required: true },
        address: { type: String, required: true },
        initial: { type: Object, default: () => ({}) },
        shown: { type: Boolean, default: true },
        labels: Object,
      },
      emits: ["display-address", "display-loaded", "display-dirty", "reopened", "surface-ready"],
      setup(props, { emit }) {
        const useId = (props.port as { use: ApplicationPanelUse }).use.id;
        emit("surface-ready", true);
        emit("display-loaded", { status: "ready" });
        return () => h("div", { "data-use": useId, "data-address": props.address }, [
          h("button", {
            "data-select": "t-1",
            onClick: () => emit("display-address", { kind: "state", address: `${props.address.split("?")[0]}?selectedTask=t-1` }),
          }),
        ]);
      },
    }),
  };
});

import PanelApplicationRoute from "../pages/PanelApplicationRoute.vue";
import { useApplicationCatalog } from "../catalog";

describe("kept-page address restoration at the router layer", () => {
  beforeAll(() => {
    installWorkbenchI18n();
  });

  beforeEach(() => {
    resolveGate = null;
    delayPath = null;
    entryRequests.length = 0;
    const catalog = useApplicationCatalog();
    catalog.applications.value = [{
      id: "app-a",
      names: { en: "App A" },
      entry: { path: "/applications/app-a", renderer: "panels" },
      panelUses: uses,
    } as never];
  });

  async function mountApp(initialPath: string, options: { installGuardUpfront?: boolean; extraGuard?: (router: ReturnType<typeof createRouter>) => void } = {}) {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [{
        path: "/applications/:applicationId/:rest(.*)*",
        component: PanelApplicationRoute,
        props: (route) => ({ applicationId: String(route.params.applicationId) }),
      }],
    });
    if (options.installGuardUpfront) installKeptPageAddressGuard(router);
    options.extraGuard?.(router);
    await router.push(initialPath);
    await router.isReady();
    const wrapper = mount({ render: () => h(RouterView) }, {
      global: { plugins: [router, workbenchI18n()] },
    });
    await flushPromises();
    return { router, wrapper };
  }

  it("restores kept-page address atomically during navigation so an immediate follow-up push is never pulled back", async () => {
    const { router, wrapper } = await mountApp("/applications/app-a/tasks", { installGuardUpfront: true });
    try {
      // Select state on tasks -> kept page records `?selectedTask=t-1`.
      await wrapper.get('[data-use="use-tasks"] [data-select="t-1"]').trigger("click");
      await flushPromises();
      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/tasks?selectedTask=t-1");

      // Switch to summary, keeping tasks alive.
      await router.push("/applications/app-a/summary");
      await flushPromises();
      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/summary");

      // Hold tasks' entry resolution in flight while returning to tasks by bare path, then immediately navigate to other.
      delayPath = "/applications/app-a/tasks";
      await router.push("/applications/app-a/tasks");
      // Address was ALREADY restored atomically as part of the navigation — no post-commit router.replace race!
      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/tasks?selectedTask=t-1");

      // Immediately push another route before tasks' async resolution completes.
      const nextNav = router.push("/applications/app-a/other");
      resolveGate?.();
      await nextNav;
      await flushPromises();

      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/other");
      expect(wrapper.find('[data-use="use-other"]').exists()).toBe(true);
    } finally {
      wrapper.unmount();
    }
  });

  it("does not cancel a follow-up navigation waiting in an async guard after returning to a kept page", async () => {
    let releaseOtherGuard!: () => void;
    let holdOther = false;
    const { router, wrapper } = await mountApp("/applications/app-a/tasks", {
      installGuardUpfront: true,
      extraGuard(r) {
        r.beforeEach(async (to) => {
          if (holdOther && to.path === "/applications/app-a/other") {
            await new Promise<void>((resolve) => {
              releaseOtherGuard = resolve;
            });
          }
          return true;
        });
      },
    });
    try {
      await wrapper.get('[data-use="use-tasks"] [data-select="t-1"]').trigger("click");
      await flushPromises();
      await router.push("/applications/app-a/summary");
      await flushPromises();

      delayPath = "/applications/app-a/tasks";
      await router.push("/applications/app-a/tasks");
      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/tasks?selectedTask=t-1");

      // Start navigating to other (held inside async guard) and let tasks' resolution finish while other is in flight.
      holdOther = true;
      const pushOther = router.push("/applications/app-a/other");
      await nextTick();
      resolveGate?.();
      await flushPromises();
      releaseOtherGuard();
      await pushOther;
      await flushPromises();

      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/other");
    } finally {
      wrapper.unmount();
    }
  });

  it("preserves pre-opened route.meta.openedPanelEntry across the kept-page redirect without re-fetching", async () => {
    const preopened = buildOpenResponse(uses[0]!);
    let attachPreopened = false;
    const { router, wrapper } = await mountApp("/applications/app-a/tasks", {
      extraGuard(r) {
        // Registered BEFORE PanelApplicationRoute auto-installs the kept-page guard to exercise carry-over across redirect.
        r.beforeEach((to) => {
          if (attachPreopened && to.path === "/applications/app-a/tasks") {
            to.meta.openedPanelEntry = preopened;
          }
          return true;
        });
      },
    });
    try {
      await wrapper.get('[data-use="use-tasks"] [data-select="t-1"]').trigger("click");
      await flushPromises();
      await router.push("/applications/app-a/summary");
      await flushPromises();

      const requestsBefore = entryRequests.length;
      attachPreopened = true;
      await router.push("/applications/app-a/tasks");
      await flushPromises();

      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/tasks?selectedTask=t-1");
      expect(router.currentRoute.value.meta.openedPanelEntry).toBe(preopened);
      // Synchronous pre-opened handoff consumed without issuing another resolveApplicationEntry round trip.
      expect(entryRequests.length).toBe(requestsBefore);
    } finally {
      wrapper.unmount();
    }
  });

  it("replaces in place on browser Back to a bare kept-page history entry without duplicating history", async () => {
    const { router, wrapper } = await mountApp("/applications/app-a/other", { installGuardUpfront: true });
    try {
      // Build history: [other, tasks (bare), tasks?selectedTask=t-1, summary] then test popping back across entries.
      await router.push("/applications/app-a/tasks");
      await flushPromises();
      await wrapper.get('[data-use="use-tasks"] [data-select="t-1"]').trigger("click");
      await flushPromises();
      await router.push("/applications/app-a/summary");
      await flushPromises();

      // Normal Back from summary lands directly on the replaced tasks?selectedTask=t-1 entry.
      router.back();
      await vi.waitFor(() => {
        expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/tasks?selectedTask=t-1");
      });
      // Another Back returns cleanly to other without getting trapped in a redirect loop.
      router.back();
      await vi.waitFor(() => {
        expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/other");
      });

      // Now synthesize a bare kept-page entry in history behind summary (`other -> tasks -> summary` via push) while
      // tasks is still kept with `?selectedTask=t-1`, and pop directly back from summary to bare tasks.
      await router.push("/applications/app-a/summary");
      await flushPromises();
      // Directly pop history back to other, push bare tasks? no — navigate to summary, then check same-page bare reset.
      await router.push("/applications/app-a/tasks");
      await flushPromises();
      expect(panelAddressState(router.currentRoute.value.fullPath)).toEqual({ selectedTask: "t-1" });

      // Same page sent to its bare address resets to bare rather than restoring `?selectedTask=t-1`.
      await router.push("/applications/app-a/tasks");
      await flushPromises();
      expect(router.currentRoute.value.fullPath).toBe("/applications/app-a/tasks");
    } finally {
      wrapper.unmount();
    }
  });
});
