import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import ElementPlus from "element-plus";
import { createI18n } from "vue-i18n";
import DocumentGraph from "../DocumentGraph.vue";

vi.mock("@ontomato/foundation-ui/graph/g6", () => ({
  G6GraphCanvas: { name: "G6GraphCanvas", props: ["nodes", "edges"], methods: { fit: async () => true }, emits: ["update:selected", "update:selectedEdges"], template: '<div class="graph-stub" />' },
  layoutByForce: () => ({ positions: new Map() }),
}));
let wrapper: VueWrapper | undefined;
afterEach(() => wrapper?.unmount());
const dataset = {
  documents: ["a", "b", "isolated"].map(id => ({ id, title: id, documentType: "manual", state: "active" })),
  objects: [{ className: "Pump", objectId: "P-1", label: "Pump one", mentions: ["a", "b"].map(id => ({ documentId: id, versionId: `v-${id}`, passageId: `p-${id}` })) }],
};
function render(request: (path: string, body?: unknown, signal?: AbortSignal) => Promise<unknown>) {
  wrapper = mount(DocumentGraph, { props: { spaceId: "s", revision: 1, request }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
}
it("never draws a previous space when its request completes late", async () => {
  let finish!: (value: unknown) => void;
  render(vi.fn().mockImplementationOnce(() => new Promise(resolve => { finish = resolve; })).mockResolvedValue({ documents: [], objects: [] }));
  await wrapper!.setProps({ spaceId: "next" }); await flushPromises();
  finish(dataset); await flushPromises();
  expect(wrapper!.findAll(".document-row")).toHaveLength(0);
});
it("opens the exact source version from a selected shared-object connection", async () => {
  render(async path => path === "/document-graph" ? dataset : {
    versions: [{ id: `v-${path.at(-1)}`, filename: "guide.md", parse_revision: 2 }],
    passages: [{ id: `p-${path.at(-1)}`, version_id: `v-${path.at(-1)}`, parse_revision: 2, text: "Pump one evidence", location: { startLine: 4 } }],
  });
  await flushPromises();
  wrapper!.getComponent({ name: "G6GraphCanvas" }).vm.$emit("update:selectedEdges", [JSON.stringify(["a", "b"])]);
  await flushPromises();
  expect(wrapper!.findAll(".source-evidence article")).toHaveLength(2);
  await wrapper!.findAll(".source-link")[1].trigger("click");
  expect(wrapper!.emitted("open")![0]).toEqual(["b", "p-b", "v-b"]);
});
