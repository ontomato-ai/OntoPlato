import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import { createMemoryHistory, createRouter } from "vue-router";
import ElementPlus from "element-plus";
import EpistemePage from "../EpistemePage.vue";
import ObjectPicker from "../ObjectPicker.vue";

vi.mock("@ontomato/platform-auth", () => ({ getToken: () => null, getApiKey: () => null, getUserInfo: () => ({ userId: "reader" }) }));
vi.mock("@ontomato/platform-web", () => ({ readRuntimeConfig: () => ({ apiBase: "/api" }) }));
vi.mock("@ontomato/workbench-ui/features/episteme", () => ({ ObjectKnowledge: { props: ["objectId"], template: '<div data-lookup-result>{{ objectId }}</div>' } }));
const doc = { id: "doc-1", title: "Inspection guide", space_id: "space-1", document_type: "manual", state: "active", owner_id: "reader", revision: 1, current_version_id: "v1" };
const requests: { path: string; options?: RequestInit }[] = [];
let wrapper: VueWrapper | undefined;

beforeEach(() => {
  requests.length = 0;
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const path = String(input); requests.push({ path, options });
    const value = path.endsWith("/spaces") ? [{ id: "space-1", title: "Knowledge space" }]
      : path.includes("/documents?") ? [doc]
      : path.endsWith("/documents/doc-1") ? { document: doc, versions: [{ id: "v1", version_no: 1, filename: "guide.md", parse_revision: 1 }], passages: [{ id: "p1", document_id: "doc-1", version_id: "v1", parse_revision: 1, ordinal: 1, text: "Inspect the pump weekly.", location: '{"startLine":1,"endLine":2}', heading_path: '["Inspection"]' }], mentions: [{ id: "m1", passage_id: "p1", target_class: "Pump", target_id: "P-1", state: "proposed" }], assertions: [] }
      : path.endsWith("/object-options") ? { items: [] }
      : path.endsWith("/object-types") ? [{ name: "Pump", label: "Pump", properties: [], predicates: [{ name: "model", label: "Model" }] }]
      : path.endsWith("/search") ? [{ id: "p1", document_id: "doc-1", text: "Inspect the pump weekly.", location: "{}" }]
      : [];
    return { ok: true, json: async () => value };
  }));
});
afterEach(() => { wrapper?.unmount(); wrapper = undefined; document.body.innerHTML = ""; vi.unstubAllGlobals(); });

async function render(path = "/episteme") {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/episteme", component: EpistemePage }] });
  await router.push(path); await router.isReady();
  wrapper = mount(EpistemePage, { attachTo: document.body, global: { plugins: [router, ElementPlus, createI18n({ legacy: false, locale: "en", messages: { en: {} } })] } });
  await flushPromises();
  return router;
}
function button(label: string) { return wrapper!.findAll("button").find(item => item.text().trim() === label)!; }

describe("Episteme user workflows", () => {
  it("opens deep-linked source passages and returns to the document library", async () => {
    const router = await render("/episteme?documentId=doc-1&passageId=p1");
    expect(wrapper!.get("button.passage-heading").attributes("aria-pressed")).toBe("true");
    expect(wrapper!.find(".original-pane").text()).toContain("Inspect the pump weekly.");
    await button("Back to documents").trigger("click"); await flushPromises();
    expect(router.currentRoute.value.query.documentId).toBeUndefined();
    expect(wrapper!.find(".document-title").text()).toBe("Inspection guide");
  });

  it("submits the uploaded filename as a valid default title", async () => {
    await render(); await button("Upload documents").trigger("click"); await flushPromises();
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [new File(["Weekly inspection"], "inspection.md", { type: "text/markdown" })], configurable: true });
    input.dispatchEvent(new Event("change", { bubbles: true })); await flushPromises();
    const submit = [...document.querySelectorAll<HTMLButtonElement>(".el-dialog__footer button")].find(item => item.textContent?.trim() === "Upload documents")!;
    submit.click(); await flushPromises();
    const upload = requests.find(item => item.path.endsWith("/upload"));
    expect(upload).toBeDefined();
    const form = upload!.options!.body as FormData;
    expect(JSON.parse(String(form.get("metadata")))).toMatchObject({ title: "inspection.md", space_id: "space-1", document_type: "manual", activate: true });
    expect(form.getAll("files")).toHaveLength(1);
  });

  it("removes previous knowledge as soon as the selected object or class is cleared", async () => {
    await render("/episteme?view=objects");
    const picker = wrapper!.getComponent(ObjectPicker);
    picker.vm.$emit("update:className", "Pump"); await flushPromises();
    picker.vm.$emit("update:objectId", "P-1"); await flushPromises();
    await wrapper!.get("form.object-form").trigger("submit");
    expect(wrapper!.get("[data-lookup-result]").text()).toBe("P-1");

    picker.vm.$emit("update:objectId", ""); await flushPromises();
    expect(wrapper!.find("[data-lookup-result]").exists()).toBe(false);
    picker.vm.$emit("update:objectId", "P-1"); await flushPromises();
    expect(wrapper!.find("[data-lookup-result]").exists()).toBe(false);
    await wrapper!.get("form.object-form").trigger("submit");
    picker.vm.$emit("update:className", ""); await flushPromises();
    expect(wrapper!.find("[data-lookup-result]").exists()).toBe(false);
  });

  it("shows pending mentions in the revision that contains their source passage", async () => {
    await render("/episteme?documentId=doc-1");
    await wrapper!.get("#tab-review").trigger("click"); await flushPromises();
    expect(wrapper!.get(".review-item").findComponent(ObjectPicker).props("objectId")).toBe("P-1");
  });

  it("opens the cited passage in place and keeps search filters and results after closing", async () => {
    const router = await render("/episteme?view=search");
    await button("Filters").trigger("click"); await flushPromises();
    wrapper!.findComponent(ObjectPicker).vm.$emit("update:className", "Pump"); await flushPromises();
    const predicate = wrapper!.findAllComponents({ name: "ElSelect" }).find(item => item.element.closest(".el-form-item")?.textContent?.includes("Property or relationship"));
    expect(predicate).toBeDefined();
    await predicate!.setValue("model"); await flushPromises();
    await wrapper!.find(".search-line input").setValue("pump inspection");
    await wrapper!.find("form.search-form").trigger("submit"); await flushPromises();
    expect(JSON.parse(String(requests.find(item => item.path.endsWith("/search"))?.options?.body))).toMatchObject({ query: "pump inspection", state: "active", mode: "hybrid", predicate: "model" });
    await wrapper!.find("button.result-title").trigger("click"); await flushPromises();
    expect(router.currentRoute.value.fullPath).toBe("/episteme?view=search");
    expect(wrapper!.get(".el-drawer .passage-heading").attributes("aria-pressed")).toBe("true");
    await wrapper!.get(".el-drawer__close-btn").trigger("click"); await flushPromises();
    expect((wrapper!.get(".search-line input").element as HTMLInputElement).value).toBe("pump inspection");
    expect(wrapper!.get(".search-results").text()).toContain("Inspect the pump weekly.");
  });
});
