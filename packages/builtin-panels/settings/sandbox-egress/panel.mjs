import { computed, ref, watch } from "vue";
import {
  mountPanel,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelOutput,
} from "@ontomato/sdk/panel";

const POLICY_REF = { className: "platform:SandboxEgressPolicy", primaryKey: "domain" };
const METHODS = ["GET", "HEAD", "OPTIONS", "POST", "PUT", "PATCH", "DELETE", "CONNECT"];

await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();
    const values = instance.state.values;

    if (!values.value.policy) {
      instance.state.set("policy", POLICY_REF);
    }

    const activeTab = computed({
      get: () => (values.value.tab === "records" ? "records" : "policy"),
      set: (next) => {
        instance.state.set("tab", next === "records" ? "records" : "policy");
      },
    });

    const recordsMounted = ref(activeTab.value === "records");
    watch(activeTab, (tab) => {
      if (tab === "records") {
        recordsMounted.value = true;
      }
    });

    const deploymentEnabled = usePanelOutput("policySummary", "enabled");
    const deploymentLocked = usePanelOutput("policySummary", "locked");
    const retentionDays = usePanelOutput("policySummary", "retentionDays");
    const deploymentRuleCount = usePanelOutput("policySummary", "deploymentRuleCount");

    const policyDraft = usePanelFormDraft("policyForm");

    function onPolicySaved() {
      instance.refreshObjects();
    }

    const draftDecision = ref(values.value.decision ?? "");
    const draftSourceKind = ref(values.value.sourceKind ?? "");
    const draftMethod = ref(values.value.method ?? "");
    const draftKeyword = ref(values.value.keyword ?? "");

    watch(
      () => values.value.decision ?? "",
      (next) => { if (draftDecision.value !== next) draftDecision.value = next; },
    );
    watch(
      () => values.value.sourceKind ?? "",
      (next) => { if (draftSourceKind.value !== next) draftSourceKind.value = next; },
    );
    watch(
      () => values.value.method ?? "",
      (next) => { if (draftMethod.value !== next) draftMethod.value = next; },
    );
    watch(
      () => values.value.keyword ?? "",
      (next) => { if (draftKeyword.value !== next) draftKeyword.value = next; },
    );

    function applyFilters() {
      const next = {
        decision: draftDecision.value || null,
        sourceKind: draftSourceKind.value || null,
        method: draftMethod.value || null,
        keyword: draftKeyword.value?.trim() || null,
      };
      const same =
        next.decision === (values.value.decision || null)
        && next.sourceKind === (values.value.sourceKind || null)
        && next.method === (values.value.method || null)
        && next.keyword === (values.value.keyword || null);
      if (same) {
        instance.refreshObjects();
        return;
      }
      instance.state.setState(next);
    }

    function refreshRecords() {
      instance.refreshObjects();
    }

    const hasSelection = computed(() => Boolean(values.value.selectedRecord));
    const { back: closeDetail } = usePanelBack(
      hasSelection,
      () => {
        instance.state.set("selectedRecord", null);
      },
      { forms: [] },
    );
    const detailOpen = computed({
      get: () => hasSelection.value,
      set: (open) => {
        if (!open) void closeDetail();
      },
    });

    function openDetail(rowRef) {
      if (rowRef) {
        instance.state.set("selectedRecord", rowRef);
      }
    }

    return {
      t,
      methods: METHODS,
      activeTab,
      recordsMounted,
      deploymentEnabled,
      deploymentLocked,
      retentionDays,
      deploymentRuleCount,
      policyDraft,
      onPolicySaved,
      draftDecision,
      draftSourceKind,
      draftMethod,
      draftKeyword,
      applyFilters,
      refreshRecords,
      detailOpen,
      openDetail,
    };
  },
});
