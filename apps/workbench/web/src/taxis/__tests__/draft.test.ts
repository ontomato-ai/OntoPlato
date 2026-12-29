import { flushPromises, mount } from "@vue/test-utils";
import { expect, it, vi } from "vitest";
import { apiPost } from "@ontomato/platform-core/utils/api";
import DraftDialog from "../DraftDialog.vue";

vi.mock("@ontomato/platform-core/utils/api", () => ({ apiPost: vi.fn() }));
vi.mock("@ontomato/platform-core/i18n", () => ({ currentWorkbenchLocale: () => "en" }));

it("requests only checked inputs and submits the user's edit against the completed draft revision", async () => {
  const target = { adapter: "builtin:ontoplato", agentRef: "writer" };
  const preview = {
    title: "Proposal",
    criteria: "Include totals",
    revision: 5,
    outputs: [{ item: "result" }],
    resources: [{ ...target, label: "Writer" }],
    inputs: [
      { slot: "usage", content: "Energy totals" },
      { slot: "other", content: "Other input" },
    ],
  };
  const writes: unknown[] = [];
  vi.mocked(apiPost).mockImplementation(async (path, data) => {
    if (path === "/taxis/executors") {
      expect(data).toEqual({ purpose: "draft", projectId: "p", assignmentId: "a", round: 2 });
      if (!writes.length) return { ...preview, drafts: [] };
      return {
        ...preview,
        revision: 7,
        drafts: [{ ...target, id: "d", item: "result", status: "succeeded", content: "First draft" }],
      };
    }
    const { id, param } = data;
    writes.push([id, param.expected_revision, JSON.parse(param.payload)]);
    return { data: { result: JSON.stringify({ answer: { projectId: "p", commandId: param.command_id } }) } };
  });
  const wrapper = mount(DraftDialog, {
    attachTo: document.body,
    props: {
      project: { id: "p", rev: 4 },
      assignment: { id: "a", round: 2 },
      actions: { RequestDraft: "generate", SubmitDeliverable: "submit" },
    },
  });
  try {
    await flushPromises();
    expect(wrapper.text()).toContain("Include totals");
    await wrapper.get('input[type="checkbox"]').setValue(true);
    await wrapper.get("textarea").setValue("Compare usage");
    await wrapper.get("button.el-button--primary").trigger("click");
    await flushPromises();
    const ref = { assignmentId: "a", round: 2, item: "result" };
    expect(writes).toEqual([["generate", "5", { ...ref, ...target, slots: ["usage"], instruction: "Compare usage" }]]);
    expect(wrapper.get("textarea").element.value).toBe("First draft");
    await wrapper.get("textarea").setValue("Edited totals");
    await wrapper.get("button.el-button--primary").trigger("click");
    await flushPromises();
    expect(writes[1]).toEqual(["submit", "7", { ...ref, draftId: "d", content: "Edited totals" }]);
    expect(wrapper.emitted("close")).toEqual([[true]]);
  } finally {
    wrapper.unmount();
  }
});
