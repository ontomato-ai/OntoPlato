import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import { createMemoryHistory, createRouter } from "vue-router";
import ElementPlus from "element-plus";
import EpistemePage from "../EpistemePage.vue";
import ObjectPicker from "../ObjectPicker.vue";
import KnowledgeConversation from "../KnowledgeConversation.vue";
import KnowledgeWorkspaceNav from "../KnowledgeWorkspaceNav.vue";

vi.mock("@ontomato/platform-auth", () => ({ getToken: () => null, getApiKey: () => null, getUserInfo: () => ({ userId: "reader" }) }));
vi.mock("@ontomato/platform-web", () => ({ readRuntimeConfig: () => ({ apiBase: "/api" }) }));
vi.mock("../knowledge", async importOriginal => ({ ...await importOriginal<Record<string, unknown>>(), ObjectBacklinks: { template: "<div />" }, KnowledgeEvidence: { template: "<div />" }, ObjectKnowledge: { props: ["objectId"], template: '<div data-lookup-result>{{ objectId }}</div>' } }));
const doc = { id: "doc-1", title: "Inspection guide", space_id: "space-1", document_type: "manual", state: "active", owner_id: "reader", revision: 1, current_version_id: "v1" };
const requests: { path: string; options?: RequestInit }[] = [];
let mockDocumentPayload: Record<string, unknown> | undefined;
let mockIngestions: Record<string, unknown>[] = [];
let mockErrorResponse: { path: string; status: number; body: Record<string, unknown> } | undefined;
let wrapper: VueWrapper | undefined;

beforeEach(() => {
  requests.length = 0;
  mockDocumentPayload = undefined;
  mockIngestions = [];
  mockErrorResponse = undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const path = String(input); requests.push({ path, options });
    if (mockErrorResponse && path.includes(mockErrorResponse.path)) {
      return { ok: false, status: mockErrorResponse.status, json: async () => mockErrorResponse!.body };
    }
    const value = path.endsWith("/spaces") ? [{ id: "space-1", title: "Knowledge space" }]
      : path.includes("/ingestions?") ? mockIngestions
      : path.includes("/documents?") ? [doc]
      : path.endsWith("/documents/doc-1") ? (mockDocumentPayload ?? { document: doc, versions: [{ id: "v1", version_no: 1, filename: "guide.md", parse_revision: 1, processing_state: "indexed" }], passages: [{ id: "p1", document_id: "doc-1", version_id: "v1", parse_revision: 1, ordinal: 1, text: "Inspect the pump weekly.", location: '{"startLine":1,"endLine":2}', heading_path: '["Inspection"]' }], mentions: [{ id: "m1", passage_id: "p1", target_class: "Pump", target_id: "P-1", state: "proposed" }], assertions: [] })
      : path.endsWith("/object-options") ? { items: [] }
      : path.endsWith("/object-types") ? [{ name: "Pump", label: "Pump", properties: [], predicates: [{ name: "model", label: "Model" }] }]
      : path.endsWith("/search") ? [{ id: "p1", document_id: "doc-1", text: "Inspect the pump weekly.", location: "{}" }]
      : [];
    return { ok: true, json: async () => value };
  }));
});
afterEach(() => { wrapper?.unmount(); wrapper = undefined; document.body.innerHTML = ""; vi.unstubAllGlobals(); });

async function render(path = "/episteme?view=documents", locale = "en") {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/episteme", component: EpistemePage }] });
  await router.push(path); await router.isReady();
  wrapper = mount(EpistemePage, { attachTo: document.body, global: { plugins: [router, ElementPlus, createI18n({ legacy: false, locale, messages: { [locale]: {} } })] } });
  await flushPromises();
  return router;
}
function button(label: string) { return wrapper!.findAll("button").find(item => item.text().trim() === label)!; }

