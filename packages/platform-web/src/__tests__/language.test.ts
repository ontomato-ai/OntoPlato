import { describe, expect, it } from "vitest";
import { createApp, defineComponent, h, nextTick } from "vue";
import ElementPlus from "element-plus";
import { createMemoryHistory, createRouter } from "vue-router";
import App from "../App.vue";
import { useLocale } from "@ontomato/platform-core";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";

async function mountWithLocale() {
  const i18n = installWorkbenchI18n();
  let locale!: ReturnType<typeof useLocale>["currentLocale"];
  const Probe = defineComponent({
    setup() {
      locale = useLocale().currentLocale;
      return () => h("div");
    },
  });
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/", component: Probe }] });
  await router.push("/");
  createApp(App).use(i18n).use(ElementPlus).use(router).mount(document.createElement("div"));
  await router.isReady();
  await nextTick();
  return () => locale;
}

describe("workbench language profile", () => {
  it("sets the document language at startup and saves an explicit user switch", async () => {
    localStorage.clear();
    delete window.__APP_CONFIG__;
    const locale = await mountWithLocale();
    expect(document.documentElement.lang).toBe("en");
    expect(localStorage.getItem("app-locale")).toBeNull();
    locale().value = "ja";
    await nextTick();
    expect(locale().value).toBe("ja");
    expect(localStorage.getItem("app-locale")).toBe("ja");
    expect(document.documentElement.lang).toBe("ja");
  });
});
