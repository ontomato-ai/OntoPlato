import { afterEach, describe, expect, it, vi } from "vitest";
import { flushPromises, mount } from "@vue/test-utils";
import { createI18n } from "vue-i18n";
import ElementPlus, { ElMessage } from "element-plus";
import type { PersonalBoardSavePanelInput, PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import en from "@ontomato/platform-core/locales/en";
import BoardCandidateDialog from "../BoardCandidateDialog.vue";
import type { BoardEditTarget } from "../../board-edit";

const panel = (title: string) => ({
  content: { html: `<div id="app"><h1>${title}</h1></div>`, module: 'import { mountPanel } from "@ontomato/sdk/panel"; await mountPanel({});' },
  manifest: { state: {}, members: { kpi: { target: { projectionId: "p1" } } } },
});

const api = vi.hoisted(() => ({
  boards: [] as unknown[],
  revision: 3,
  boardsError: null as Error | null,
  sourceError: null as Error | null,
  sourceReads: [] as string[],
}));
vi.mock("../../api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api")>()),
  readPersonalBoards: async () => {
    if (api.boardsError) throw api.boardsError;
    return { boards: api.boards, selectedPanelId: null };
  },
  readPersonalBoardSource: async (panelId: string) => {
    api.sourceReads.push(panelId);
    if (api.sourceError) throw api.sourceError;
    return {
      panelId, name: "Weekly", revision: api.revision, ...panel("Old"),
      projections: [{ id: "p1", revision: 1, definition: { componentId: "@ontomato/sdk:MetricCard", name: "Revenue", config: {} } }],
    };
  },
}));

const board = (extra: Partial<PersonalBoardSummary> = {}): PersonalBoardSummary => ({
  panelId: "board-1", name: "Weekly", description: "", scope: "personal", layoutKind: "custom", revision: 3, editable: true, available: true, ...extra,
});
const bound: BoardEditTarget = { panelId: "board-1", name: "Weekly", expectedRevision: 3 };

const candidate = (expectedRevision = 3, panelId = "board-1") => JSON.stringify({ panelId, expectedRevision, ...panel("New") });

function mountDialog(text: string, options: { target?: BoardEditTarget | null } = {}) {
  const save = vi.fn(async (_input: PersonalBoardSavePanelInput) => ({ panelId: "board-1", revision: 4 }));
  const resolveTarget = vi.fn(async (_candidate: PersonalBoardSavePanelInput) => (options.target === undefined ? bound : options.target));
  const wrapper = mount(BoardCandidateDialog, {
    props: { modelValue: true, readCandidate: async () => text, resolveTarget, save },
    global: {
      plugins: [createI18n({ legacy: false, locale: "en", messages: { en } }), ElementPlus],
      stubs: { ElDialog: { props: ["modelValue"], template: '<div v-if="modelValue"><slot /><slot name="footer" /></div>' } },
    },
  });
  return { wrapper, save, resolveTarget };
}

const saveDisabled = (wrapper: ReturnType<typeof mountDialog>["wrapper"]) =>
  wrapper.get('[data-testid="board-candidate-save"]').attributes("disabled") !== undefined;

afterEach(() => {
  api.boards = [];
  api.revision = 3;
  api.boardsError = null;
  api.sourceError = null;
  api.sourceReads = [];
  vi.restoreAllMocks();
});

