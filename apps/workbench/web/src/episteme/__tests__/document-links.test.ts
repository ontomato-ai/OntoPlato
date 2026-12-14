import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import DocumentLinks from "../DocumentLinks.vue";
import { KnowledgeEvidence } from "../knowledge";
const link = { id: "m", state: "confirmed", documentId: "current", documentTitle: "Report", documentState: "active", historical: false, versionId: "v1", versionNo: 1, passageId: "p", quote: "pump", text: "Check pump", location: {}, context: [] };
const objects = ["A", "B"].map(objectId => ({ className: "Pump", objectId, label: "Same pump name", description: objectId, links: [link] }));
let wrapper: VueWrapper | undefined;
afterEach(() => wrapper?.unmount());
function render(request: (path: string, body?: unknown) => Promise<any>) {
  wrapper = mount(DocumentLinks, { props: { documentId: "current", documentTitle: "Report", versionId: "v1", spaceId: "s", request }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
}
it("expands a chosen identity and lets readers verify both sources at their saved versions", async () => {
  const related = { ...link, id: "m2", documentId: "manual", documentTitle: "Manual", versionId: "v4", versionNo: 4, passageId: "p2" };
  const request = vi.fn(async (path: string) => path === "/document-links" ? { objects } : { links: [link, related, { ...related, id: "candidate", state: "proposed", documentId: "candidate" }] });
  render(request); await flushPromises();
  expect(request.mock.calls.every(([path]) => path === "/document-links")).toBe(true);
  await wrapper!.findAll("button.object")[1].trigger("click"); await flushPromises();
  expect(request).toHaveBeenLastCalledWith("/object-backlinks", { space_id: "s", class_name: "Pump", object_id: "B" });
  expect(wrapper!.findAll("button.document")).toHaveLength(1);
  await wrapper!.get("button.document").trigger("click"); await flushPromises();
  const evidence = wrapper!.findAllComponents(KnowledgeEvidence);
  expect(evidence.map(row => row.props("link").passageId)).toEqual(["p", "p2"]);
  evidence[1].vm.$emit("open", { documentId: "manual", versionId: "v4", passageId: "p2" });
  expect(wrapper!.emitted("open")![0]).toEqual([{ documentId: "manual", versionId: "v4", passageId: "p2" }]);
});
it("does not attach a late expansion to a different selected object", async () => {
  let finish!: (value: unknown) => void;
  const request = vi.fn(async (path: string, body?: unknown) => {
    const params = body as { version_id?: string; object_id?: string } | undefined;
    if (path === "/document-links") return params?.version_id ? { objects } : { relations: [] };
    if (params?.object_id === "A") return new Promise(resolve => { finish = resolve; });
    return { links: [{ ...link, documentId: "B-guide", documentTitle: "B guide" }] };
  });
  render(request); await flushPromises();
  await wrapper!.findAll("button.object")[0].trigger("click");
  await wrapper!.findAll("button.object")[1].trigger("click"); await flushPromises();
  finish({ links: [{ ...link, documentId: "A-guide", documentTitle: "A guide" }] }); await flushPromises();
  expect(wrapper!.get("button.document").text()).toContain("B guide");
});
it("clears unrelated evidence when filtering removes the selected document", async () => {
  const related = { ...link, id: "manual-mention", documentId: "manual", documentTitle: "Manual", documentType: "manual", passageId: "manual-p" };
  render(async path => path === "/document-links" ? { objects } : { links: [related] });
  await flushPromises();
  await wrapper!.get("button.object").trigger("click"); await flushPromises();
  await wrapper!.get("button.document").trigger("click"); await flushPromises();
  expect(wrapper!.findAllComponents(KnowledgeEvidence).some(row => row.props("link").documentId === "manual")).toBe(true);
  await wrapper!.get('.related-filters input').setValue("missing document"); await flushPromises();
  expect(wrapper!.findAllComponents(KnowledgeEvidence).some(row => row.props("link").documentId === "manual")).toBe(false);
  expect(wrapper!.findAll("button.document")).toHaveLength(0);
});
it("can find and expand objects beyond the initial graph page without confusing homonyms", async () => {
  const many = Array.from({ length: 18 }, (_, index) => ({ ...objects[0], objectId: `P-${index}` }));
  const request = vi.fn(async (path: string) => path === "/document-links" ? { objects: many } : { links: [] });
  render(request); await flushPromises();
  await wrapper!.get('.connections-toolbar input').setValue("P-17"); await flushPromises();
  await wrapper!.get("button.object").trigger("click"); await flushPromises();
  expect(request).toHaveBeenLastCalledWith("/object-backlinks", { space_id: "s", class_name: "Pump", object_id: "P-17" });
});
it("preserves the chosen object's evidence when switching between graph and list", async () => {
  const related = { ...link, id: "related", documentId: "manual", documentTitle: "Manual" };
  render(async path => path === "/document-links" ? { objects } : { links: [related] });
  await flushPromises(); await wrapper!.findAll("button.object")[0].trigger("click"); await flushPromises();
  await wrapper!.get("button.document").trigger("click"); await flushPromises();
  await wrapper!.get('.connection-views [role="tab"]:last-child').trigger("click"); await flushPromises();
  expect(wrapper!.get("button.object[aria-pressed='true']").text()).toContain("A");
  expect(wrapper!.findAllComponents(KnowledgeEvidence).some(row => row.props("link").documentId === "manual")).toBe(true);
});
it("does not show a previous version's pending graph after the reader switches versions", async () => {
  let finish!: (value: unknown) => void;
  const request = vi.fn(async (path: string, body?: unknown) => {
    const params = body as { version_id?: string } | undefined;
    if (path === "/document-links" && params?.version_id === "v1") return new Promise(resolve => { finish = resolve; });
    if (path === "/document-links" && params?.version_id === "v2") return { objects: [objects[1]] };
    if (path === "/document-links") return { relations: [] };
    return { links: [] };
  });
  render(request); await wrapper!.setProps({ versionId: "v2" }); await flushPromises();
  finish({ objects: [objects[0]] }); await flushPromises();
  await wrapper!.get("button.object").trigger("click");
  expect(request).toHaveBeenLastCalledWith("/object-backlinks", { space_id: "s", class_name: "Pump", object_id: "B" });
});
