import { afterEach, expect, it, vi } from "vitest";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import CitationExcerpt from "../CitationExcerpt.vue";

let wrapper: VueWrapper | undefined;
afterEach(() => { wrapper?.unmount(); wrapper = undefined; });
const passages = [
  { id: "heading", text: "## Preparation" },
  { id: "before", text: "Prior evidence." },
  { id: "p", text: "Prepare **original evidence**.", heading_path: '["Manual", "Handover"]' },
  { id: "after", text: "> Unverified items remain open." },
];
function render(selectedId = "p") {
  wrapper = mount(CitationExcerpt, { props: { passages, selectedId, markdown: true }, global: {
    plugins: [createI18n({ legacy: false, locale: "en", messages: {} })],
  } });
  return wrapper;
}

it("shows the cited passage immediately and expands only neighboring evidence", async () => {
  const view = render();
  await vi.waitFor(() => expect(view.find("strong").text()).toBe("original evidence"));
  expect(view.findAll(".passage")).toHaveLength(1);
  expect(view.text()).not.toContain("Prior evidence.");
  await view.get('[aria-expanded="false"]').trigger("click");
  await flushPromises();
  expect(view.text()).toContain("Prior evidence.");
  expect(view.find("blockquote").text()).toBe("Unverified items remain open.");
  expect(view.text()).not.toContain("## Preparation");
  await view.setProps({ selectedId: "after" });
  expect(view.find(".excerpt-context").exists()).toBe(false);
  expect(view.findAll(".passage")).toHaveLength(1);
});

it("never substitutes another passage for a missing historical citation", async () => {
  const view = render("missing");
  expect(view.find(".passage").exists()).toBe(false);
  expect(view.find(".citation-missing").exists()).toBe(true);
  await view.get("button").trigger("click");
  expect(view.emitted("source")).toHaveLength(1);
});

it("shows the cited video frame and its timestamp above the source excerpt", () => {
  wrapper = mount(CitationExcerpt, { props: { passages, selectedId: "p", markdown: true, image: "blob:frame", frameLocation: "0:15" }, global: {
    plugins: [createI18n({ legacy: false, locale: "en", messages: {} })],
  } });
  expect(wrapper.get(".excerpt-frame img").attributes("src")).toBe("blob:frame");
  expect(wrapper.get(".excerpt-frame figcaption").text()).toBe("Video frame · 0:15");
});
