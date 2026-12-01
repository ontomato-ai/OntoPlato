import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
} from "@ontomato/sdk/panel";

function unwrapSummary(raw) {
  if (!raw || typeof raw !== "object") return null;
  const candidate = raw.kind === "json" && raw.value && typeof raw.value === "object" ? raw.value : raw;
  return typeof candidate === "object" && !Array.isArray(candidate) ? candidate : null;
}

function positiveCount(value) {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? value : 0;
}

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance, navigate, notify } = ctx;
    const { state } = instance;
    const t = ctx.t ?? ((key) => key);

    const draftSearch = ref(typeof state.values.value.search === "string" ? state.values.value.search : "");
    watch(
      () => (typeof state.values.value.search === "string" ? state.values.value.search : ""),
      (next) => {
        if (draftSearch.value !== next) draftSearch.value = next;
      },
    );

    function applySearch() {
      const next = typeof draftSearch.value === "string" ? draftSearch.value.trim() : "";
      const current = typeof state.values.value.search === "string" ? state.values.value.search : "";
      if (next === current) {
        instance.refreshObjects();
        return;
      }
      state.set("search", next);
    }

    // The header entry: pending grants across the domain, grouped by the policy that carries them.
    const listPendingSummary = usePanelOperation("policyPending", "listPendingSummary", { entry: false });
    const pendingOpen = ref(false);
    const pendingReady = computed(() => listPendingSummary.state.value.status === "ready");
    const pendingLoading = ref(false);
    const pendingError = ref("");
    const pendingData = ref(null);
    const pendingTotal = computed(() => {
      const total = pendingData.value?.total;
      return typeof total === "number" && Number.isFinite(total) && total > 0 ? total : 0;
    });
    const pendingPolicies = computed(() =>
      Array.isArray(pendingData.value?.policies) ? pendingData.value.policies : [],
    );

    async function loadPendingSummary() {
      pendingLoading.value = true;
      pendingError.value = "";
      try {
        const raw = await listPendingSummary.run({});
        pendingData.value = unwrapSummary(raw);
      } catch (error) {
        pendingError.value = error instanceof Error ? error.message : String(error);
      } finally {
        pendingLoading.value = false;
      }
    }

    function openPendingDialog() {
      if (!pendingReady.value) return;
      pendingOpen.value = true;
      void loadPendingSummary();
    }

    function closePendingDialog(done) {
      pendingOpen.value = false;
      if (typeof done === "function") done();
    }

    function openPendingPolicy(group) {
      if (!group?.policyId) return;
      pendingOpen.value = false;
      void navigate(detailAddress(group.policyId)).catch(() => undefined);
    }

    watch(pendingError, (message) => {
      if (message) notify({ kind: "error", text: message });
    });

    // 先等面板操作读到，再读汇总：描述符还没到就调用会抛「no operation」并弹红 toast。
    watch(pendingReady, (ready) => {
      if (ready) void loadPendingSummary();
    }, { immediate: true });

    const creating = computed(() => state.values.value.creating === true);
    const createDraft = usePanelFormDraft("createPolicyForm", { when: creating });

    function closeDialogImmediate() {
      state.set("creating", false);
    }

    const dialogBack = usePanelBack(
      () => creating.value,
      closeDialogImmediate,
      { pushHistory: false, forms: ["createPolicyForm"] },
    );

    async function handleDialogClose(done) {
      if (createDraft.value?.saving) return;
      if (await dialogBack.back()) done();
    }

    function requestCloseDialog() {
      if (createDraft.value?.saving) return;
      void dialogBack.back();
    }

    function openCreateDialog() {
      state.set("creating", true);
    }

    function detailAddress(primaryKey) {
      return panelAddress(state.values.value.detailPath, { selected: primaryKey });
    }

    function openDetail(item) {
      if (!item?.primaryKey) return;
      if (creating.value) closeDialogImmediate();
      void navigate(detailAddress(item.primaryKey)).catch(() => undefined);
    }

    function submitCreateForm() {
      createDraft.value?.save();
    }

    function onPolicyCreated(saved) {
      closeDialogImmediate();
      notify({ kind: "success", text: t("policies.created") });
      if (saved?.primaryKey) {
        void navigate(detailAddress(saved.primaryKey)).catch(() => undefined);
      } else {
        instance.refreshObjects();
      }
    }

    function summaryItems(raw) {
      const summary = unwrapSummary(raw);
      if (!summary) return [];
      const items = [];
      const managementOpCount = positiveCount(summary.managementOpCount);
      const objectGrantCount = positiveCount(summary.objectGrantCount);
      const dataRuleCount = positiveCount(summary.dataRuleCount);
      const pendingGrantCount = positiveCount(summary.pendingGrantCount);
      if (managementOpCount > 0) {
        items.push({ key: "management", type: "info", text: t("policies.summaryManagement", { count: managementOpCount }) });
      }
      if (objectGrantCount > 0) {
        items.push({ key: "objects", type: "primary", text: t("policies.summaryObjects", { count: objectGrantCount }) });
      }
      if (dataRuleCount > 0) {
        items.push({ key: "data", type: "success", text: t("policies.summaryData", { count: dataRuleCount }) });
      }
      if (pendingGrantCount > 0) {
        items.push({ key: "pending", type: "warning", text: t("policies.summaryPending", { count: pendingGrantCount }) });
      }
      return items;
    }

    return {
      t,
      draftSearch,
      pendingOpen,
      pendingReady,
      pendingLoading,
      pendingError,
      pendingTotal,
      pendingPolicies,
      openPendingDialog,
      closePendingDialog,
      openPendingPolicy,
      applySearch,
      creating,
      createDraft,
      openCreateDialog,
      openDetail,
      handleDialogClose,
      requestCloseDialog,
      closeDialogImmediate,
      submitCreateForm,
      onPolicyCreated,
      summaryItems,
    };
  },
});
