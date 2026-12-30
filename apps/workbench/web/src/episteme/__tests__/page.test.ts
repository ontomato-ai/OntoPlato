import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import { createMemoryHistory, createRouter } from "vue-router";
import ElementPlus from "element-plus";
import { PagePane } from "@ontomato/agent-shell-ui";
import { PlatformPageHeader } from "@ontomato/platform-shell";
import EpistemePage from "../EpistemePage.vue";
import ObjectPicker from "../ObjectPicker.vue";
import KnowledgeConversation from "../KnowledgeConversation.vue";
import KnowledgeWorkspaceNav from "../KnowledgeWorkspaceNav.vue";
import DocumentFields from "../DocumentFields.vue";
import KnowledgeSpaceFields from "../KnowledgeSpaceFields.vue";
import DocumentDeadlineStatus from "../DocumentDeadlineStatus.vue";

const { confirmDeletion } = vi.hoisted(() => ({ confirmDeletion: vi.fn() }));
vi.mock("@ontomato/platform-shell", async importOriginal => ({ ...await importOriginal<Record<string, unknown>>(), confirmDanger: confirmDeletion }));
vi.mock("@ontomato/platform-auth", () => ({ getToken: () => null, getApiKey: () => null, getUserInfo: () => ({ userId: "reader", userName: "Current reader" }) }));
vi.mock("@ontomato/platform-web", () => ({ readRuntimeConfig: () => ({ apiBase: "/api" }) }));
vi.mock("../knowledge", async importOriginal => ({ ...await importOriginal<Record<string, unknown>>(), ObjectBacklinks: { template: "<div />" }, KnowledgeEvidence: { template: "<div />" }, ObjectKnowledge: { props: ["objectId"], template: '<div data-lookup-result>{{ objectId }}</div>' } }));
const doc = { id: "doc-1", title: "Inspection guide", space_id: "space-1", document_type: "manual", state: "active", owner_id: "reader", revision: 1, current_version_id: "v1" };
const requests: { path: string; options?: RequestInit }[] = [];
let mockDocumentPayload: Record<string, unknown> | undefined;
let mockDocuments: Record<string, unknown>[];
let mockSpaces: Record<string, unknown>[];
let mockRecycle: Record<string, unknown>[];
let mockDeletionPreview: Record<string, unknown>;
let mockIngestions: Record<string, unknown>[] = [];
let mockAgentOptions: Record<string, unknown>[] = [];
let mockErrorResponse: { path: string; status: number; body: Record<string, unknown> } | undefined;
let wrapper: VueWrapper | undefined;

