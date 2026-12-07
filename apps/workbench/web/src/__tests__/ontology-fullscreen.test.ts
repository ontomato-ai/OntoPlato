import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import OntologyTypeGraph from "../../../../../packages/apps-sdk/src/base/OntologyTypeGraph.vue";
vi.mock("../../../../../packages/apps-sdk/src/base/ObjectGraphCanvas.vue", () => ({
  default: { template: '<div><slot name="toolbar" :selected-nodes="[]" /><div data-canvas>graph</div></div>' },
}));
afterEach(() => { document.body.innerHTML = ""; });
it("keeps the same canvas usable when browser fullscreen is denied and exits on Escape", async () => {
  const wrapper = mount(OntologyTypeGraph, { attachTo: document.body, global: { plugins: [createI18n({ legacy: false, locale: "en", messages: { en: { platform: { graphFullscreen: "Fullscreen", graphExitFullscreen: "Exit fullscreen" } } } })] } });
  const canvas = wrapper.find("[data-canvas]").element;
  const frame = wrapper.find(".sdk-ontology-type-graph").element;
  Object.defineProperty(frame, "requestFullscreen", { configurable: true, value: vi.fn().mockRejectedValue(new Error("Not supported")) });
  await wrapper.find("[data-graph-action=fullscreen]").trigger("click"); await flushPromises();
  expect(document.body.querySelector(".is-expanded [data-canvas]")).toBe(canvas);
  expect(document.body.querySelector("[data-graph-action=fullscreen]")?.getAttribute("aria-pressed")).toBe("true");
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); await flushPromises();
  expect(document.querySelector(".is-expanded")).toBeNull();
  expect(wrapper.find("[data-canvas]").element).toBe(canvas);
  wrapper.unmount();
});
