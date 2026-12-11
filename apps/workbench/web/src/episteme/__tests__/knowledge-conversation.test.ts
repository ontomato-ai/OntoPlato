import { afterEach, expect, it, vi } from "vitest";
import { DOMWrapper, mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import KnowledgeConversation from "../KnowledgeConversation.vue";

let wrapper: VueWrapper | undefined;
afterEach(() => { wrapper?.unmount(); document.body.innerHTML = ""; });
const answer = { status: "answered", route: "narrative", recordId: "qa-1", sentences: [{ text: "Inspect weekly.", citations: [{ kind: "passage", id: "p1", documentId: "d1", versionId: "v1", title: "Guide", href: "/episteme?documentId=d1&passageId=p1" }] }] };
function render(request = vi.fn(async (_path: string, _body?: unknown, _signal?: AbortSignal) => answer)) {
  wrapper = mount(KnowledgeConversation, { attachTo: document.body, props: { spaceId: "s1", spaceTitle: "Inspection", documentCount: 2, request }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
  return request;
}
it("asks within the selected scope and emits the exact versioned citation", async () => {
  const request = render();
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("form").trigger("submit"); await flushPromises();
  expect(request).toHaveBeenCalledWith("/answer", { space_id: "s1", query: "Inspection interval?", route: "auto", version_scope: "current" }, expect.any(AbortSignal));
  expect(wrapper!.text()).toContain("Inspect weekly.");
  await wrapper!.get(".sentence-citations button").trigger("click");
  expect(wrapper!.emitted("cite")?.[0]).toEqual([answer.sentences[0].citations[0]]);
  expect(wrapper!.emitted("completed")?.[0][0]).toMatchObject({ id: "qa-1", answer });
});
it("rejects duplicate submission and ignores a late answer after changing knowledge spaces", async () => {
  let resolve!: (value: typeof answer) => void;
  const request = vi.fn((_path: string, _body?: unknown, _signal?: AbortSignal) => new Promise<typeof answer>(done => { resolve = done; }));
  render(request);
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("form").trigger("submit");
  await wrapper!.get("form").trigger("submit");
  expect(request).toHaveBeenCalledTimes(1);
  const signal = request.mock.calls[0][2] as AbortSignal;
  await wrapper!.setProps({ spaceId: "s2" });
  expect(signal.aborted).toBe(true);
  resolve(answer); await flushPromises();
  expect(wrapper!.find(".inquiry-answer").exists()).toBe(false);
  expect(wrapper!.emitted("completed")).toBeUndefined();
});
it("preserves errors with a retry and does not treat a cancelled request as a completed answer", async () => {
  const request = render(vi.fn().mockRejectedValueOnce(new Error("Unavailable")).mockResolvedValue(answer));
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("form").trigger("submit"); await flushPromises();
  expect(wrapper!.get('[role="alert"]').text()).toContain("Unavailable");
  await wrapper!.get(".answer-error button").trigger("click"); await flushPromises();
  expect(request).toHaveBeenCalledTimes(2);
  expect(wrapper!.findAll(".inquiry-question")[1].text()).toBe("Inspection interval?");
});
it("keeps multiline input and IME confirmation from prematurely submitting", async () => {
  const request = render();
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("textarea").trigger("keydown", { key: "Enter", shiftKey: true });
  await wrapper!.get("textarea").trigger("keydown", { key: "Enter", isComposing: true });
  expect(request).not.toHaveBeenCalled();
  await wrapper!.get("textarea").trigger("keydown", { key: "Enter" }); await flushPromises();
  expect(request).toHaveBeenCalledTimes(1);
});

it("preserves a pending answer and draft when the floating inquiry is folded", async () => {
  let resolve!: (value: typeof answer) => void;
  const request = vi.fn((_path: string, _body?: unknown, _signal?: AbortSignal) => new Promise<typeof answer>(done => { resolve = done; }));
  render(request);
  await wrapper!.setProps({ floating: true });
  expect(wrapper!.get("form").isVisible()).toBe(false);
  await wrapper!.get('button[aria-label="Open knowledge inquiry"]').trigger("click");
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("form").trigger("submit");
  await wrapper!.get("textarea").setValue("A follow-up draft");
  await wrapper!.get('button[aria-label="Collapse knowledge inquiry"]').trigger("click");
  expect(request.mock.calls[0][2]?.aborted).toBe(false);
  resolve(answer); await flushPromises();
  await wrapper!.get('button[aria-label="Open knowledge inquiry"]').trigger("click");
  expect(wrapper!.get(".inquiry-answer").isVisible()).toBe(true);
  expect(wrapper!.get(".inquiry-answer").text()).toContain("Inspect weekly.");
  expect((wrapper!.get("textarea").element as HTMLTextAreaElement).value).toBe("A follow-up draft");
});

it("submits the chosen answer mode and version range from the scope options", async () => {
  const request = render();
  await wrapper!.get('.scope-toggle').trigger("click");
  await flushPromises();
  await new DOMWrapper(document.querySelector<HTMLInputElement>('input[name="knowledge-answer-mode"][value="narrative"]')!).setValue();
  await new DOMWrapper(document.querySelector('.scope-version-select .el-select__wrapper')!).trigger("click");
  await flushPromises();
  const historicalOption = Array.from(document.querySelectorAll('.el-select-dropdown__item')).find(option => option.textContent?.trim() === "Historical versions");
  expect(historicalOption).toBeDefined();
  await new DOMWrapper(historicalOption!).trigger("click");
  await wrapper!.get("textarea").setValue("What changed?");
  await wrapper!.get("form").trigger("submit"); await flushPromises();
  expect(request).toHaveBeenCalledWith("/answer", { space_id: "s1", query: "What changed?", route: "narrative", version_scope: "history" }, expect.any(AbortSignal));
});