describe("Episteme user workflows", () => {
  it("opens processing history from the document workspace instead of the navigation", async () => {
    await render();
    expect(wrapper!.getComponent(KnowledgeWorkspaceNav).text()).not.toContain("Document processing");
    await button("Processing progress").trigger("click"); await flushPromises();
    expect(document.querySelector(".episteme-tasks")?.textContent).toContain("No processing history");
  });

  it("shows running and failed progress beside documents and opens the existing task details", async () => {
    mockIngestions = [
      { id: "run-failed", documentId: doc.id, state: "failed", title: doc.title, error: "Cannot parse document", completedSteps: 0, totalSteps: 4 },
      { id: "run-active", documentId: "doc-2", state: "running", stage: "s2", title: "New inspection", completedSteps: 1, totalSteps: 4 },
    ];
    const router = await render();
    expect(button("Processing 1 · Processing failed 1")).toBeDefined();
    await wrapper!.get(".document-processing").trigger("click"); await flushPromises();
    expect(router.currentRoute.value.query.documentId).toBeUndefined();
    expect(document.querySelector(".episteme-tasks")?.textContent).toContain("Cannot parse document");
    expect(document.querySelector(".episteme-tasks")?.textContent).toContain("New inspection");
  });

  it("keeps the inquiry draft while opening a workspace and returning home", async () => {
    const router = await render("/episteme");
    const chat = wrapper!.getComponent(KnowledgeConversation);
    await chat.get("textarea").setValue("Check the inspection evidence");
    expect(wrapper!.find(".page-body").exists()).toBe(false);
    wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("navigate", "documents");
    await flushPromises();
    expect(router.currentRoute.value.query.view).toBe("documents");
    expect(wrapper!.get(".document-title").text()).toBe("Inspection guide");
    expect(chat.get("form").isVisible()).toBe(false);
    await chat.get('button[aria-label="Open knowledge inquiry"]').trigger("click");
    expect(chat.get("form").isVisible()).toBe(true);
    expect((chat.get("textarea").element as HTMLTextAreaElement).value).toBe("Check the inspection evidence");
    wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("navigate", "search");
    await flushPromises();
    expect(chat.get("form").isVisible()).toBe(false);
    await wrapper!.get('button[aria-label="Return to inquiry"]').trigger("click");
    await flushPromises();
    expect(router.currentRoute.value.query.view).toBeUndefined();
    expect(chat.get("form").isVisible()).toBe(true);
    expect((chat.get("textarea").element as HTMLTextAreaElement).value).toBe("Check the inspection evidence");
  });

  it("opens deep-linked source passages and returns to the document library", async () => {
    const router = await render("/episteme?documentId=doc-1&passageId=p1");
    expect(wrapper!.get("button.passage-heading").attributes("aria-pressed")).toBe("true");
    expect(wrapper!.find(".original-pane").text()).toContain("Inspect the pump weekly.");
    await button("Back to documents").trigger("click"); await flushPromises();
    expect(router.currentRoute.value.query.documentId).toBeUndefined();
    expect(wrapper!.find(".document-title").text()).toBe("Inspection guide");
  });

  it("submits list uploads only as new documents without an upload-destination selector", async () => {
    await render("/episteme?view=documents", "zh-CN");
    await button("上传文档").trigger("click"); await flushPromises();
    const dialog = document.querySelector(".episteme-dialog")!;
    expect(dialog.textContent).not.toContain("入库方式");
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    Object.defineProperty(input, "files", { value: [new File(["Weekly inspection"], "inspection.md", { type: "text/markdown" })], configurable: true });
    input.dispatchEvent(new Event("change", { bubbles: true })); await flushPromises();
    const submit = [...document.querySelectorAll<HTMLButtonElement>(".el-dialog__footer button")].find(item => item.textContent?.trim() === "上传文档")!;
    submit.click(); await flushPromises();
    const upload = requests.find(item => item.path.endsWith("/upload"));
    expect(upload).toBeDefined();
    expect((upload!.options!.headers as Record<string, string>)["Accept-Language"]).toBe("zh-CN");
    const form = upload!.options!.body as FormData;
    const metadata = JSON.parse(String(form.get("metadata")));
    expect(metadata).toMatchObject({ title: "inspection.md", space_id: "space-1", document_type: "manual", activate: true });
    expect(metadata.document_id).toBeUndefined();
    expect(form.getAll("files")).toHaveLength(1);
    expect(document.querySelector(".episteme-tasks")).not.toBeNull();
  });

  it("uploads a new version only from the document page More menu with document_id attached", async () => {
    await render("/episteme?documentId=doc-1", "zh-CN");
    const moreTrigger = wrapper!.get('button[aria-label*="更多操作"]');
    await moreTrigger.trigger("click"); await flushPromises();
    const newVersionItem = wrapper!.findAll<HTMLButtonElement>(".page-more-menu [role='menuitem']")
      .find(item => item.text().trim() === "上传新版本")!;
    await newVersionItem.trigger("click"); await flushPromises();
    const dialog = document.querySelector(".episteme-dialog")!;
    expect(dialog.textContent).not.toContain("入库方式");
    const input = document.querySelector<HTMLInputElement>('input[type="file"]')!;
    expect(input.multiple).toBe(false);
    Object.defineProperty(input, "files", { value: [new File(["Updated content"], "guide-v2.md", { type: "text/markdown" })], configurable: true });
    input.dispatchEvent(new Event("change", { bubbles: true })); await flushPromises();
    const submit = [...document.querySelectorAll<HTMLButtonElement>(".el-dialog__footer button")]
      .find(item => item.textContent?.trim() === "上传文档")!;
    submit.click(); await flushPromises();
    const upload = requests.find(item => item.path.endsWith("/upload"));
    expect(upload).toBeDefined();
    const metadata = JSON.parse(String((upload!.options!.body as FormData).get("metadata")));
    expect(metadata.document_id).toBe("doc-1");
  });

  it("shows per-version processing and failed states from processing_state and enables publish only for indexed non-active versions", async () => {
    mockDocumentPayload = {
      document: { ...doc, state: "draft", current_version_id: null },
      versions: [
        { id: "v3", version_no: 3, filename: "v3.pdf", parse_revision: 0, processing_state: "registered", processing_error: null },
        { id: "v2", version_no: 2, filename: "v2.pdf", parse_revision: 0, processing_state: "failed", processing_error_code: "PARSER_FAILED", processing_error: "文档解析失败，请检查文件内容或格式后重试" },
        { id: "v1", version_no: 1, filename: "v1.md", parse_revision: 1, processing_state: "indexed", processing_error: null },
      ],
      passages: [{ id: "p1", document_id: "doc-1", version_id: "v1", parse_revision: 1, ordinal: 1, text: "Ready passage", location: '{"startLine":1,"endLine":2}', heading_path: "[]" }],
      mentions: [],
      assertions: [],
    };
    await render("/episteme?documentId=doc-1", "zh-CN");
    // Latest version v3 is selected by default and is still processing.
    expect(wrapper!.get(".reader-toolbar").text()).toContain("处理中");
    expect((button("发布版本").element as HTMLButtonElement).disabled).toBe(true);

    // Switch to v2 (failed): shows 处理失败 + localized reason, publish remains disabled.
    const select = wrapper!.get(".reader-toolbar").getComponent({ name: "ElSelect" });
    select.vm.$emit("update:modelValue", "v2");
    await flushPromises();
    expect(wrapper!.get(".reader-toolbar").text()).toContain("处理失败");
    expect(wrapper!.text()).toContain("文档解析失败，请检查文件内容或格式后重试");
    expect((button("发布版本").element as HTMLButtonElement).disabled).toBe(true);

    // Switch to v1 (indexed and not current active version): publish becomes enabled.
    select.vm.$emit("update:modelValue", "v1");
    await flushPromises();
    expect((button("发布版本").element as HTMLButtonElement).disabled).toBe(false);

    // When v1 is already the active version, publish is disabled again.
    mockDocumentPayload = {
      ...mockDocumentPayload,
      document: { ...doc, state: "active", current_version_id: "v1" },
    };
    wrapper!.unmount();
    await render("/episteme?documentId=doc-1", "zh-CN");
    expect((button("发布版本").element as HTMLButtonElement).disabled).toBe(true);
  });

  it("renders the server's localized refusal message directly on action failure", async () => {
    mockDocumentPayload = {
      document: { ...doc, state: "draft", current_version_id: null },
      versions: [{ id: "v1", version_no: 1, filename: "v1.md", parse_revision: 1, processing_state: "indexed" }],
      passages: [],
      mentions: [],
      assertions: [],
    };
    mockErrorResponse = {
      path: "/actions/publish",
      status: 422,
      body: { error: { code: "EPISTEME_DOCUMENT_REVISION_CHANGED", message: "文档已被更新，请刷新后重试" } },
    };
    await render("/episteme?documentId=doc-1", "zh-CN");
    await button("发布版本").trigger("click");
    await flushPromises();
    expect(wrapper!.get(".error-banner").text()).toContain("文档已被更新，请刷新后重试");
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
    expect(wrapper!.get(".el-drawer .citation-focus").text()).toBe("Inspect the pump weekly.");
    await wrapper!.get(".el-drawer__close-btn").trigger("click"); await flushPromises();
    expect((wrapper!.get(".search-line input").element as HTMLInputElement).value).toBe("pump inspection");
    expect(wrapper!.get(".search-results").text()).toContain("Inspect the pump weekly.");
  });
});
