import { computed, getCurrentScope, ref, shallowRef, watch } from "vue";
import { mountPanel, usePanelContext, usePanelOperation, usePanelOutput } from "@ontomato/sdk/panel";

/*
 * Built-in turn evidence panel: full-height frameless 280px list-detail workspace browser with
 * panel-owned Enter-to-select-or-collect search bar (`turns.build`), inline retention/delete row
 * actions, on-demand artifact file inspection, diagnosis entry, and adding the turn's question to a test case set.
 */

const CASE_SETS_PATH = "/ops/cases";

/*
 * Adds a question to a test case set through the case set owner's own writes: a set chosen from the existing ones, or
 * a new one created first. The judgment is required here and never filled with the default. The save submits only
 * `/cases/<n>`, the slot after the set's last case, so the owner keeps every case already in the set.
 */
function useAddCase({ instance, t, navigate }, defaultQuestion) {
  const canChange = usePanelOutput("caseSetAccess", "change");
  const canCreate = usePanelOutput("caseSetAccess", "create");
  // The rights are read once the member is held, for as long as this page is.
  const scope = getCurrentScope();
  void instance.memberContext("caseSetAccess").then((member) => scope.run(() => member.data.use("access")));
  const caseCount = usePanelOutput("caseSetSize", "caseCount");
  const error = ref("");
  const showError = (reason) => {
    error.value = reason.message;
  };
  const createOp = usePanelOperation("createCaseSet", "create", { entry: false, onError: showError });
  const appendOp = usePanelOperation("appendCase", "save", { entry: false, onError: showError });

  const open = ref(false);
  const mode = ref("existing");
  const newName = ref("");
  const question = ref("");
  const judgment = ref("");
  const expectedAnswer = ref("");
  const expectedLogic = ref("");
  const saving = ref(false);
  const saved = shallowRef(null);
  const chosen = computed(() => instance.state.values.value.addCaseSet ?? null);
  const modeOptions = computed(() => [
    { label: t("addCase.existing"), value: "existing" },
    { label: t("addCase.new"), value: "new" },
  ]);
  const canSave = computed(() => !saving.value
    && question.value.trim() !== ""
    && judgment.value.trim() !== ""
    && (mode.value === "new"
      ? newName.value.trim() !== ""
      : Boolean(chosen.value) && typeof caseCount.value === "number"));

  // A new set is created on save; until then no existing set stays chosen behind it.
  watch(mode, (next) => {
    if (next === "new") instance.state.set("addCaseSet", null);
  });

  function openDialog() {
    mode.value = "existing";
    newName.value = "";
    question.value = defaultQuestion.value ?? "";
    judgment.value = "";
    expectedAnswer.value = "";
    expectedLogic.value = "";
    error.value = "";
    saved.value = null;
    instance.state.set("addCaseSet", null);
    open.value = true;
  }

  function succeeded(receipt) {
    if (receipt?.decision !== "confirm") return null;
    const { response } = receipt;
    if (response.kind !== "dispatched") {
      error.value = response.message;
      return null;
    }
    if (response.outcome?.kind === "success") return response.outcome;
    error.value = response.outcome?.message || t("addCase.failed");
    return null;
  }

  // The set created here is chosen next; its save is admitted once the owner has described it for that set.
  function appendAdmitted() {
    return new Promise((resolve) => {
      const stop = watch(appendOp.state, (state) => {
        if (state.status !== "ready" || !state.value.save) return;
        stop();
        resolve();
      });
    });
  }

  async function save() {
    if (!canSave.value) return;
    saving.value = true;
    error.value = "";
    try {
      let slot = caseCount.value;
      if (mode.value === "new") {
        const created = succeeded(await createOp.run({ name: newName.value.trim() }));
        if (!created) return;
        const admitted = appendAdmitted();
        instance.state.set("addCaseSet", { className: created.created.objectType, primaryKey: created.created.primaryKey });
        await admitted;
        slot = 0;
      }
      const testCase = {
        caseId: `case-${crypto.randomUUID().slice(0, 8)}`,
        question: question.value.trim(),
        judgment: judgment.value.trim(),
        expectedAnswer: expectedAnswer.value,
        expectedLogic: expectedLogic.value,
      };
      // Only the submitted slot is written; the earlier slots are placeholders the owner never reads.
      const appended = succeeded(await appendOp.run({
        values: { cases: [...Array(slot).fill(null), testCase] },
        submittedFields: [`/cases/${slot}`],
      }));
      if (appended) saved.value = { id: appended.data.id, name: appended.data.name };
    } finally {
      saving.value = false;
    }
  }

  function openCaseSet() {
    open.value = false;
    void navigate(`${CASE_SETS_PATH}?selected=${encodeURIComponent(saved.value.id)}`);
  }

  return {
    addCaseAvailable: computed(() => canChange.value === true),
    addCaseCanCreate: computed(() => canCreate.value === true),
    addCaseOpen: open,
    addCaseMode: mode,
    addCaseModeOptions: modeOptions,
    addCaseChosen: chosen,
    addCaseNewName: newName,
    addCaseQuestion: question,
    addCaseJudgment: judgment,
    addCaseExpectedAnswer: expectedAnswer,
    addCaseExpectedLogic: expectedLogic,
    addCaseError: error,
    addCaseSaving: saving,
    addCaseSaved: saved,
    addCaseCanSave: canSave,
    openAddCase: openDialog,
    saveAddedCase: save,
    openAddedCaseSet: openCaseSet,
  };
}


