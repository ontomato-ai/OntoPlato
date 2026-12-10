import { computed, getCurrentScope, ref, shallowRef, watch } from "vue";
import { mountPanel, usePanelContext, usePanelOperation, usePanelOutput } from "@ontomato/sdk/panel";

const DIAGNOSIS_PATH = "/ops/diagnosis";
const CASE_SETS_PATH = "/ops/cases";

function normalizeDraftFilter(value) {
  return typeof value === "string" && value !== "" && value !== "all" ? value : "";
}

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
