import { afterEach, expect, it, vi } from "vitest";
import { DOMWrapper, mount, flushPromises, type VueWrapper } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus from "element-plus";
import KnowledgeConversation from "../KnowledgeConversation.vue";
import { copyText } from "@ontomato/foundation-ui/clipboard";

vi.mock("@ontomato/foundation-ui/clipboard", () => ({ copyText: vi.fn(async () => true) }));

let wrapper: VueWrapper | undefined;
afterEach(() => { wrapper?.unmount(); document.body.innerHTML = ""; });
const answer = { status: "answered", route: "narrative", recordId: "qa-1", sentences: [{ text: "Inspect weekly.", citations: [{ kind: "passage", id: "p1", documentId: "d1", versionId: "v1", title: "Guide", href: "/episteme?documentId=d1&passageId=p1" }] }] };
function render(request = vi.fn(async (_path: string, _body?: unknown, _signal?: AbortSignal) => answer)) {
  wrapper = mount(KnowledgeConversation, { attachTo: document.body, props: { spaceId: "s1", spaceTitle: "Inspection", documentCount: 2, request }, global: { plugins: [ElementPlus, createI18n({ legacy: false, locale: "en", messages: {} })] } });
  return request;
}
it("disables composer uploads when the current space is read-only", async () => {
  render();
  await wrapper!.setProps({ canUpload: false });
  await flushPromises();
  const upload = wrapper!.findAll('.composer-options > button')[0];
  expect((upload.element as HTMLButtonElement).disabled).toBe(true);
  await upload.trigger("click");
  expect(wrapper!.emitted("upload")).toBeUndefined();
  await wrapper!.setProps({ canUpload: true });
  await upload.trigger("click");
  expect(wrapper!.emitted("upload")).toHaveLength(1);
});
it("asks within the selected scope and emits the exact versioned citation", async () => {
  const request = render();
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("form").trigger("submit"); await flushPromises();
  expect(request).toHaveBeenCalledWith("/answer", { space_id: "s1", query: "Inspection interval?", route: "auto", version_scope: "current" }, expect.any(AbortSignal));
  expect(wrapper!.text()).toContain("Inspect weekly.");
  await wrapper!.get(".knowledge-inline-citation").trigger("click");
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


async function askQuestion() {
  await wrapper!.get("textarea").setValue("Inspection interval?");
  await wrapper!.get("form").trigger("submit");
  await flushPromises();
}

it("numbers a repeated source consistently and derives evidence type from citations", async () => {
  const mixed = { ...answer, sentences: [answer.sentences[0], { text: "One inspection is due.", citations: [answer.sentences[0].citations[0], { kind: "fact", id: "f1", title: "Inspection count", href: "/fact/f1" }] }] };
  render(vi.fn().mockResolvedValue(mixed));
  await askQuestion();
  expect(wrapper!.get("[data-source-kind]").attributes("data-source-kind")).toBe("mixed");
  expect(wrapper!.findAll(".knowledge-inline-citation").map(button => button.text())).toEqual(["1", "1", "2"]);
  await wrapper!.findAll(".knowledge-inline-citation")[2].trigger("click");
  expect(wrapper!.emitted("cite")?.[0]).toEqual([mixed.sentences[1].citations[1]]);
  await wrapper!.get('.answer-action[aria-label="Copy answer"]').trigger("click");
  expect(copyText).toHaveBeenCalledWith(expect.stringContaining("One inspection is due. [1] [2]"));
  expect(copyText).toHaveBeenCalledWith(expect.stringContaining("[2] Inspection count"));
});

it("keeps helpful feedback pending until confirmed and blocks duplicate submission", async () => {
  let resolve!: () => void;
  const request = render(vi.fn().mockImplementation(path => path === "/answer" ? Promise.resolve(answer) : new Promise<void>(done => { resolve = done; })));
  await askQuestion();
  const button = wrapper!.get('.answer-action[aria-label="Helpful"]');
  await button.trigger("click");
  await button.trigger("click");
  expect(request.mock.calls.filter(([path]) => path === "/actions/feedback")).toHaveLength(1);
  expect(button.attributes("disabled")).toBeDefined();
  expect(wrapper!.find(".feedback-received").exists()).toBe(false);
  resolve(); await flushPromises();
  expect(wrapper!.find(".feedback-received").exists()).toBe(true);
});

it("preserves correction details after failure and retries against the same answer", async () => {
  const request = render(vi.fn().mockResolvedValueOnce(answer).mockRejectedValueOnce(new Error("Feedback unavailable")).mockResolvedValue({}));
  await askQuestion();
  await wrapper!.get('.answer-action[aria-label="Report an issue"]').trigger("click");
  await flushPromises();
  const dialog = new DOMWrapper(document.body);
  await dialog.get('.inquiry-correction textarea').setValue("The cited guide uses a different interval.");
  await dialog.get('.el-dialog__footer .el-button--primary').trigger("click");
  await flushPromises();
  expect(dialog.find('.inquiry-correction [role="alert"]').exists()).toBe(true);
  expect((dialog.get('.inquiry-correction textarea').element as HTMLTextAreaElement).value).toBe("The cited guide uses a different interval.");
  expect(wrapper!.find(".feedback-received").exists()).toBe(false);
  await dialog.get('.el-dialog__footer .el-button--primary').trigger("click");
  await flushPromises();
  expect(request).toHaveBeenLastCalledWith("/actions/feedback", { space_id: "s1", qa_id: "qa-1", helpful: "false", comment: expect.stringContaining("The cited guide uses a different interval.") });
  expect(wrapper!.find(".feedback-received").exists()).toBe(true);
});

it("discards a pending correction result when changing knowledge spaces", async () => {
  let resolve!: () => void;
  render(vi.fn().mockImplementation(path => path === "/answer" ? Promise.resolve(answer) : new Promise<void>(done => { resolve = done; })));
  await askQuestion();
  await wrapper!.get('.answer-action[aria-label="Report an issue"]').trigger("click");
  await flushPromises();
  await new DOMWrapper(document.body).get('.el-dialog__footer .el-button--primary').trigger("click");
  await wrapper!.setProps({ spaceId: "s2" });
  resolve(); await flushPromises();
  expect(wrapper!.find(".feedback-received").exists()).toBe(false);
  expect(wrapper!.find(".inquiry-answer").exists()).toBe(false);
});

it("marks a deleted historical citation without opening its source", async () => {
  render();
  const historical = structuredClone(answer);
  Object.assign(historical.sentences[0].citations[0], { availability: "deleted" });
  (wrapper!.vm as any).showRecord({ id: "qa-1", question: "Earlier question", answer: historical });
  await flushPromises();
  expect(wrapper!.get<HTMLButtonElement>(".knowledge-inline-citation").element.disabled).toBe(true);
  expect(wrapper!.get(".source-title").text()).toContain("Source deleted");
  expect(wrapper!.emitted("cite")).toBeUndefined();
});
