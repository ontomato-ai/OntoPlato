import { afterEach, expect, it } from "vitest";
import { createApp, defineComponent, h, inject, type App } from "vue";
import { createMemoryHistory, createRouter } from "vue-router";
import { pageCounterKey, type PageCounter } from "@ontomato/agent-shell-ui";
import { platformRoutes } from "@ontomato/platform-shell/routes";
import { providePlatformPageCounter } from "../page-counter";

let app: App | null = null;
afterEach(() => {
  app?.unmount();
  app = null;
  document.body.innerHTML = "";
});

it("keeps a page handoff unsent when the real router cancels or redirects it and completes the same handoff after recovery", async () => {
  const page = { path: "/dashboards", component: defineComponent({ render: () => h("div", "Dashboard") }) };
  const chat = { path: platformRoutes.chat.path, component: defineComponent({ render: () => h("div", "Chat") }) };
  const login = { path: "/login", component: defineComponent({ render: () => h("div", "Login") }) };
  const router = createRouter({ history: createMemoryHistory(), routes: [page, chat, login] });
  await router.push("/dashboards");
  let counter: PageCounter | null = null;
  const child = defineComponent({
    setup() {
      counter = inject(pageCounterKey, null);
      return () => h("div");
    },
  });
  const root = document.createElement("div");
  document.body.append(root);
  app = createApp(defineComponent({
    setup() {
      providePlatformPageCounter(router);
      return () => h(child);
    },
  }));
  app.use(router);
  app.mount(root);
  expect(counter).not.toBeNull();

  const cancel = router.beforeEach(() => false);
  await expect(counter!.ask("agent-1", "Check this page", "/dashboards")).resolves.toBe(false);
  expect(router.currentRoute.value.path).toBe("/dashboards");

  cancel();

  const redirect = router.beforeEach((to) => to.path === platformRoutes.chat.path ? "/login" : true);
  await expect(counter!.ask("agent-1", "Check this page", "/dashboards")).resolves.toBe(false);
  expect(router.currentRoute.value.path).toBe("/login");
  redirect();
  await router.push("/dashboards");

  await expect(counter!.ask("agent-1", "Check this page", "/dashboards")).resolves.toBe(true);
  expect(router.currentRoute.value.path).toBe(platformRoutes.chat.path);
  expect(router.currentRoute.value.query).toMatchObject({ agentId: "agent-1", prompt: "Check this page", page: "/dashboards" });

  // Rule 3: superseding a pending handoff while an async admission guard is running aborts navigation before commit.
  await router.push("/dashboards");
  let releaseGuard!: () => void;
  let markGuardEntered!: () => void;
  const guardEntered = new Promise<void>((resolve) => { markGuardEntered = resolve; });
  const stopGuard = router.beforeEach(async (to) => {
    if (to.path === platformRoutes.chat.path) {
      markGuardEntered();
      await new Promise<void>((resolve) => { releaseGuard = resolve; });
    }
    return true;
  });
  const pending = counter!.ask("agent-1", "Superseded question", "/dashboards");
  await guardEntered;
  counter!.supersede!();
  releaseGuard();
  await expect(pending).resolves.toBe(false);
  expect(router.currentRoute.value.path).toBe("/dashboards");
  stopGuard();
});