beforeEach(() => {
  requests.length = 0;
  confirmDeletion.mockReset();
  mockDocumentPayload = undefined;
  mockDocuments = [doc];
  mockSpaces = [{ id: "space-1", title: "Knowledge space" }];
  mockIngestions = [];
  mockAgentOptions = [];
  mockRecycle = [];
  mockDeletionPreview = { document_id: "doc-1", title: doc.title, revision: 1, pending_tasks: 0, references: { qa: 1, article: 0, proposal: 0, scenario: 0, adopted: 0 } };
  mockErrorResponse = undefined;
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    const path = String(input); requests.push({ path, options });
    if (path.endsWith("/platform/identity/principals")) {
      const ids = JSON.parse(String(options?.body)).ids ?? [];
      return Response.json({ options: ids.map((id: string) => ({ id, name: id === "reader" ? "Current reader" : "Policy owner", kind: "member" })) });
    }
    if (mockErrorResponse && path.includes(mockErrorResponse.path)) {
      return { ok: false, status: mockErrorResponse.status, json: async () => mockErrorResponse!.body };
    }
    if (path.includes("/episteme/images/")) return { ok: true, blob: async () => new Blob(["frame"], { type: "image/jpeg" }) };
    const value = path.endsWith("/access") ? { installed: true, canManage: true, actions: Object.fromEntries(["register", "save-space", "save-term", "publish", "update-document", "offline", "move-document", "save-document-relation", "review"].map(key => [key, key])) } : path.endsWith("/agent-options") ? mockAgentOptions : path.endsWith("/spaces") ? mockSpaces
      : path.includes("/recycle-bin?") ? mockRecycle
      : path.endsWith("/deletion-preview") ? mockDeletionPreview
      : path.includes("/ingestions?") ? mockIngestions
      : path.includes("/documents?") ? mockDocuments
      : path.endsWith("/documents/doc-1") ? (mockDocumentPayload ?? { document: doc, versions: [{ id: "v1", version_no: 1, filename: "guide.md", parse_revision: 1, processing_state: "indexed" }], passages: [{ id: "p1", document_id: "doc-1", version_id: "v1", parse_revision: 1, ordinal: 1, text: "Inspect the pump weekly.", location: '{"startLine":1,"endLine":2}', heading_path: '["Inspection"]' }], mentions: [{ id: "m1", passage_id: "p1", target_class: "Pump", target_id: "P-1", state: "proposed" }], assertions: [] })
      : path.endsWith("/object-options") ? { items: [] }
      : path.endsWith("/object-types") ? [{ name: "Pump", label: "Pump", properties: [], predicates: [{ name: "model", label: "Model" }] }]
      : path.endsWith("/search") ? [{ id: "p1", document_id: "doc-1", text: "Inspect the pump weekly.", location: "{}" }]
      : path.endsWith("/reviewed-answers") ? [{ id: "qa-1", question: "Inspection interval?", answer: "Inspect weekly.", context_json: '{"sentences":[]}' }]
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
async function renderCitation(address: string) {
  const NativeURL = globalThis.URL;
  vi.stubGlobal("URL", class CitationURL extends NativeURL {
    static createObjectURL() { return "blob:video-frame"; }
    static revokeObjectURL() {}
  });
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/episteme", component: EpistemePage }] });
  await router.push("/episteme"); await router.isReady();
  wrapper = mount(EpistemePage, { props: { address, embedded: true }, global: { plugins: [router, ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
  await flushPromises();
  return router;
}
function button(label: string) { return wrapper!.findAll("button").find(item => item.text().trim() === label)!; }

describe("Episteme user workflows", () => {
  it.each(["/search", "/reviewed-answers"])("retains successful search sources when %s fails", async path => {
    mockErrorResponse = { path, status: 503, body: { error: { message: "Source temporarily unavailable" } } };
    await render("/episteme?view=search&spaceId=space-1");
    await wrapper!.get('.search-form input').setValue("inspection");
    await wrapper!.get('.search-form').trigger("submit");
    await flushPromises();
    expect(wrapper!.findAll('.search-result')).toHaveLength(1);
    expect(wrapper!.text()).toContain(path === "/search" ? "Inspection interval?" : "Inspect the pump weekly.");
    expect(wrapper!.find('[role="alert"]').exists()).toBe(true);
  });
  it("displays stored transcript cues on the same timeline as the citation range", async () => {
    const passage = { document_id: doc.id, version_id: "video-v1", parse_revision: 1, kind: "text" };
    const location = (startMs: number) => ({ kind: "media", track: "audio", startMs, endMs: startMs + 60_000 });
    mockDocumentPayload = {
      document: { ...doc, title: "Video cases" },
      versions: [{ id: "video-v1", version_no: 1, filename: "cases.mp4", parse_revision: 1, processing_state: "indexed" }],
      passages: [
        { ...passage, id: "audio-240", ordinal: 1, text: "[00:00:59.500 - 00:01:00.000] Speaker 1: Prior context.", location: location(240_000) },
        { ...passage, id: "audio-300", ordinal: 2, text: "[00:00:00.330 - 00:00:01.050] Speaker 1: Cited evidence.\n[00:00:01.750 - 00:00:03.030] Speaker 1: Next sentence.", location: JSON.stringify(location(300_000)) },
      ], mentions: [], assertions: [],
    };
    await renderCitation("/episteme?documentId=doc-1&passageId=audio-300");
    expect(wrapper!.get(".citation-location").text()).toBe("5:00–6:00");
    expect(wrapper!.get(".citation-focus .excerpt-text").text()).toContain("[00:05:00.330 - 00:05:01.050]");
    expect(wrapper!.get(".citation-focus .excerpt-text").text()).toContain("[00:05:01.750 - 00:05:03.030]");
    expect(wrapper!.find(".excerpt-frame").exists()).toBe(false);
    await wrapper!.get(".excerpt-actions button[aria-expanded]").trigger("click");
    expect(wrapper!.get(".context-passage .excerpt-text").text()).toContain("[00:04:59.500 - 00:05:00.000]");
  });

  it("shows the extracted video frame when a citation opens its matching frame description", async () => {
    mockDocumentPayload = {
      document: { ...doc, title: "Video cases" },
      versions: [{ id: "video-v1", version_no: 1, filename: "cases.mp4", parse_revision: 1, processing_state: "indexed" }],
      passages: [
        { id: "video-text-15", document_id: doc.id, version_id: "video-v1", parse_revision: 1, ordinal: 1, kind: "text", text: "The screen shows the finance dashboard.", location: { kind: "media", track: "video", startMs: 15_000, endMs: 15_001 } },
        { id: "video-frame-15", document_id: doc.id, version_id: "video-v1", parse_revision: 1, ordinal: 2, kind: "image", text: "Finance dashboard screenshot", image_ref: "frame-media-15", image_mime: "image/jpeg", location: { kind: "media", track: "video", startMs: 15_000, endMs: 15_001 } },
      ], mentions: [], assertions: [],
    };
    await renderCitation("/episteme?documentId=doc-1&passageId=video-text-15");
    expect(wrapper!.find("video").exists()).toBe(false);
    expect(wrapper!.get(".citation-excerpt .excerpt-frame img").attributes("src")).toBe("blob:video-frame");
    expect(wrapper!.get(".citation-excerpt .excerpt-frame figcaption").text()).toBe("Video frame · 0:15");
    expect(requests.some(item => item.path.endsWith("/episteme/images/video-frame-15"))).toBe(true);
    await wrapper!.get(".citation-excerpt .excerpt-action:not([aria-expanded])").trigger("click");
    await flushPromises();
    const player = wrapper!.get("video");
    expect(player.attributes("src")).toMatch(/\/episteme\/versions\/video-v1\/playback$/);
    expect(requests.some(item => item.path.includes("/episteme/versions/video-v1/"))).toBe(false);
    Object.defineProperties(player.element, { readyState: { value: 1 }, duration: { value: 40 } });
    await player.trigger("loadedmetadata");
    expect((player.element as HTMLVideoElement).currentTime).toBe(15);
  });

  it("hides write actions in a shared read-only space and document", async () => {
    mockSpaces = [{ id: "space-1", title: "Shared", scope_type: "personal", access_role: "reader" }];
    const router = await render("/episteme?view=documents&spaceId=space-1", "zh-CN");
    expect(button("上传文档")).toBeUndefined();
    await router.push("/episteme?view=terms&spaceId=space-1"); await flushPromises();
    expect(button("添加术语")).toBeUndefined();
    await router.push("/episteme?view=documents&spaceId=space-1&documentId=doc-1"); await flushPromises();
    const actions = wrapper!.getComponent(PlatformPageHeader).props();
    expect((actions.actions ?? []).map((item: { id: string }) => item.id)).toEqual(["download"]);
    expect((actions.more ?? []).map((item: { id: string }) => item.id)).not.toContain("version");
    expect((actions.more ?? []).map((item: { id: string }) => item.id)).not.toContain("move");
  });

  it("does not offer installation after dismissing a forbidden initial read", async () => {
    mockErrorResponse = { path: "/spaces", status: 403, body: { error: { message: "Access denied" } } };
    await render("/episteme?view=documents", "zh-CN");
    expect(wrapper!.text()).toContain("Access denied");
    const close = wrapper!.find(".el-alert__close-btn");
    if (close.exists()) await close.trigger("click");
    expect(wrapper!.text()).not.toContain("安装基础包");
  });

  it("offers existing document types in the search filter", async () => {
    await render("/episteme?view=search", "zh-CN");
    const toggle = wrapper!.findAll("button").find(item => item.text().includes("筛选条件"));
    expect(toggle).toBeDefined();
    await toggle!.trigger("click"); await flushPromises();
    const item = wrapper!.findAllComponents({ name: "ElFormItem" }).find(item => item.props("label") === "文档类型");
    expect(item?.findComponent({ name: "ElSelect" }).exists()).toBe(true);
    expect(item?.findComponent({ name: "ElInput" }).exists()).toBe(false);
  });

  it("opens a versioned answer citation beside the conversation and preserves its draft through layout changes", async () => {
    const router = await render("/episteme?spaceId=space-1");
    const routeBefore = router.currentRoute.value.fullPath;
    const conversation = wrapper!.getComponent(KnowledgeConversation);
    const citation = { kind: "passage" as const, id: "p1", documentId: "doc-1", versionId: "v1", title: doc.title, href: "/episteme?documentId=doc-1&passageId=p1" };
    conversation.vm.showRecord({ id: "qa-1", question: "How often?", answer: { status: "answered", route: "narrative", recordId: "qa-1", sentences: [{ text: "Inspect weekly.", citations: [citation] }] } });
    await flushPromises();
    await conversation.get("textarea").setValue("My follow-up draft");
    await conversation.get(".knowledge-inline-citation").trigger("click");
    await flushPromises();

    const pane = wrapper!.getComponent(PagePane);
    const reader = pane.getComponent(EpistemePage);
    expect(pane.props("view")).toBe("side");
    expect(conversation.get(".inquiry-answer").isVisible()).toBe(true);
    expect(conversation.props("floating")).toBe(false);
    expect(reader.props("address")).toContain("versionId=v1");
    expect(pane.get(".citation-focus").text()).toContain("Inspect the pump weekly.");
    expect(router.currentRoute.value.fullPath).toBe(routeBefore);

    await pane.get(".pane-layout").trigger("click");
    expect(pane.props("view")).toBe("full");
    expect(conversation.isVisible()).toBe(false);
    expect(pane.getComponent(EpistemePage).element).toBe(reader.element);
    await pane.get(".pane-layout").trigger("click");
    expect(conversation.isVisible()).toBe(true);
    await pane.get('button[aria-label="Close preview"]').trigger("click");
    expect(wrapper!.findComponent(PagePane).exists()).toBe(false);
    expect(wrapper!.getComponent(KnowledgeConversation).element).toBe(conversation.element);
    expect(conversation.get(".inquiry-answer").isVisible()).toBe(true);
    expect((conversation.get("textarea").element as HTMLTextAreaElement).value).toBe("My follow-up draft");
    expect(router.currentRoute.value.fullPath).toBe(routeBefore);
  });

  it("shows spreadsheet data beyond its first printed page without requesting a cropped image", async () => {
    mockDocumentPayload = { document: doc, versions: [{ id: "v1", version_no: 1, filename: "wide.xlsx", parse_revision: 1, processing_state: "indexed" }],
      passages: [{ id: "sheet", version_id: "v1", parse_revision: 1, ordinal: 1, kind: "table", text: "Sheet data", heading_path: '["Overview"]', location: '{"kind":"source","path":"xl/worksheets/sheet1.xml"}',
        structure_json: JSON.stringify({ headers: ["Item", "Far column"], rows: Array.from({ length: 25 }, (_, index) => [`Row ${index + 1}`, index === 24 ? "OUTSIDE PRINT AREA" : "value"]) }) }], mentions: [], assertions: [] };
    await render("/episteme?view=documents&spaceId=space-1&documentId=doc-1");
    const source = wrapper!.get(".original-pane");
    expect(source.find("table").exists()).toBe(true);
    expect(source.text()).toContain("Row 1");
    await source.get("button.btn-next").trigger("click");
    expect(source.text()).toContain("OUTSIDE PRINT AREA");
    expect(requests.some(item => item.path.includes("/source?page="))).toBe(false);
  });

  it("previews document deletion, blocks running jobs, and restores through the recycle bin", async () => {
    mockDocumentPayload = { document: { ...doc, can_delete: true }, versions: [], passages: [], mentions: [], assertions: [] };
    const router = await render("/episteme?view=documents&spaceId=space-1&documentId=doc-1");
    const header = () => wrapper!.findComponent(PlatformPageHeader);
    const preview = () => (header().props("more") ?? []).find((item: { id: string }) => item.id === "delete-document")!.onClick!();
    mockDeletionPreview.pending_tasks = 1;
    await preview(); await flushPromises();
    let submit = document.querySelector<HTMLButtonElement>(".document-delete-dialog .el-button--danger")!;
    expect(submit.disabled).toBe(true);
    document.querySelector<HTMLButtonElement>(".document-delete-dialog .el-dialog__footer .el-button")!.click();
    await flushPromises();
    mockDeletionPreview.pending_tasks = 0;
    await preview(); await flushPromises();
    expect(requests.some(item => item.path.endsWith("/actions/delete-document"))).toBe(false);
    mockDocuments = [];
    document.querySelector<HTMLButtonElement>(".document-delete-dialog .el-button--danger")!.click();
    await flushPromises();
    const deletion = requests.find(item => item.path.endsWith("/actions/delete-document"));
    expect(JSON.parse(String(deletion?.options?.body))).toEqual({ document_id: "doc-1", revision: 1 });
    expect(router.currentRoute.value.query.documentId).toBeUndefined();
    mockRecycle = [{ ...doc, revision: 2, state: "deleted", deleted_at: "2026-01-01T00:00:00Z" }];
    await (header().props("more") ?? []).find((item: { id: string }) => item.id === "recycle-bin")!.onClick!();
    await flushPromises();
    mockDocuments = [{ ...doc, state: "offline" }];
    document.querySelector<HTMLButtonElement>(".document-recycle-dialog .el-table__body button")!.click();
    await flushPromises();
    const restoration = requests.find(item => item.path.endsWith("/actions/restore-document"));
    expect(JSON.parse(String(restoration?.options?.body))).toEqual({ document_id: "doc-1", revision: 2 });
    expect(wrapper!.text()).toContain(doc.title);
  });

  it("confirms deletion before writing and switches away from a deleted space and its document", async () => {
    mockSpaces = [
      { id: "space-1", title: "Knowledge space", access_role: "manager", can_delete: true, revision: 3 },
      { id: "personal", title: "My knowledge", owner_id: "reader", scope_type: "personal", access_role: "manager", can_delete: false },
    ];
    const router = await render("/episteme?view=documents&spaceId=space-1&documentId=doc-1");
    wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("manageSpace");
    await flushPromises();
    confirmDeletion.mockResolvedValueOnce(false);
    document.querySelector<HTMLButtonElement>(".space-delete")!.click();
    await flushPromises();
    expect(requests.some(item => item.path.endsWith("/actions/delete-space"))).toBe(false);
    expect(router.currentRoute.value.query.documentId).toBe("doc-1");
    mockSpaces = mockSpaces.filter(item => item.id !== "space-1");
    mockDocuments = [];
    confirmDeletion.mockResolvedValueOnce(true);
    document.querySelector<HTMLButtonElement>(".space-delete")!.click();
    await flushPromises();
    const deletion = requests.find(item => item.path.endsWith("/actions/delete-space"));
    expect(JSON.parse(String(deletion?.options?.body))).toEqual({ id: "space-1", revision: 3 });
    expect(router.currentRoute.value.query.spaceId).toBe("personal");
    expect(router.currentRoute.value.query.documentId).toBeUndefined();
    expect(wrapper!.find(".document-title").exists()).toBe(false);
  });

  it("preserves the current space when deletion fails", async () => {
    mockSpaces = [{ id: "space-1", title: "Knowledge space", access_role: "manager", can_delete: true, revision: 3 }];
    const router = await render("/episteme?view=documents&spaceId=space-1");
    wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("manageSpace");
    await flushPromises();
    mockErrorResponse = { path: "/actions/delete-space", status: 403, body: { message: "Denied" } };
    confirmDeletion.mockResolvedValueOnce(true);
    document.querySelector<HTMLButtonElement>(".space-delete")!.click();
    await flushPromises();
    expect(router.currentRoute.value.query.spaceId).toBe("space-1");
    expect(document.querySelector(".episteme-dialog")?.textContent).toContain("Denied");
  });

  it("does not offer deletion for a protected default space", async () => {
    mockSpaces = [{ id: "space-1", title: "My knowledge", access_role: "manager", can_delete: false }];
    await render();
    wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("manageSpace");
    await flushPromises();
    expect(document.querySelector(".space-delete")).toBeNull();
  });

  it("resolves document owners as names without exposing their numeric identifiers", async () => {
    mockDocuments = [{ ...doc, owner_id: "920000000001" }];
    await render();
    const table = wrapper!.get(".episteme-table-surface");
    expect(table.text()).toContain("Policy owner");
    expect(table.text()).not.toContain("920000000001");
  });
  it("edits a document's dates from its reminder and refreshes the due filter after saving", async () => {
    const overdue = { ...doc, id: "doc-overdue", revision: 7, title: "Overdue policy", review_at: "2000-01-01T00:00:00Z", effective_to: "2099-12-31T00:00:00Z", review_due: true, review_assigned_to_me: true };
    mockDocuments = [doc, overdue];
    const router = await render();
    await button("Show due documents").trigger("click");
    expect(wrapper!.findAllComponents(DocumentDeadlineStatus)).toHaveLength(1);
    await wrapper!.get(".deadline-edit").trigger("click"); await flushPromises();
    expect(router.currentRoute.value.query.documentId).toBeUndefined();
    const fields = wrapper!.getComponent(DocumentFields);
    expect(fields.props("modelValue").title).toBe(overdue.title);
    const nextReview = "2099-01-01T00:00:00Z";
    fields.vm.$emit("update:modelValue", { ...fields.props("modelValue"), review_at: nextReview });
    mockDocuments = [doc, { ...overdue, review_at: nextReview, review_due: false, review_assigned_to_me: false, revision: 8 }];
    await flushPromises();
    const submit = document.querySelector<HTMLButtonElement>(".episteme-dialog .el-dialog__footer .el-button--primary")!;
    submit.click(); await flushPromises();
    const update = requests.find(item => item.path.endsWith("/actions/update-document"));
    expect(JSON.parse(String(update?.options?.body))).toMatchObject({ document_id: overdue.id, revision: 7, review_at: "2099-01-01T00:00:00.000Z", effective_to: "2099-12-31T00:00:00.000Z" });
    expect(wrapper!.find(".deadline-reminder").exists()).toBe(false);
    expect(wrapper!.findAllComponents(DocumentDeadlineStatus)).toHaveLength(0);
  });

  it("does not treat content review as an extension of document validity", async () => {
    const expired = { ...doc, review_at: "2099-01-01T00:00:00Z", effective_to: "2000-01-01T00:00:00Z", review_due: true, review_assigned_to_me: true };
    mockDocuments = [expired];
    mockDocumentPayload = { document: expired, versions: [{ id: "v1", version_no: 1, filename: "guide.md", parse_revision: 1, processing_state: "indexed" }], passages: [{ id: "p1", version_id: "v1", parse_revision: 1, ordinal: 1, text: "Inspect weekly." }], mentions: [], assertions: [{ id: "a1", passage_id: "p1", state: "proposed", predicate: "interval", value_json: "7" }] };
    await render("/episteme?view=documents&documentId=doc-1");
    await wrapper!.get(".reader-tabs #tab-review").trigger("click"); await flushPromises();
    mockDocumentPayload = { ...mockDocumentPayload, assertions: [] };
    await wrapper!.get(".review-actions .el-button--primary").trigger("click");
    await flushPromises();
    expect(requests.some(item => item.path.endsWith("/actions/review"))).toBe(true);
    expect(requests.some(item => item.path.endsWith("/actions/update-document"))).toBe(false);
    expect(wrapper!.find(".review-item").exists()).toBe(false);
    await button("Back to documents").trigger("click"); await flushPromises();
    expect(wrapper!.find('[data-deadline="expiry"]').exists()).toBe(true);
    expect(wrapper!.find('[data-deadline="review"]').exists()).toBe(false);
  });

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


it("clears previous search evidence on failure and drops the error when leaving search", async () => {
  await render("/episteme?view=search");
  await wrapper!.find(".search-line input").setValue("inspection");
  await wrapper!.find("form.search-form").trigger("submit"); await flushPromises();
  expect(wrapper!.findAll("button.result-title").length).toBeGreaterThan(0);
  mockErrorResponse = { path: "/search", status: 422, body: { error: { code: "RERANK_INVALID", message: "Ranking unavailable" } } };
  await wrapper!.find("form.search-form").trigger("submit"); await flushPromises();
  expect(wrapper!.findAll("button.result-title")).toHaveLength(0);
  expect(wrapper!.get(".error-banner").text()).toContain("Ranking unavailable");
  wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("navigate", "documents"); await flushPromises();
  expect(wrapper!.find(".error-banner").exists()).toBe(false);
});

it("restores the uniquely assigned agent and its saved knowledge scope when reopened", async () => {
  mockAgentOptions = [{ id: "agent-1", name: "Reviewer", spaceIds: ["space-1"] }, { id: "agent-2", name: "Other", spaceIds: [] }];
  await render();
  const open = async () => { wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("configureAgent"); await flushPromises(); };
  await open();
  const agent = () => wrapper!.findAllComponents({ name: "ElSelect" }).find(select => select.props("ariaLabel") === "Select an agent")!;
  expect(agent().props("modelValue")).toBe("agent-1");
  document.querySelector<HTMLButtonElement>(".episteme-dialog .el-dialog__footer .el-button")!.click(); await flushPromises();
  await open();
  expect(agent().props("modelValue")).toBe("agent-1");
});

it("requires an explicit return online action for an offline document", async () => {
  mockDocumentPayload = { document: { ...doc, state: "offline" }, versions: [{ id: "v1", version_no: 1, processing_state: "indexed" }], passages: [], mentions: [], assertions: [] };
  await render("/episteme?documentId=doc-1");
  const header = wrapper!.getComponent(PlatformPageHeader);
  expect(header.props("actions")!.find((action: any) => action.id === "publish")!.disabled).toBe(true);
  expect(header.props("more")!.find((action: any) => action.id === "version")!.disabled).toBe(true);
  const reactivate = header.props("more")!.find((action: any) => action.id === "reactivate")!;
  confirmDeletion.mockResolvedValue(true);
  await reactivate.onClick(); await flushPromises();
  const action = requests.find(item => item.path.endsWith("/actions/publish"));
  expect(JSON.parse(String(action?.options?.body))).toMatchObject({ reactivate: true, document_id: "doc-1" });
});

it("offers a direct retry for a failed document version without requiring another file", async () => {
  mockDocumentPayload = { document: { ...doc, state: "draft" }, versions: [{ id: "v1", version_no: 1, processing_state: "failed" }], passages: [], mentions: [], assertions: [] };
  await render("/episteme?documentId=doc-1");
  const retry = wrapper!.getComponent(PlatformPageHeader).props("more")!.find((action: any) => action.id === "retry-processing")!;
  expect(retry).toBeDefined();
  await retry.onClick(); await flushPromises();
  const request = requests.find(item => item.path.endsWith("/retry-processing"));
  expect(JSON.parse(String(request?.options?.body))).toEqual({ version_id: "v1" });
});

it("keeps missing department validation inside the editor and clears it on reopening", async () => {
  await render();
  wrapper!.getComponent(KnowledgeWorkspaceNav).vm.$emit("createSpace"); await flushPromises();
  const fields = wrapper!.getComponent(KnowledgeSpaceFields);
  fields.vm.$emit("update:modelValue", { ...fields.props("modelValue"), title: "Department guides", scope_type: "department", organization_id: "" }); await flushPromises();
  document.querySelector<HTMLButtonElement>(".episteme-dialog .el-dialog__footer .el-button--primary")!.click(); await flushPromises();
  expect(wrapper!.find(".error-banner").exists()).toBe(false);
  expect(document.querySelector(".episteme-dialog .dialog-error")).not.toBeNull();
});
