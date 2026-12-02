import { describe, expect, it, vi } from "vitest";
import { createApp, defineComponent, h, nextTick } from "vue";
import ElementPlus from "element-plus";
import en from "element-plus/es/locale/lang/en";
import { createMemoryHistory, createRouter } from "vue-router";
import App from "../App.vue";
import { startShellPreferences, type ManagerShellProfile } from "../shell";
import { useLocale } from "@ontomato/workbench-ui";
import { installWorkbenchI18n, type SupportedLocale } from "@ontomato/workbench-ui/i18n";

async function mountWithLocale(initialLocale: SupportedLocale, save: ((l: SupportedLocale) => void) | null) {
  const i18n = installWorkbenchI18n({
    supported: ["zh-CN", "en"],
    defaultLocale: "zh-CN",
    initialLocale,
    switchEnabled: true,
    save,
    messages: {},
    elementLocale: () => en,
  });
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

describe("app language profile", () => {
  it("sets the document language at startup without persisting, and saves only on explicit user switch; unsupported locale returns to default", async () => {
    const save = vi.fn();
    const locale = await mountWithLocale("en", save);
    expect(document.documentElement.lang).toBe("en");
    expect(save).not.toHaveBeenCalled();
    locale().value = "ja";
    await nextTick();
    expect(locale().value).toBe("zh-CN");
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenLastCalledWith("zh-CN");
    expect(document.documentElement.lang).toBe("zh-CN");
  });

  it("persists explicit shell preference switches through language.save without saving on boot", async () => {
    const save = vi.fn();
    await mountWithLocale("en", save);
    expect(save).not.toHaveBeenCalled();
    const preferences = startShellPreferences({
      locale: "en",
      messages: { en: {} as never, "zh-CN": {} as never },
      dataFallbacks: {} as never,
      presentation: {} as never,
    } satisfies ManagerShellProfile);
    preferences.setLocale("zh-CN");
    await nextTick();
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenLastCalledWith("zh-CN");
    expect(document.documentElement.lang).toBe("zh-CN");
  });

  it("an app without persistence (open source) writes no storage when switching locale", async () => {
    localStorage.clear();
    const locale = await mountWithLocale("en", null);
    locale().value = "zh-CN";
    await nextTick();
    expect(localStorage.length).toBe(0);
  });
});