await mountPanel({
  setup() {
    const context = usePanelContext();
    const { instance, notify, t } = context;
    const addCase = useAddCase(context, usePanelOutput("detailHeader", "question"));

    const selected = computed(() => instance.state.values.value.selected ?? null);
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");
    const searchText = computed(() => {
      const value = instance.state.values.value.search;
      return typeof value === "string" ? value : "";
    });
    const searchError = ref(null);
    const filePath = computed(() => {
      const value = instance.state.values.value.filePath;
      return typeof value === "string" && value.length > 0 ? value : null;
    });
    const fileSearch = computed(() => {
      const value = instance.state.values.value.fileSearch;
      return typeof value === "string" && value.length > 0 ? value : null;
    });

    const listedTurns = usePanelOutput("turns", "listed");
    const turnStatus = usePanelOutput("detailHeader", "status");
    const isCollecting = computed(() => turnStatus.value === "collecting");
    const hasEvidence = usePanelOutput("detailHeader", "hasEvidence");
    const gapsCount = usePanelOutput("evidenceGaps", "loadedCount");
    const gapsStatus = usePanelOutput("evidenceGaps", "status");
    const showGaps = computed(
      () => !isCollecting.value && ((typeof gapsCount.value === "number" && gapsCount.value > 0) || gapsStatus.value === "error"),
    );

    const buildOp = usePanelOperation("turns", "build", {
      onSettled(receipt, ctx) {
        if (!receipt || receipt.decision !== "confirm" || !receipt.response) return;
        if (receipt.response.kind !== "dispatched") {
          searchError.value = receipt.response.message;
          return;
        }
        const outcome = receipt.response.outcome;
        if (outcome?.kind === "success") {
          if (outcome.message) notify({ kind: "success", text: outcome.message });
          const createdRef = outcome.created
            ? { className: outcome.created.objectType, primaryKey: outcome.created.primaryKey }
            : typeof ctx.input?.turnKey === "string" && ctx.input.turnKey
              ? { className: "platform:TurnEvidence", primaryKey: ctx.input.turnKey }
              : null;
          instance.state.setState(createdRef ? { selected: createdRef, search: null } : { search: null });
          return;
        }
        if (outcome && outcome.kind !== "batch" && outcome.message) {
          searchError.value = outcome.message;
        }
      },
      onError(error) {
        searchError.value = error.message;
      },
    });

    function onSearchInput(event) {
      searchError.value = null;
      const next = event?.target?.value ?? "";
      instance.state.set("search", next === "" ? null : next);
    }

    async function submitSearch() {
      const trimmed = searchText.value.trim();
      if (!trimmed || buildOp.running.value) return;
      searchError.value = null;
      const loaded = Array.isArray(listedTurns.value) ? listedTurns.value : [];
      const loadedMatch = loaded.find((item) => item?.primaryKey === trimmed);
      if (loadedMatch) {
        instance.state.setState({ selected: loadedMatch, search: null });
        return;
      }
      await buildOp.run({ turnKey: trimmed });
    }

    // Clear file selection when selection clears or switches to another turn unless patched together;
    // files load on demand when the user clicks a file node in the artifact tree.
    watch(
      selectedKey,
      (turnKey, previousTurnKey) => {
        if (!turnKey) {
          if (filePath.value !== null || fileSearch.value !== null) {
            instance.state.setState({ filePath: null, fileSearch: null });
          }
          return;
        }
        if (previousTurnKey && previousTurnKey !== turnKey) {
          const patch = {};
          if (!instance.state.lastPatchedKeys.has("filePath") && filePath.value !== null) {
            patch.filePath = null;
          }
          if (!instance.state.lastPatchedKeys.has("fileSearch") && fileSearch.value !== null) {
            patch.fileSearch = null;
          }
          if (Object.keys(patch).length > 0) {
            instance.state.setState(patch);
          }
        }
      },
      { immediate: true, flush: "sync" },
    );

    function refresh() {
      instance.refreshObjects();
    }

    function clearSelection() {
      instance.state.setState({ selected: null, filePath: null, fileSearch: null });
    }

    function onDeleteDone(outcome) {
      if (outcome?.kind !== "success") return;
      instance.state.setState({ selected: null, filePath: null, fileSearch: null });
    }

    function onTurnRowOperationDone(operationName, outcome, rowRef) {
      if (outcome?.kind !== "success") return;
      if (operationName === "delete" && rowRef?.primaryKey && rowRef.primaryKey === selectedKey.value) {
        instance.state.setState({ selected: null, filePath: null, fileSearch: null });
      }
    }

    return {
      t,
      selectedKey,
      searchText,
      searchError,
      filePath,
      isCollecting,
      hasEvidence,
      showGaps,
      onSearchInput,
      submitSearch,
      refresh,
      clearSelection,
      onDeleteDone,
      onTurnRowOperationDone,
      ...addCase,
    };
  },
});
