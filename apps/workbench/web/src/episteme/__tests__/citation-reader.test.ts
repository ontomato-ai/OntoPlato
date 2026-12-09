import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createMemoryHistory, createRouter } from "vue-router";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import EpistemePage from "../EpistemePage.vue";
import { citationPages } from "../citation-pages";

vi.mock("@ontomato/platform-auth", () => ({ getToken: () => "test-token", getApiKey: () => null, getUserInfo: () => ({ userId: "reader" }) }));
vi.mock("@ontomato/platform-web", () => ({ readRuntimeConfig: () => ({ apiBase: "/api" }) }));
let wrapper: VueWrapper | undefined;
afterEach(() => { wrapper?.unmount(); wrapper = undefined; vi.unstubAllGlobals(); vi.restoreAllMocks(); });

function document(id: string) {
  return { document: { id, title: id, space_id: "space", current_version_id: id, document_type: "manual", state: "active" },
    versions: [{ id, filename: `${id}.txt`, version_no: 1, parse_revision: 1, processing_state: "indexed" }],
    passages: [{ id: `${id}-passage`, document_id: id, version_id: id, parse_revision: 1, ordinal: 0, text: `Evidence ${id}`, heading_path: "[]", location: { startLine: 1 } }],
    mentions: [], assertions: [] };
}
async function open(address: string) {
  const router = createRouter({ history: createMemoryHistory(), routes: [{ path: "/agents/chat", component: {} }, { path: "/episteme", component: {} }] });
  await router.push("/agents/chat?sessionId=conversation");
  await router.isReady();
  vi.spyOn(Element.prototype, "scrollIntoView").mockImplementation(() => {});
  wrapper = mount(EpistemePage, { props: { address, embedded: true }, global: {
    plugins: [router, createI18n({ legacy: false, locale: "zh-CN", messages: {} }), ElementPlus],
    stubs: { ObjectPicker: true, DocumentFields: true, ObjectKnowledge: true },
  } });
  return router;
}

it("reads the cited document beside the conversation without loading management lists", async () => {
  const fetcher = vi.fn(async (url: string) => {
    expect(url).toBe("/api/episteme/documents/doc-1");
    return { ok: true, json: async () => document("doc-1") };
  });
  vi.stubGlobal("fetch", fetcher);
  const router = await open("/episteme?documentId=doc-1&passageId=doc-1-passage");
  await flushPromises();
  expect(wrapper!.find('.passage[data-selected="true"]').text()).toContain("Evidence doc-1");
  expect(router.currentRoute.value.fullPath).toBe("/agents/chat?sessionId=conversation");
  expect(wrapper!.find('a[target="_blank"]').attributes("href")).toContain("documentId=doc-1");
  // The stub refuses any unplanned request, including writes and management list reads.
  expect(fetcher.mock.calls.every(([url]) => url.includes("/documents/"))).toBe(true);
});

it("keeps the latest citation when an earlier document finishes loading later", async () => {
  let finishFirst!: (value: unknown) => void;
  const first = new Promise(resolve => { finishFirst = resolve; });
  vi.stubGlobal("fetch", vi.fn(async (url: string) => ({ ok: true,
    json: async () => url.endsWith("doc-1") ? first : document("doc-2"),
  })));
  await open("/episteme?documentId=doc-1&passageId=doc-1-passage");
  await wrapper!.setProps({ address: "/episteme?documentId=doc-2&passageId=doc-2-passage" });
  await flushPromises();
  expect(wrapper!.find('.passage[data-selected="true"]').text()).toContain("Evidence doc-2");
  finishFirst(document("doc-1"));
  await flushPromises();
  expect(wrapper!.find('.passage[data-selected="true"]').text()).toContain("Evidence doc-2");
});

it("routes only document citations to the native reader", () => {
  const resolve = citationPages(() => {});
  expect(resolve("/episteme?documentId=doc-1&passageId=p")?.props).toMatchObject({ embedded: true });
  expect(resolve("/episteme?view=terms")).toBeNull();
  expect(resolve("https://example.com/episteme?documentId=doc-1")).toBeNull();
});

it("keeps a historical version selected when its cited passage is no longer available", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({
    ...document("doc-1"), versions: [...document("doc-1").versions, { id: "old-version", filename: "old.txt", version_no: 0, parse_revision: 1, processing_state: "indexed" }],
  }) })));
  await open("/episteme?documentId=doc-1&passageId=missing&versionId=old-version");
  await flushPromises();
  expect(wrapper!.findAll(".passage")).toHaveLength(0);
  expect(wrapper!.get('a[target="_blank"]').attributes("href")).toContain("versionId=old-version");
});
