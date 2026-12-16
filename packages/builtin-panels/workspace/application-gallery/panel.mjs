import { computed, ref } from "vue";
import {
  appIcon,
  mountPanel,
  usePanelContext,
  usePanelOutput,
  usePanelOutputs,
} from "@ontomato/sdk/panel";

/*
 * Built-in merged application gallery & market panel (rulings 1371 & 1372):
 * - Gallery view renders available applications (`platform:Application`) and enabled agents
 *   (`platform:AgentDefinition`) via `platform:Application.available` unchanged for every reader.
 * - Market management and export/maintenance flows are assembled exclusively from official SDK
 *   components (`InfoBanner`, `ObjectList`, `FileUploadControl`, `ObjectForm`, `OperationButton`,
 *   `SectionGroup`, `PageHeader`). No business data is rendered in panel templates or scripts.
 */

const CATEGORIES = ["all", "business", "agents", "build", "admin"];
const VIEWS = ["gallery", "market", "maintain"];
const APPLICATION_TYPE = "platform:Application";

await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();
    const values = instance.state.values;

    const applicationsRef = ref(null);
    const marketInventoryRef = ref(null);
    const maintainableRef = ref(null);

    // ---- Gallery filters (preserved) ----
    const category = computed(() => {
      const value = values.value.category;
      return typeof value === "string" && CATEGORIES.includes(value) ? value : "all";
    });

    const searchText = computed({
      get: () => (typeof values.value.search === "string" ? values.value.search : ""),
      set: (value) => {
        const next = typeof value === "string" ? value : "";
        instance.state.set("search", next === "" ? null : next);
      },
    });

    const filtered = computed(() => category.value !== "all" || searchText.value.trim() !== "");

    function selectCategory(next) {
      instance.state.set("category", next);
    }

    function clearFilters() {
      instance.state.set("category", "all");
      instance.state.set("search", null);
    }

    // ---- Maintainable applications search ----
    const maintainSearchText = computed({
      get: () => (typeof values.value.maintainSearch === "string" ? values.value.maintainSearch : ""),
      set: (value) => {
        const next = typeof value === "string" ? value : "";
        instance.state.set("maintainSearch", next === "" ? null : next);
      },
    });

    // ---- Permission & readiness outputs from official components ----
    const canMarketReadOutput = usePanelOutput("marketAccess", "canRead");
    const canMarketChangeOutput = usePanelOutput("marketAccess", "canChange");
    const canMarketRead = computed(() => canMarketReadOutput.value === true);
    const canMarketChange = computed(() => canMarketChangeOutput.value === true);
    const canSeeMarket = computed(() => canMarketRead.value || canMarketChange.value);

    const maintainableOutputs = usePanelOutputs("maintainableApps");
    const maintainableStatus = computed(() => maintainableOutputs.value.status ?? "loading");
    const maintainableTotal = computed(() => Number(maintainableOutputs.value.total ?? 0));
    const canSeeMaintain = computed(
      () => maintainableTotal.value > 0 || maintainableStatus.value === "error",
    );

    const stagedReceipts = usePanelOutput("marketPackages", "receipts");
    const hasStagedPackages = computed(() => Array.isArray(stagedReceipts.value) && stagedReceipts.value.length > 0);

    const selectedInstallationLabelOutput = usePanelOutput("marketInventory", "selectedLabel");
    const selectedMaintainableLabelOutput = usePanelOutput("maintainableApps", "selectedLabel");
    const selectedInstallationLabel = computed(() =>
      typeof selectedInstallationLabelOutput.value === "string" ? selectedInstallationLabelOutput.value : "",
    );
    const selectedMaintainableLabel = computed(() =>
      typeof selectedMaintainableLabelOutput.value === "string" ? selectedMaintainableLabelOutput.value : "",
    );

    // ---- Top-level view state ----
    const availableViews = computed(() => {
      const list = ["gallery"];
      if (canSeeMarket.value) list.push("market");
      if (canSeeMaintain.value) list.push("maintain");
      return list;
    });
    const showViewSwitch = computed(() => availableViews.value.length > 1);

    const view = computed(() => {
      const raw = typeof values.value.view === "string" && VIEWS.includes(values.value.view) ? values.value.view : "gallery";
      if (raw === "market" && canMarketReadOutput.value !== null && canMarketChangeOutput.value !== null && !canSeeMarket.value) {
        return "gallery";
      }
      if (raw === "maintain" && maintainableStatus.value === "ready" && maintainableTotal.value === 0) {
        return "gallery";
      }
      return raw;
    });

    // ---- Active market sub-flow (driven purely by state & step outputs) ----
    const marketFlow = ref(null); // null | "install" | "upgrade" | "uninstall"

    const uninstallInstanceId = computed(() =>
      typeof values.value.uninstallInstanceId === "string" && values.value.uninstallInstanceId
        ? values.value.uninstallInstanceId
        : null,
    );
    const exportApp = computed(() => values.value.exportApp ?? null);

    const installFlowHeading = computed(() => {
      if (marketFlow.value !== "upgrade") return t("market.installHeading");
      return selectedInstallationLabel.value
        ? t("market.upgradeHeading", { label: selectedInstallationLabel.value })
        : t("market.upgrade");
    });

    const uninstallFlowHeading = computed(() =>
      selectedInstallationLabel.value
        ? t("market.uninstallHeading", { label: selectedInstallationLabel.value })
        : t("market.uninstall"),
    );

    const exportFlowHeading = computed(() =>
      selectedMaintainableLabel.value
        ? t("export.heading", { label: selectedMaintainableLabel.value })
        : t("market.export"),
    );

    function clearMarketFlow() {
      marketFlow.value = null;
      instance.state.setState({
        selectedInstallation: null,
        upgradeInstanceId: null,
        uninstallInstanceId: null,
      });
    }

    function clearExportFlow() {
      instance.state.setState({
        selectedMaintainable: null,
        exportApp: null,
        exportAppId: null,
      });
    }

    function selectView(next) {
      if (next !== "market") clearMarketFlow();
      if (next !== "maintain") clearExportFlow();
      instance.state.set("view", next);
    }

    function refreshAll() {
      marketInventoryRef.value?.refresh?.();
      applicationsRef.value?.refresh?.();
      maintainableRef.value?.refresh?.();
    }

    function openInstallFlow() {
      clearExportFlow();
      marketFlow.value = "install";
      instance.state.setState({
        view: "market",
        selectedInstallation: null,
        upgradeInstanceId: null,
        uninstallInstanceId: null,
      });
    }

    function openUpgradeFlow(installationRef) {
      if (!installationRef?.primaryKey) return;
      marketFlow.value = "upgrade";
      instance.state.setState({
        view: "market",
        selectedInstallation: installationRef,
        upgradeInstanceId: installationRef.primaryKey,
        uninstallInstanceId: null,
      });
    }

    function openUninstallFlow(installationRef) {
      if (!installationRef?.primaryKey) return;
      marketFlow.value = "uninstall";
      instance.state.setState({
        view: "market",
        selectedInstallation: installationRef,
        upgradeInstanceId: null,
        uninstallInstanceId: installationRef.primaryKey,
      });
    }

    function openExportFlow(appRef) {
      if (!appRef?.primaryKey) return;
      const target = { className: APPLICATION_TYPE, primaryKey: appRef.primaryKey };
      instance.state.setState({
        view: "maintain",
        selectedMaintainable: target,
        exportApp: target,
        exportAppId: appRef.primaryKey,
      });
    }

    function onInventoryRowAction({ id, ref: rowRef }) {
      if (id === "upgrade") openUpgradeFlow(rowRef);
      else if (id === "uninstall") openUninstallFlow(rowRef);
    }

    function onMaintainableRowAction({ id, ref: rowRef }) {
      if (id === "export") openExportFlow(rowRef);
    }

    function onInstallApplied() {
      clearMarketFlow();
      refreshAll();
    }

    function onUninstallDone(outcome) {
      if (outcome?.kind === "success") {
        clearMarketFlow();
        refreshAll();
      }
    }

    function onMarketMutationDone() {
      refreshAll();
    }

    function onExportDownloaded(result) {
      if (result?.kind === "file") {
        // Clear dirty state once the archive download has succeeded so returning to the list does not prompt.
        instance.forms.discard("exportForm");
        clearExportFlow();
      }
    }

    return {
      t,
      appIcon,
      applicationsRef,
      marketInventoryRef,
      maintainableRef,
      categories: CATEGORIES,
      category,
      searchText,
      filtered,
      selectCategory,
      clearFilters,
      maintainSearchText,
      canMarketChange,
      availableViews,
      showViewSwitch,
      view,
      selectView,
      refreshAll,
      marketFlow,
      installFlowHeading,
      uninstallFlowHeading,
      exportFlowHeading,
      hasStagedPackages,
      uninstallInstanceId,
      exportApp,
      openInstallFlow,
      clearMarketFlow,
      clearExportFlow,
      onInventoryRowAction,
      onMaintainableRowAction,
      onInstallApplied,
      onUninstallDone,
      onMarketMutationDone,
      onExportDownloaded,
    };
  },
});
