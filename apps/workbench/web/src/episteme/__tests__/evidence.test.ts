import { afterEach, expect, it } from "vitest";
import { mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import KnowledgeEvidence from "../KnowledgeEvidence.vue";
import type { KnowledgeBacklink } from "@ontomato/contracts/episteme";
let wrapper: VueWrapper | undefined;
afterEach(() => wrapper?.unmount());
const link: KnowledgeBacklink = { id: "m", state: "confirmed", documentId: "doc", documentTitle: "Inspection", documentState: "offline", historical: true, versionId: "historic", versionNo: 2, passageId: "p", text: "pump one; pump two", quote: "pump", quoteStart: 10, quoteEnd: 14, location: {}, context: [] };
function render() { wrapper = mount(KnowledgeEvidence, { props: { link, expanded: true }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } }); }
it("highlights the cited occurrence when the same wording appears twice and opens its historical version", async () => {
  render();
  expect(wrapper!.get(".source-paragraph").element.childNodes[0].textContent).toBe("pump one; ");
  expect(wrapper!.get("mark").text()).toBe("pump");
  await wrapper!.get(".open-source").trigger("click");
  expect(wrapper!.emitted("open")![0]).toEqual([{ documentId: "doc", passageId: "p", versionId: "historic" }]);
});
it("renders source markup as text and resets expanded context when the cited evidence changes", async () => {
  render();
  await wrapper!.setProps({ expanded: false, link: { ...link, id: "other", text: "<script>untrusted</script>", quote: "<script>untrusted</script>", quoteStart: 0, quoteEnd: 26 } });
  expect(wrapper!.find(".evidence-context").exists()).toBe(false);
  expect(wrapper!.find("script").exists()).toBe(false);
  await wrapper!.get(".context-toggle").trigger("click");
  expect(wrapper!.get(".source-paragraph").text()).toBe("<script>untrusted</script>");
});
