import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";

const confirmDanger = vi.hoisted(() => vi.fn());
vi.mock("@ontomato/platform-shell", async (importOriginal) => ({
  ...(await importOriginal<object>()),
  confirmDanger,
}));
import KnowledgeEvolution from "../KnowledgeEvolution.vue";

let wrapper: ReturnType<typeof mount>;
afterEach(() => { wrapper?.unmount(); vi.resetAllMocks(); });

it("keeps change notifications available when connector management is forbidden", async () => {
  const request = vi.fn(async (path: string) => {
    if (path === "/connectors") throw new Error("forbidden");
    if (path.startsWith("/notifications")) return [{ subscription_title: "Assets", change_id: "c1", document_id: "d1", kind: "publish", created_at: "2026-01-01", read: false }];
    return [];
  });
  wrapper = mount(KnowledgeEvolution, { props: { spaceId: "space", request }, global: {
    plugins: [createI18n({ legacy: false, locale: "en", messages: { en: {} } }), ElementPlus],
  } });
  await flushPromises();
  const buttons = wrapper.findAll(".el-table__body-wrapper button");
  expect(buttons.length).toBeGreaterThanOrEqual(2);
  await buttons[0].trigger("click");
  expect(wrapper.emitted("open")).toEqual([["d1"]]);
  await buttons[1].trigger("click");
  expect(request).toHaveBeenCalledWith("/actions/ack-change", { space_id: "space", subscription_id: undefined, change_id: "c1" });
});

it("asks before discarding a source form draft when leaving governance", async () => {
  const request = vi.fn(async () => []);
  wrapper = mount(KnowledgeEvolution, { props: { spaceId: "space", request }, global: {
    plugins: [createI18n({ legacy: false, locale: "en", messages: { en: {} } }), ElementPlus],
  } });
  await flushPromises();
  await wrapper.find("#tab-sources").trigger("click");
  await flushPromises();
  await wrapper.find("input").setValue("Draft source");
  confirmDanger.mockResolvedValueOnce(false).mockResolvedValueOnce(true);
  expect(await (wrapper.vm as any).beforeLeave()).toBe(false);
  expect(await (wrapper.vm as any).beforeLeave()).toBe(true);
  expect(confirmDanger).toHaveBeenCalledTimes(2);
});
