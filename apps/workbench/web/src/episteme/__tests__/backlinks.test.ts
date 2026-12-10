import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import ObjectBacklinks from "../ObjectBacklinks.vue";
import KnowledgeEvidence from "../KnowledgeEvidence.vue";
import { nodeApiPost } from "@ontomato/platform-core/utils/api";
vi.mock("@ontomato/platform-core/utils/api", () => ({ nodeApiPost: vi.fn() }));
let wrapper: VueWrapper | undefined;
afterEach(() => { wrapper?.unmount(); vi.resetAllMocks(); });
const source = { id: "m", documentId: "d", documentTitle: "Manual", documentState: "active", historical: false, versionId: "v2", versionNo: 2, passageId: "p", quote: "pump", text: "Inspect pump", context: [], location: { page: 2 } };
const response = (objectId: string) => ({ object: { objectId, className: "Pump", label: objectId, description: "" }, canReview: true, canAddAlias: true,
  links: [{ ...source, state: "confirmed" }, { ...source, id: "candidate", state: "proposed" }] });
function render(editable = true) {
  wrapper = mount(ObjectBacklinks, { props: { spaceId: "s", className: "Pump", objectId: "A", editable }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
}
it("separates candidate review and alias actions from confirmed evidence and opens its exact version", async () => {
  vi.mocked(nodeApiPost).mockResolvedValue(response("A"));
  render(); await flushPromises();
  expect(wrapper!.findAllComponents(KnowledgeEvidence)).toHaveLength(1);
  const evidence = wrapper!.getComponent(KnowledgeEvidence);
  await evidence.get("button.open-source").trigger("click");
  expect(wrapper!.emitted("open")![0]).toEqual([{ documentId: "d", passageId: "p", versionId: "v2" }]);
  evidence.vm.$emit("open", { documentId: "d", passageId: "p", versionId: "v2" });
  const tabs = wrapper!.getComponent({ name: "ElTabs" });
  tabs.vm.$emit("update:modelValue", "proposed"); await flushPromises();
  expect(wrapper!.getComponent(KnowledgeEvidence).props("link").id).toBe("candidate");
  const review = wrapper!.getComponent(KnowledgeEvidence).get("button.review-link");
  await review.trigger("click");
  expect(wrapper!.emitted("review")![0][0]).toMatchObject({ id: "candidate" });
  expect(wrapper!.emitted("alias")).toBeUndefined();
});
it("does not display reviewer actions on a read-only object projection", async () => {
  vi.mocked(nodeApiPost).mockResolvedValue(response("A"));
  render(false); await flushPromises();
  expect(wrapper!.findAllComponents({ name: "ElTabPane" })).toHaveLength(1);
  expect(wrapper!.findAllComponents(KnowledgeEvidence).map(row => row.props("link").state)).toEqual(["confirmed"]);
  expect(wrapper!.getComponent(KnowledgeEvidence).findAll("button")).toHaveLength(2);
});
it("ignores a stale object response after selecting another object", async () => {
  let finish!: (value: unknown) => void;
  vi.mocked(nodeApiPost).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; })).mockResolvedValueOnce(response("B"));
  render(); await wrapper!.setProps({ objectId: "B" }); await flushPromises();
  finish(response("A")); await flushPromises();
  expect(wrapper!.get(".identity").text()).toContain("B");
  expect(wrapper!.get(".identity").text()).not.toContain("A");
});
it("keeps same-title documents separate and filters evidence before grouping", async () => {
  const payload = response("A");
  payload.links = [{ ...source, state: "confirmed" }, { ...source, id: "other", documentId: "d2", text: "Inspect valve", state: "confirmed" }];
  vi.mocked(nodeApiPost).mockResolvedValue(payload);
  render(); await flushPromises();
  expect(wrapper!.findAll(".backlink-group")).toHaveLength(2);
  await wrapper!.get(".backlink-filters input").setValue("valve"); await flushPromises();
  expect(wrapper!.getComponent(KnowledgeEvidence).props("link").documentId).toBe("d2");
  await wrapper!.get("button.group-heading").trigger("click"); await flushPromises();
  expect(wrapper!.findAllComponents(KnowledgeEvidence)).toHaveLength(0);
});
it("exposes later document groups through pagination instead of dropping their evidence", async () => {
  vi.mocked(nodeApiPost).mockResolvedValue({ ...response("A"), links: Array.from({ length: 13 }, (_, index) => ({ ...source, id: `m-${index}`, documentId: `d-${index}`, documentTitle: `Manual ${String(index).padStart(2, '0')}`, state: "confirmed" })) });
  render(); await flushPromises();
  wrapper!.getComponent({ name: "ElPagination" }).vm.$emit("update:current-page", 2); await flushPromises();
  expect(wrapper!.findAllComponents(KnowledgeEvidence).map(row => row.props("link").documentId)).toContain("d-12");
});
