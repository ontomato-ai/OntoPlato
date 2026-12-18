import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus, { ElMessage } from "element-plus";
import type { PersonalBoardPinInput, PersonalBoardPinResult, PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import en from "@ontomato/platform-core/locales/en";
import zhCN from "@ontomato/platform-core/locales/zh-CN";
import { ApiRequestError } from "@ontomato/platform-core/utils/api";
import PinToBoardDialog from "../PinToBoardDialog.vue";

const board = (panelId: string, name: string, extra: Partial<PersonalBoardSummary> = {}): PersonalBoardSummary => ({
  panelId, name, description: "", scope: "personal", layoutKind: "standard", revision: 3, editable: true, available: true,
  groups: [{ id: `${panelId}-g1`, title: "Sales" }, { id: `${panelId}-g2`, title: "Costs" }], ...extra,
});

const api = vi.hoisted(() => ({ boards: [] as unknown[], selectedPanelId: null as string | null, fail: false }));
vi.mock("../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api")>()),
  readPersonalBoards: async () => {
    if (api.fail) throw new Error("offline");
    return { boards: api.boards, selectedPanelId: api.selectedPanelId };
  },
}));

const stubs = {
  ElDialog: { props: ["modelValue"], template: '<div v-if="modelValue"><slot /><slot name="footer" /></div>' },
  ElSelect: {
    props: ["modelValue"],
    emits: ["update:modelValue"],
    template: '<select :value="modelValue" @change="$emit(\'update:modelValue\', $event.target.value)"><slot /></select>',
  },
  ElOption: { props: ["value", "label", "disabled"], template: '<option :value="value" :disabled="disabled">{{ label }}</option>' },
  ElInput: {
    props: ["modelValue"],
    emits: ["update:modelValue"],
    template: '<input :value="modelValue" @input="$emit(\'update:modelValue\', $event.target.value)" />',
  },
};

type Pin = (input: PersonalBoardPinInput) => Promise<PersonalBoardPinResult | null>;

function mountDialog(pin: Pin = vi.fn(async () => ({ panelId: "b1", groupId: "b1-g1", projectionIds: ["p1"], createdBoard: false })), locale: "en" | "zh-CN" = "en") {
  const i18n = createI18n({ legacy: false, locale, messages: { en, "zh-CN": zhCN } });
  const wrapper = mount(PinToBoardDialog, {
    props: { modelValue: true, kind: "chart", sessionId: "s1", runId: "r1", artifactId: "a1", title: "sales.chart.json", caption: "Revenue by month", pin },
    global: { plugins: [i18n, ElementPlus], stubs },
  });
  return { wrapper, pin };
}

const confirm = (wrapper: ReturnType<typeof mountDialog>["wrapper"]) => wrapper.get('[data-testid="pin-confirm"]').trigger("click");

afterEach(() => {
  api.boards = [];
  api.selectedPanelId = null;
  api.fail = false;
  vi.restoreAllMocks();
  document.body.innerHTML = "";
});

describe("PinToBoardDialog", () => {
  it("offers standard boards as targets, marks custom layouts as not appendable, and pins into the chosen group", async () => {
    api.boards = [
      board("b1", "Weekly"),
      board("b2", "Free canvas", { layoutKind: "custom", groups: undefined }),
      board("b3", "Team board", { scope: "domain", editable: false }),
    ];
    api.selectedPanelId = "b1";
    const success = vi.spyOn(ElMessage, "success");
    const { wrapper, pin } = mountDialog();
    await flushPromises();

    const options = wrapper.get('[data-testid="pin-board-select"]').findAll("option");
    expect(options.map((option) => [option.text(), option.attributes("disabled") !== undefined])).toEqual([
      [en.personalBoard.pin.newBoard, false],
      ["Weekly", false],
      [en.personalBoard.pin.customBoard.replace("{name}", "Free canvas"), true],
      [en.personalBoard.pin.readOnlyBoard.replace("{name}", "Team board"), true],
    ]);
    expect(wrapper.get('[data-testid="pin-custom-hint"]').text()).toBe(en.personalBoard.pin.customHint);

    await wrapper.get('[data-testid="pin-group-select"]').setValue("b1-g2");
    await confirm(wrapper);
    await flushPromises();

    // Only the artifact reference and the chosen target travel: no chart code, query or data.
    expect(pin).toHaveBeenCalledWith({
      sessionId: "s1", runId: "r1", artifactId: "a1", kind: "chart", boardPanelId: "b1", groupId: "b1-g2", title: "Revenue by month",
    });
    expect(success).toHaveBeenCalledWith(en.conversationResults.pinnedToBoard);
    expect(wrapper.emitted("pinned")?.[0]?.[0]).toMatchObject({ panelId: "b1" });
  });

  it("creates a new named board tab when no standard board can take the pin and says a board was created", async () => {
    api.boards = [board("b2", "Free canvas", { layoutKind: "custom", groups: undefined })];
    api.selectedPanelId = "b2";
    const success = vi.spyOn(ElMessage, "success");
    const pin = vi.fn(async () => ({ panelId: "b9", groupId: "g", projectionIds: ["p"], createdBoard: true }));
    const { wrapper } = mountDialog(pin);
    await flushPromises();

    expect((wrapper.get('[data-testid="pin-board-select"]').element as HTMLSelectElement).value).toBe("__new__");
    await wrapper.get('[data-testid="pin-board-name"]').setValue("  Revenue  ");
    await confirm(wrapper);
    await flushPromises();

    expect(pin).toHaveBeenCalledWith({
      sessionId: "s1", runId: "r1", artifactId: "a1", kind: "chart", boardName: "Revenue", title: "Revenue by month",
    });
    expect(success).toHaveBeenCalledWith(en.personalBoard.pin.createdNamedBoard.replace("{name}", "Revenue"));
  });

  it("tells the reader when the server opened a new tab instead of the board they chose", async () => {
    api.boards = [board("b1", "Weekly")];
    const success = vi.spyOn(ElMessage, "success");
    const pin = vi.fn(async () => ({ panelId: "b7", groupId: "g", projectionIds: ["p"], createdBoard: true }));
    const { wrapper } = mountDialog(pin);
    await flushPromises();
    await confirm(wrapper);
    await flushPromises();
    expect(success).toHaveBeenCalledWith(en.personalBoard.pin.createdBoard);
  });

  it("still lets the reader pin into a new board when the board list cannot be read", async () => {
    api.fail = true;
    const { wrapper } = mountDialog();
    await flushPromises();
    expect(wrapper.text()).toContain(en.personalBoard.pin.loadFailed);
    expect(wrapper.get('[data-testid="pin-confirm"]').attributes("disabled")).toBeUndefined();
  });

  it("never shows raw English owner errors in a Chinese interface", async () => {
    api.boards = [board("b1", "Weekly")];
    const pin = vi.fn(async (): Promise<PersonalBoardPinResult | null> => {
      throw new ApiRequestError("filePaths must list files under outputs/", 422, { code: "INVALID_RESULT_PATH", error: "filePaths must list files under outputs/" });
    });
    const { wrapper } = mountDialog(pin, "zh-CN");
    await flushPromises();
    await confirm(wrapper);
    await flushPromises();
    const alert = wrapper.get('[role="alert"]').text();
    expect(alert).toContain(zhCN.dashboard.cardErrors.METRIC_SETTLEMENT_FAILED);
    expect(alert).not.toContain("filePaths");
  });
});