describe("BoardCandidateDialog", () => {
  it("previews the candidate and what it changes, then saves the exact checked candidate only on confirmation", async () => {
    api.boards = [board()];
    const success = vi.spyOn(ElMessage, "success");
    const { wrapper, save, resolveTarget } = mountDialog(candidate());
    await flushPromises();

    expect(resolveTarget).toHaveBeenCalledWith(expect.objectContaining({ panelId: "board-1", expectedRevision: 3 }));
    expect(api.sourceReads).toEqual(["board-1"]);
    expect(wrapper.text()).toContain("Weekly");
    const preview = wrapper.get('[data-testid="board-candidate-preview"]');
    expect(preview.text()).toContain(en.personalBoard.edit.preview);
    expect(preview.findAll('[data-testid="board-candidate-preview-card"]').map((card) => card.text())).toEqual([
      expect.stringContaining("Revenue"),
    ]);
    expect(wrapper.get('[data-testid="board-candidate-changes"]').text()).toContain(en.personalBoard.edit.layoutChanged);
    expect(wrapper.text()).toContain(en.personalBoard.edit.draftNote);
    expect(wrapper.find('[data-testid="board-candidate-blocker"]').exists()).toBe(false);
    expect(save).not.toHaveBeenCalled();

    await wrapper.get('[data-testid="board-candidate-save"]').trigger("click");
    await flushPromises();
    expect(save).toHaveBeenCalledTimes(1);
    const saved = save.mock.calls[0]![0] as PersonalBoardSavePanelInput;
    expect(saved).toEqual(JSON.parse(JSON.stringify({ ...JSON.parse(candidate()), projections: [] })));
    // What was reviewed is what is saved: the checked snapshot cannot be changed afterwards.
    expect(Object.isFrozen(saved)).toBe(true);
    expect(Object.isFrozen(saved.content)).toBe(true);
    expect(success).toHaveBeenCalledWith(en.personalBoard.edit.saved.replace("{revision}", "4"));
    expect(wrapper.emitted("saved")).toEqual([["board-1"]]);
  });

  it("refuses a candidate for a board the conversation was not given before reading any board", async () => {
    api.boards = [board(), board({ panelId: "board-2", name: "Other" })];
    const mismatched = mountDialog(candidate(3, "board-2"));
    await flushPromises();
    expect(mismatched.wrapper.get('[data-testid="board-candidate-blocker"]').text()).toBe(en.personalBoard.edit.targetMismatch);
    expect(api.sourceReads).toEqual([]);
    expect(saveDisabled(mismatched.wrapper)).toBe(true);

    const unbound = mountDialog(candidate(), { target: null });
    await flushPromises();
    expect(unbound.wrapper.get('[data-testid="board-candidate-blocker"]').text()).toBe(en.personalBoard.edit.targetMismatch);
    expect(api.sourceReads).toEqual([]);
    expect(saveDisabled(unbound.wrapper)).toBe(true);
  });

  it("keeps the candidate an unsaved draft and disables saving when the stored board cannot be read", async () => {
    api.boards = [board()];
    api.sourceError = new Error("503 Service Unavailable");
    const { wrapper, save } = mountDialog(candidate());
    await flushPromises();
    expect(api.sourceReads).toEqual(["board-1"]);
    expect(wrapper.get('[data-testid="board-candidate-failure"]').text()).toContain("503 Service Unavailable");
    expect(wrapper.get('[data-testid="board-candidate-blocker"]').text()).toBe(en.personalBoard.edit.checkUnavailable);
    expect(wrapper.text()).toContain(en.personalBoard.edit.draftNote);
    expect(wrapper.find('[data-testid="board-candidate-preview"]').exists()).toBe(false);
    expect(saveDisabled(wrapper)).toBe(true);
    await wrapper.get('[data-testid="board-candidate-save"]').trigger("click");
    expect(save).not.toHaveBeenCalled();
  });

  it("disables saving when the reader's boards cannot be read, without reading the board", async () => {
    api.boardsError = new Error("502 Bad Gateway");
    const { wrapper } = mountDialog(candidate());
    await flushPromises();
    expect(api.sourceReads).toEqual([]);
    expect(wrapper.get('[data-testid="board-candidate-failure"]').text()).toContain("502 Bad Gateway");
    expect(wrapper.get('[data-testid="board-candidate-blocker"]').text()).toBe(en.personalBoard.edit.checkUnavailable);
    expect(saveDisabled(wrapper)).toBe(true);
  });

  it("refuses a candidate whose expectedRevision disagrees with the turn's bound revision before reading any board", async () => {
    api.boards = [board({ revision: 3 })];
    const mismatchedRev = mountDialog(candidate(2, "board-1"), { target: { panelId: "board-1", name: "Weekly", expectedRevision: 3 } });
    await flushPromises();
    expect(mismatchedRev.wrapper.get('[data-testid="board-candidate-blocker"]').text()).toBe(
      en.personalBoard.edit.revisionMismatch.replace("{base}", "2").replace("{expected}", "3"),
    );
    expect(api.sourceReads).toEqual([]);
    expect(saveDisabled(mismatchedRev.wrapper)).toBe(true);
    await mismatchedRev.wrapper.get('[data-testid="board-candidate-save"]').trigger("click");
    expect(mismatchedRev.save).not.toHaveBeenCalled();
  });

  it("refuses to save a candidate made from an older revision and says to redo it", async () => {
    api.boards = [board({ revision: 5 })];
    api.revision = 5;
    const { wrapper, save } = mountDialog(candidate(3));
    await flushPromises();
    expect(wrapper.get('[data-testid="board-candidate-blocker"]').text()).toContain("based on version 3, now 5");
    expect(saveDisabled(wrapper)).toBe(true);
    expect(save).not.toHaveBeenCalled();
  });

  it("refuses a domain board and an invalid file", async () => {
    api.boards = [board({ scope: "domain", editable: false })];
    const domain = mountDialog(candidate());
    await flushPromises();
    expect(domain.wrapper.get('[data-testid="board-candidate-blocker"]').text()).toBe(en.personalBoard.edit.notEditable);
    expect(api.sourceReads).toEqual([]);

    const invalid = mountDialog('{"panelId":"board-1"}');
    await flushPromises();
    expect(invalid.wrapper.text()).toContain(en.personalBoard.edit.invalidCandidate);
    expect(invalid.wrapper.find('[data-testid="board-candidate-issues"]').exists()).toBe(true);
    expect(saveDisabled(invalid.wrapper)).toBe(true);
  });
});
