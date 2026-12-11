import { computed, ref, watch } from "vue";
import { mountPanel, usePanelContext, usePanelOperation, usePanelOutput } from "@ontomato/sdk/panel";

/*
 * Built-in turn evidence panel: full-height frameless 280px list-detail workspace browser with
 * panel-owned Enter-to-select-or-collect search bar (`turns.build` or session ID turn picker),
 * detail-header retention/delete actions, on-demand artifact file inspection, diagnosis entry,
 * and adding the turn's question to a test case set.
 */

const SESSION_ID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

await mountPanel({
  setup() {
    const context = usePanelContext();
    const { instance, notify, t } = context;

    const selected = computed(() => instance.state.values.value.selected ?? null);
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");
    const searchText = computed(() => {
      const value = instance.state.values.value.search;
      return typeof value === "string" ? value : "";
    });
    const activeSessionId = computed(() => {
      const value = instance.state.values.value.sessionId;
      return typeof value === "string" && value.trim().length > 0 ? value.trim() : "";
    });
    const pickedSessionTurn = computed(() => instance.state.values.value.pickedSessionTurn ?? null);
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

    function onSearchInput(value) {
      searchError.value = null;
      const next = typeof value === "string" ? value : (value?.target?.value ?? "");
      const patch = { search: next === "" ? null : next };
      if (activeSessionId.value) {
        patch.sessionId = null;
        patch.pickedSessionTurn = null;
      }
      instance.state.setState(patch);
    }

    function clearSessionTurns() {
      instance.state.setState({ sessionId: null, pickedSessionTurn: null });
    }

    async function selectOrCollectTurn(turnKey) {
      const loaded = Array.isArray(listedTurns.value) ? listedTurns.value : [];
      const loadedMatch = loaded.find((item) => item?.primaryKey === turnKey);
      if (loadedMatch) {
        instance.state.setState({ selected: loadedMatch, search: null, sessionId: null, pickedSessionTurn: null });
        return;
      }
      instance.state.setState({ sessionId: null, pickedSessionTurn: null });
      await buildOp.run({ turnKey });
    }

    async function submitSearch() {
      const trimmed = searchText.value.trim();
      if (!trimmed || buildOp.running.value) return;
      searchError.value = null;
      const loaded = Array.isArray(listedTurns.value) ? listedTurns.value : [];
      const loadedMatch = loaded.find((item) => item?.primaryKey === trimmed);
      if (loadedMatch) {
        instance.state.setState({ selected: loadedMatch, search: null, sessionId: null, pickedSessionTurn: null });
        return;
      }
      if (SESSION_ID_PATTERN.test(trimmed)) {
        instance.state.setState({ sessionId: trimmed, pickedSessionTurn: null });
        return;
      }
      if (activeSessionId.value) {
        instance.state.setState({ sessionId: null, pickedSessionTurn: null });
      }
      await buildOp.run({ turnKey: trimmed });
    }

    watch(pickedSessionTurn, (picked) => {
      const turnKey = picked?.primaryKey;
      if (!turnKey || buildOp.running.value) return;
      void selectOrCollectTurn(turnKey);
    });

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

    return {
      t,
      selectedKey,
      searchText,
      activeSessionId,
      searchError,
      filePath,
      isCollecting,
      hasEvidence,
      showGaps,
      onSearchInput,
      clearSessionTurns,
      submitSearch,
      refresh,
      clearSelection,
      onDeleteDone,
      turnQuestion: usePanelOutput("detailHeader", "question"),
    };
  },
});
