import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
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
    const { instance, navigate } = ctx;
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
      if (saved?.primaryKey) {
        void navigate(detailAddress(saved.primaryKey)).catch(() => undefined);
      }
    }

    function summaryItems(raw) {
      const summary = unwrapSummary(raw);
      if (!summary) return [];
      const items = [];
      const managementOperationCount = positiveCount(summary.managementOperationCount);
      const objectGrantCount = positiveCount(summary.objectGrantCount);
      const dataRuleCount = positiveCount(summary.dataRuleCount);
      const wildcardObjectGrants = Array.isArray(summary.wildcardObjectGrants) ? summary.wildcardObjectGrants : [];
      if (summary.allManagementOperations === true) {
        items.push({
          key: "all-management",
          kind: "all-management",
          type: "warning",
          text: t("policies.summaryAllManagement"),
        });
      } else if (managementOperationCount > 0) {
        items.push({
          key: "management",
          kind: "management",
          type: "info",
          text: t("policies.summaryManagement", { count: managementOperationCount }),
        });
      }
      if (wildcardObjectGrants.length > 0) {
        items.push({
          key: "wildcard-objects",
          kind: "wildcard-objects",
          type: "warning",
          text: t("policies.summaryWildcardObjects", { count: wildcardObjectGrants.length }),
          title: wildcardObjectGrants
            .map((grant) => `${grant.kind}:${grant.targetKey}:${grant.verb}`)
            .join(", "),
        });
      }
      if (objectGrantCount > 0) {
        items.push({
          key: "objects",
          kind: "objects",
          type: "primary",
          text: t("policies.summaryObjects", { count: objectGrantCount }),
        });
      }
      if (summary.fullData === true) {
        items.push({
          key: "full-data",
          kind: "full-data",
          type: "warning",
          text: t("policies.summaryFullData"),
        });
      } else if (dataRuleCount > 0) {
        items.push({
          key: "data",
          kind: "data",
          type: "success",
          text: t("policies.summaryData", { count: dataRuleCount }),
        });
      }
      const entryGaps = Array.isArray(summary.entryGaps) ? summary.entryGaps : [];
      const visibleGaps = entryGaps.slice(0, 2);
      for (const gap of visibleGaps) {
        const missingCount = positiveCount(gap?.missingCount);
        if (missingCount <= 0) continue;
        const missingLabels = Array.isArray(gap.missingLabels) ? gap.missingLabels : [];
        items.push({
          key: `entry-gap-${gap.entryId}`,
          kind: "entry-gap",
          type: "warning",
          text: t("policies.summaryEntryGap", { entry: gap.entryLabel || gap.entryId, count: missingCount }),
          title: missingLabels.join(", "),
        });
      }
      const remainingGaps = entryGaps.length - visibleGaps.length;
      if (remainingGaps > 0) {
        const restTitle = entryGaps
          .slice(2)
          .map((gap) => `${gap.entryLabel || gap.entryId}: ${(gap.missingLabels ?? []).join(", ")}`)
          .join("\n");
        items.push({
          key: "entry-gap-more",
          kind: "entry-gap",
          type: "warning",
          text: t("policies.summaryEntryGapMore", { count: remainingGaps }),
          title: restTitle,
        });
      }
      return items;
    }

    return {
      t,
      draftSearch,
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
