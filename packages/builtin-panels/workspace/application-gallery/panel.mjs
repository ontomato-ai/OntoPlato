import { computed, ref, watch } from "vue";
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
 * - Market management, catalog browsing and export/maintenance flows are assembled exclusively from official SDK
 *   components (`InfoBanner`, `ObjectList`, `FileUploadControl`, `ObjectForm`, `OperationButton`,
 *   `SectionGroup`, `PageHeader`). No business data is rendered in panel templates or scripts.
 * - Catalog state (search, kind filter, archived toggles, selected entry and version) is public panel state;
 *   the versions list is a control whose selection the script mirrors into the scalar `selectedCatalogVersion`
 *   state, because the owner reads take the version as a scalar parameter.
 */

const CATEGORIES = ["all", "business", "agents", "build", "admin"];
const VIEWS = ["gallery", "catalog", "market", "maintain"];
const CATALOG_KINDS = ["all", "application", "component-package", "skill", "identity-plugin", "data-adapter", "execution-engine-adapter"];
const APPLICATION_TYPE = "platform:Application";
const DEFAULT_PLATFORM_UPGRADE_TARGET_BUILTINS = "{\"builtins\":[]}";

await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();
    const values = instance.state.values;

    const applicationsRef = ref(null);
    const marketInventoryRef = ref(null);
    const maintainableRef = ref(null);
    const platformUpgradePreflightRef = ref(null);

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
    const publicConfiguredOutput = usePanelOutput("marketAccess", "publicConfigured");
    const privateConfiguredOutput = usePanelOutput("marketAccess", "privateConfigured");
    const canMarketRead = computed(() => canMarketReadOutput.value === true);
    const canMarketChange = computed(() => canMarketChangeOutput.value === true);
    const canSeeMarket = computed(() => canMarketRead.value || canMarketChange.value);
    const publicSourceConfigured = computed(() => publicConfiguredOutput.value === true);
    const privateSourceConfigured = computed(() => privateConfiguredOutput.value === true);
    const canSeeCatalog = computed(
      () => canSeeMarket.value && (publicSourceConfigured.value || privateSourceConfigured.value),
    );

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
      if (canSeeCatalog.value) list.push("catalog");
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
      if (
        raw === "catalog"
        && canMarketReadOutput.value !== null
        && canMarketChangeOutput.value !== null
        && (publicConfiguredOutput.value !== null || privateConfiguredOutput.value !== null)
        && !canSeeCatalog.value
      ) {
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
      platformUpgradePreflightRef.value?.refresh?.();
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

    const platformUpgradeTargetReleaseDraft = ref(
      typeof values.value.platformUpgradeTargetRelease === "string" ? values.value.platformUpgradeTargetRelease : "",
    );
    const platformUpgradeTargetVersionDraft = ref(
      typeof values.value.platformUpgradeTargetVersion === "string" ? values.value.platformUpgradeTargetVersion : "",
    );
    const platformUpgradeTargetBuiltinsDraft = ref(
      typeof values.value.platformUpgradeTargetBuiltins === "string"
        ? values.value.platformUpgradeTargetBuiltins
        : DEFAULT_PLATFORM_UPGRADE_TARGET_BUILTINS,
    );
    const platformUpgradePreflightConfirmed = computed(() =>
      typeof values.value.platformUpgradeTargetRelease === "string"
      && typeof values.value.platformUpgradeTargetVersion === "string"
      && typeof values.value.platformUpgradeTargetBuiltins === "string",
    );

    function runPlatformUpgradePreflight() {
      const next = {
        platformUpgradeTargetRelease: platformUpgradeTargetReleaseDraft.value,
        platformUpgradeTargetVersion: platformUpgradeTargetVersionDraft.value,
        platformUpgradeTargetBuiltins: platformUpgradeTargetBuiltinsDraft.value,
      };
      const unchanged = values.value.platformUpgradeTargetRelease === next.platformUpgradeTargetRelease
        && values.value.platformUpgradeTargetVersion === next.platformUpgradeTargetVersion
        && values.value.platformUpgradeTargetBuiltins === next.platformUpgradeTargetBuiltins;
      instance.state.setState(next);
      if (unchanged) platformUpgradePreflightRef.value?.refresh?.();
    }

    // ---- Catalog browsing state (public panel state, mirrored by toolbar controls) ----
    const catalogSearchText = computed({
      get: () => (typeof values.value.catalogSearch === "string" ? values.value.catalogSearch : ""),
      set: (value) => {
        const next = typeof value === "string" ? value : "";
        instance.state.set("catalogSearch", next === "" ? null : next);
      },
    });

    const catalogKindValue = computed({
      get: () => {
        const raw = values.value.catalogKind;
        return typeof raw === "string" && CATALOG_KINDS.includes(raw) ? raw : "all";
      },
      set: (value) => {
        instance.state.set("catalogKind", CATALOG_KINDS.includes(value) ? value : "all");
      },
    });

    const showArchivedCatalogValue = computed({
      get: () => values.value.showArchivedCatalog === true,
      set: (value) => {
        instance.state.set("showArchivedCatalog", value === true ? true : null);
      },
    });

    const showArchivedVersionsValue = computed({
      get: () => values.value.showArchivedVersions === true,
      set: (value) => {
        instance.state.set("showArchivedVersions", value === true ? true : null);
      },
    });

    // ---- Catalog entry detail & install/upgrade flow ----
    const selectedCatalogEntryKey = computed(() => {
      const entry = values.value.selectedCatalogEntry;
      return entry && typeof entry === "object" && typeof entry.primaryKey === "string" ? entry.primaryKey : null;
    });
    const catalogEntrySelected = computed(() => selectedCatalogEntryKey.value !== null);
    const upgradeInstanceIdValue = computed(() =>
      typeof values.value.upgradeInstanceId === "string" && values.value.upgradeInstanceId
        ? values.value.upgradeInstanceId
        : null,
    );
    const catalogUpgradeActive = computed(() => upgradeInstanceIdValue.value !== null);

    // A different entry makes a previously picked version meaningless and the entry-specific form drafts stale.
    watch(selectedCatalogEntryKey, (next, previous) => {
      if (next === previous) return;
      if (values.value.selectedCatalogVersion !== null) {
        instance.state.set("selectedCatalogVersion", null);
      }
      instance.forms.discard("sourceInstallForm");
      instance.forms.discard("offlinePlanForm");
    });

    function onCatalogVersionSelected(selection) {
      instance.state.set("selectedCatalogVersion", selection?.primaryKey ?? null);
    }

    function discardCatalogDetail() {
      instance.forms.discard("sourceInstallForm");
      instance.forms.discard("offlinePlanForm");
      instance.state.setState({
        selectedCatalogEntry: null,
        selectedCatalogVersion: null,
      });
    }

    function closeCatalogDetail() {
      discardCatalogDetail();
    }

    function openCatalogUpgrade() {
      // Bridge from the file upgrade flow: the upgrade instance binding stays while the reader picks a catalog release.
      instance.state.setState({
        view: "catalog",
        selectedCatalogEntry: null,
        selectedCatalogVersion: null,
      });
    }

    function cancelCatalogUpgrade() {
      marketFlow.value = null;
      instance.state.setState({
        selectedInstallation: null,
        upgradeInstanceId: null,
      });
    }

    function onSourceInstallApplied() {
      marketFlow.value = null;
      instance.forms.discard("sourceInstallForm");
      instance.state.setState({
        selectedCatalogEntry: null,
        selectedCatalogVersion: null,
        selectedInstallation: null,
        upgradeInstanceId: null,
      });
      refreshAll();
    }

    function onBundleDownloaded(result) {
      if (result?.kind === "file") {
        // Clear dirty state once the archive download has succeeded so leaving the detail does not prompt.
        instance.forms.discard("offlinePlanForm");
      }
    }

    return {
      t,
      appIcon,
      applicationsRef,
      marketInventoryRef,
      maintainableRef,
      platformUpgradePreflightRef,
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
      platformUpgradeTargetReleaseDraft,
      platformUpgradeTargetVersionDraft,
      platformUpgradeTargetBuiltinsDraft,
      platformUpgradePreflightConfirmed,
      runPlatformUpgradePreflight,
      publicSourceConfigured,
      privateSourceConfigured,
      catalogKinds: CATALOG_KINDS,
      catalogSearchText,
      catalogKindValue,
      showArchivedCatalogValue,
      showArchivedVersionsValue,
      catalogEntrySelected,
      catalogUpgradeActive,
      onCatalogVersionSelected,
      closeCatalogDetail,
      openCatalogUpgrade,
      cancelCatalogUpgrade,
      onSourceInstallApplied,
      onBundleDownloaded,
    };
  },
});
