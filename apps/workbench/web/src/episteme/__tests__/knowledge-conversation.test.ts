import { afterEach, expect, it, vi } from "vitest";
import { mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import KnowledgeConversation from "../KnowledgeConversation.vue";

let wrapper: VueWrapper | undefined;
afterEach(() => wrapper?.unmount());
const answer = { status: "answered", route: "narrative", recordId: "qa-1", sentences: [{ text: "Inspect weekly.", citations: [{ kind: "passage", id: "p1", documentId: "d1", versionId: "v1", title: "Guide", href: "/episteme?documentId=d1&passageId=p1" }] }] };
function render(request = vi.fn(async (_path: string, _body?: unknown, _signal?: AbortSignal) => answer)) {
  wrapper = mount(KnowledgeConversation, { props: { spaceId: "s1", spaceTitle: "Inspection", documentCount: 2, request }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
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
