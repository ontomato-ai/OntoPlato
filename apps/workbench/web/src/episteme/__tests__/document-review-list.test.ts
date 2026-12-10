import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import DocumentReviewList from "../DocumentReviewList.vue";
import ObjectPicker from "../ObjectPicker.vue";

vi.mock("@ontomato/platform-auth", () => ({ getToken: () => "test-token", getApiKey: () => null }));
vi.mock("@ontomato/platform-web", () => ({ readRuntimeConfig: () => ({ apiBase: "/api" }) }));
let wrapper: VueWrapper | undefined;
afterEach(() => { wrapper?.unmount(); vi.unstubAllGlobals(); });
const rows = (count: number) => Array.from({ length: count }, (_, index) => ({ id: `m-${index}`, kind: "mention", passage_id: "p1", state: "proposed", target_class: "Pump", target_id: `P-${index}`, property_name: "" }));
async function render(count: number) {
  const fetcher = vi.fn(async () => ({ ok: true, json: async () => ({ items: [{ id: "P-found", label: "Found pump" }] }) }));
  vi.stubGlobal("fetch", fetcher);
  const request = vi.fn(async () => [{ name: "Pump", label: "Pumps", properties: [] }]);
  wrapper = mount(DocumentReviewList, { props: { rows: rows(count), passages: [{ id: "p1", text: "Check pump" }], busy: false, request }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
  await flushPromises();
  return { fetcher, request };
}
it("bounds rendered reviews and keeps only one editor without a candidate request storm", async () => {
  const { fetcher, request } = await render(2000);
  expect(wrapper!.findAll(".review-item").length).toBeLessThanOrEqual(20);
  expect(wrapper!.findAllComponents(ObjectPicker)).toHaveLength(1);
  expect(request).toHaveBeenCalledTimes(1);
  expect(fetcher).not.toHaveBeenCalled();
  await wrapper!.findAll(".review-item-heading")[5].trigger("click"); await flushPromises();
  expect(wrapper!.findAllComponents(ObjectPicker)).toHaveLength(1);
  expect(wrapper!.getComponent(ObjectPicker).props("objectId")).toBe("P-5");
  expect(request).toHaveBeenCalledTimes(1);
  expect(fetcher).not.toHaveBeenCalled();
  const objectSelect = wrapper!.getComponent(ObjectPicker).findAllComponents({ name: "ElSelect" })[1];
  objectSelect.vm.$emit("visible-change", true); await flushPromises();
  expect(fetcher).toHaveBeenCalledTimes(1);
});
it("keeps edits and submits the right review after changing pages", async () => {
  await render(45);
  const picker = wrapper!.getComponent(ObjectPicker);
  picker.vm.$emit("update:objectId", "edited-object"); await flushPromises();
  wrapper!.getComponent({ name: "ElPagination" }).vm.$emit("update:current-page", 2); await flushPromises();
  expect(wrapper!.getComponent(ObjectPicker).props("objectId")).toBe("P-20");
  await wrapper!.get(".review-actions .el-button--primary").trigger("click");
  expect(wrapper!.emitted("review")?.[0]).toEqual([expect.objectContaining({ id: "m-20" }), "confirmed"]);
  wrapper!.getComponent({ name: "ElPagination" }).vm.$emit("update:current-page", 1); await flushPromises();
  expect(wrapper!.getComponent(ObjectPicker).props("objectId")).toBe("edited-object");
});
it("moves to a remaining review when processing empties the last page", async () => {
  await render(21);
  wrapper!.getComponent({ name: "ElPagination" }).vm.$emit("update:current-page", 2); await flushPromises();
  await wrapper!.setProps({ rows: rows(20) }); await flushPromises();
  expect(wrapper!.findAll(".review-item")).toHaveLength(20);
  expect(wrapper!.findAllComponents(ObjectPicker)).toHaveLength(1);
  expect(wrapper!.getComponent(ObjectPicker).props("objectId")).toBe("P-0");
});
