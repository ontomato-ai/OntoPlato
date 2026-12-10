import { computed, getCurrentScope, ref, shallowRef, watch } from "vue";
import { mountPanel, usePanelContext, usePanelOperation, usePanelOutput } from "@ontomato/sdk/panel";

const DIAGNOSIS_PATH = "/ops/diagnosis";
const CASE_SETS_PATH = "/ops/cases";

function normalizeDraftFilter(value) {
  return typeof value === "string" && value !== "" && value !== "all" ? value : "";
}

/*
 * The reader's form for adding a question to a test case set. Choosing the set, checking the input and appending after
 * the set's last case are the case set owner's (`autotestCaseSet.addCase`); the form only collects what the reader typed.
 */
function useAddCase({ instance, t, navigate }, defaultQuestion) {
  const canChange = usePanelOutput("caseSetAccess", "change");
  const canCreate = usePanelOutput("caseSetAccess", "create");
  // The rights are read once the member is held, for as long as this page is.
  const scope = getCurrentScope();
  void instance.memberContext("caseSetAccess").then((member) => scope.run(() => member.data.use("access")));
  const error = ref("");
  const addOp = usePanelOperation("addToCaseSet", "addCase", {
    entry: false,
    onError(reason) {
      error.value = reason.message;
    },
  });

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
    && (mode.value === "new" ? newName.value.trim() !== "" : Boolean(chosen.value)));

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

  async function save() {
    if (!canSave.value) return;
    saving.value = true;
    error.value = "";
    try {
      const receipt = await addOp.run({
        ...(mode.value === "new" ? { newCaseSetName: newName.value.trim() } : { caseSetId: chosen.value.primaryKey }),
        question: question.value,
        judgment: judgment.value,
        expectedAnswer: expectedAnswer.value,
        expectedLogic: expectedLogic.value,
      });
      if (receipt?.decision !== "confirm") return;
      const { response } = receipt;
      if (response.kind !== "dispatched") {
        error.value = response.message;
        return;
      }
      if (response.outcome?.kind !== "success") {
        error.value = response.outcome?.message || t("addCase.failed");
        return;
      }
      saved.value = { id: response.outcome.data.id, name: response.outcome.data.name };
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
    const { instance, notify, t, navigate } = context;
    const state = instance.state.values;

    const selected = computed(() => state.value.selected ?? null);
    const detailVisible = computed(() => Boolean(selected.value));

    // Pending toolbar filter controls stay separate from applied panel state until explicit submission (FB-01).
    const draftSourceType = ref(normalizeDraftFilter(state.value.sourceType));
    const draftRating = ref(normalizeDraftFilter(state.value.rating));
    const draftSearch = ref(typeof state.value.search === "string" ? state.value.search : "");

    watch(
      () => [state.value.sourceType, state.value.rating, state.value.search],
      ([nextSource, nextRating, nextSearch]) => {
        draftSourceType.value = normalizeDraftFilter(nextSource);
        draftRating.value = normalizeDraftFilter(nextRating);
        draftSearch.value = typeof nextSearch === "string" ? nextSearch : "";
      },
    );

    const listStatus = usePanelOutput("list", "status");
    const listLoading = computed(() => listStatus.value === "loading" || listStatus.value === "refreshing");

    function applyFilters() {
      const nextSourceType = draftSourceType.value || "all";
      const nextRating = draftRating.value || "all";
      const nextSearch = draftSearch.value.trim();
      const unchanged =
        (state.value.sourceType ?? "all") === nextSourceType
        && (state.value.rating ?? "all") === nextRating
        && (state.value.search ?? "") === nextSearch;

      if (unchanged) {
        instance.refreshObjects();
        return;
      }
      instance.state.setState({
        sourceType: nextSourceType,
        rating: nextRating,
        search: nextSearch,
      });
    }

    function onRowAction({ id, ref: rowRef }) {
      if (id === "detail" && rowRef) {
        instance.state.set("selected", rowRef);
      }
    }

    // The diagnosis session the owner started opens beside this page, which stays as the reader left it.
    function onListOperationDone(operationName, outcome) {
      if (operationName !== "diagnose" || outcome.kind !== "success") return;
      const page = encodeURIComponent(instance.pageContext.value.url);
      void navigate(`${DIAGNOSIS_PATH}?sessionId=${encodeURIComponent(outcome.data.sessionId)}&page=${page}`);
    }

    function onDetailToggle(open) {
      if (!open && selected.value) {
        instance.state.set("selected", null);
      }
    }

    const exportError = ref("");
    const exportCsv = usePanelOperation("exportCsv", "export", {
      prepareInput(provided) {
        const { search, sourceType, rating } = state.value;
        const input = {
          timeZone: Intl.DateTimeFormat().resolvedOptions().timeZone,
          ...provided,
        };
        if (input.search === undefined && typeof search === "string" && search.trim() !== "") input.search = search;
        if (input.sourceType === undefined && typeof sourceType === "string" && sourceType !== "") input.sourceType = sourceType;
        if (input.rating === undefined && typeof rating === "string" && rating !== "") input.rating = rating;
        return input;
      },
      onSettled(receipt) {
        exportError.value = "";
        if (receipt && receipt.kind === "json") {
          notify({
            kind: "warning",
            text: typeof receipt.message === "string" && receipt.message ? receipt.message : t("panel.exportEmpty"),
          });
          return;
        }
        notify({ kind: "success", text: t("panel.exportDone") });
      },
      onError(error) {
        exportError.value = error instanceof Error && error.message ? error.message : String(error);
      },
    });
    const exporting = exportCsv.running;
    const runExport = async () => {
      exportError.value = "";
      await exportCsv.run({});
    };

    return {
      t,
      selected,
      detailVisible,
      draftSourceType,
      draftRating,
      draftSearch,
      listLoading,
      exporting,
      exportError,
      applyFilters,
      onRowAction,
      onListOperationDone,
      onDetailToggle,
      runExport,
      refresh: () => instance.refreshObjects(),
      ...useAddCase(context, usePanelOutput("detail", "userInput")),
    };
  },
});
