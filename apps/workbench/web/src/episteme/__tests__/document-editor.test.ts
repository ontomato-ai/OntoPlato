import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { defineComponent, nextTick, onMounted } from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
const mocks = vi.hoisted(() => ({ load: vi.fn(), confirm: vi.fn() }));
vi.mock("@ontomato/panel-runtime", () => ({ loadDomainComponent: mocks.load }));
vi.mock("@ontomato/platform-shell", async original => ({ ...await original<Record<string, unknown>>(), confirmDanger: mocks.confirm }));
import KnowledgeDocumentEditor from "../KnowledgeDocumentEditor.vue";
let wrapper: VueWrapper | undefined;
const sends: RequestInit[] = [];
let refuseSave = false;
const RuntimeEditor = defineComponent({
  props: { documentFile: File, mode: {type: String, default: "edit"}, exportRequest: {type: String, default: ""} }, emits: ["document-status", "document-exported"],
  setup(_props, { emit }) { onMounted(() => emit("document-status", { state: "ready" })); },
  template: '<textarea aria-label="Document content" @input="$emit(\'document-status\', {state: \'dirty\'})" />',
});
beforeEach(() => {
  sends.length = 0; refuseSave = false;
  mocks.load.mockResolvedValue(RuntimeEditor); mocks.confirm.mockResolvedValue(false);
  vi.stubGlobal("fetch", vi.fn(async (input: string, options?: RequestInit) => {
    if (input.includes("/editor?")) return Response.json({ filename: "guide.md", base: { version_id: "v1", revision: 3, current_version_id: "v1" },
      component: { componentId: "domain-component:11111111-1111-4111-8111-111111111111", domainId: "domain-a", revision: 1, source: { template: "<div />" } } });
    if (input.endsWith("/source")) return new Response("Original source");
    sends.push(options!);
    return refuseSave ? Response.json({ error: { code: "EPISTEME_DOCUMENT_REVISION_CHANGED" } }, { status: 409 })
      : Response.json({ results: [{ version_id: "v2", runId: "run", state: "pending" }] }, { status: 202 });
  }));
});
afterEach(() => { wrapper?.unmount(); wrapper = undefined; vi.clearAllMocks(); vi.unstubAllGlobals(); });
async function render() {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/episteme", component: { template: "<div />" } }] });
  await router.push("/episteme?documentId=doc"); await router.isReady();
  wrapper = mount(KnowledgeDocumentEditor, { props: { documentId: "doc", versionId: "v1", api: "/api", headers: () => ({ tk: "reader" }) },
    global: { plugins: [router, ElementPlus, createI18n({ legacy: false, locale: "en", messages: { en: {} } })] } });
  await flushPromises();
  return wrapper;
}
async function exportCurrent(value: string) {
  const runtime = wrapper!.getComponent(RuntimeEditor);
  const button = wrapper!.findAll("button").find(button => button.attributes("type") === "button" && button.classes().includes("el-button--primary"))!;
  await button.trigger("click"); await nextTick();
  runtime.vm.$emit("document-exported", new File([value], "guide.md", { type: "text/markdown" }), runtime.props("exportRequest"));
  await flushPromises();
}
it("passes the authorized source into the shared editor and saves a complete new file with its base snapshot", async () => {
  await render();
  const runtime = wrapper!.getComponent(RuntimeEditor);
  expect(runtime.props("documentFile")).toBeInstanceOf(File);
  expect(runtime.props("mode")).toBe("edit");
  await runtime.get("textarea").setValue("Changed source");
  await exportCurrent("Changed source");
  const form = sends[0].body as FormData;
  expect(JSON.parse(String(form.get("base")))).toMatchObject({ version_id: "v1", revision: 3, current_version_id: "v1" });
  expect((form.get("file") as File).name).toBe("guide.md");
  expect(wrapper!.emitted("saved")?.[0]?.[0]).toMatchObject({ results: [{ version_id: "v2" }] });
});
it("retains the editor after a save conflict and exports fresh content when retrying", async () => {
  refuseSave = true; await render();
  const runtime = wrapper!.getComponent(RuntimeEditor);
  await runtime.get("textarea").setValue("First draft"); await exportCurrent("First draft");
  expect(wrapper!.emitted("saved")).toBeUndefined();
  expect(runtime.find("textarea").exists()).toBe(true);
  await runtime.get("textarea").setValue("Revised draft"); await exportCurrent("Revised draft");
  expect((sends[1].body as FormData).get("file")).not.toBe((sends[0].body as FormData).get("file"));
  expect((sends[1].headers as Record<string, string>)["Idempotency-Key"]).toBe((sends[0].headers as Record<string, string>)["Idempotency-Key"]);
});
it("guards closing and browser unload while dirty and leaves no unload guard after a successful save", async () => {
  await render();
  await wrapper!.getComponent(RuntimeEditor).get("textarea").setValue("draft");
  expect(await (wrapper!.vm as unknown as { beforeLeave(): Promise<boolean> }).beforeLeave()).toBe(false);
  const event = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(event); expect(event.defaultPrevented).toBe(true);
  await exportCurrent("draft");
  const clean = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(clean); expect(clean.defaultPrevented).toBe(false);
});
it("ignores stale export responses and never submits a different format", async () => {
  await render();
  const runtime = wrapper!.getComponent(RuntimeEditor);
  await runtime.get("textarea").setValue("draft");
  runtime.vm.$emit("document-exported", new File(["bad"], "guide.md"), "stale"); await flushPromises();
  expect(sends).toHaveLength(0);
  const save = wrapper!.findAll("button").find(button => button.classes().includes("el-button--primary"))!;
  await save.trigger("click"); await nextTick();
  runtime.vm.$emit("document-exported", new File(["bad"], "guide.pdf"), runtime.props("exportRequest")); await flushPromises();
  expect(sends).toHaveLength(0);
  expect(wrapper!.emitted("saved")).toBeUndefined();
});
