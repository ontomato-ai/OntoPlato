import { computed, ref, watch } from "vue";
import {
  appIcon,
  mountPanel,
  usePanelContext,
  usePanelOutput,
} from "@ontomato/sdk/panel";

/*
 * Built-in application gallery & market panel (rulings 1371 & 1372), simplified to two views:
 * - Gallery: available applications and enabled agents via `platform:Application.available`, unchanged.
 * - Market: one merged installable catalog (`platform:Market.catalog`, `panelRecordQuery` with owner
 *   diagnostics) behind the "installable" switch, and the domain installation inventory behind "installed".
 * Everything is assembled from official SDK components (`InfoBanner`, `ObjectList`, `FileUploadControl`,
 * `ObjectForm`, `OperationButton`, `SectionGroup`, `SegmentedControl`, `PageHeader`); no business data is drawn in the template.
 */

const CATEGORIES = ["all", "business", "agents", "build", "admin"];
const VIEWS = ["gallery", "market"];
const MARKET_TABS = ["installable", "installed"];
const CATALOG_KINDS = ["all", "application", "component-package", "skill", "identity-plugin", "data-adapter", "execution-engine-adapter"];
const CATALOG_SOURCES = ["all", "public", "private"];
const ADOPT_KINDS = ["all", "component-package", "skill", "application"];
const ADOPT_VERIFICATION_OPTIONS = [
  { value: "source", labelKey: "adopt.verify.source" },
  { value: "file", labelKey: "adopt.verify.file" },
];

await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();
    const values = instance.state.values;

    const applicationsRef = ref(null);
    const marketCatalogRef = ref(null);
    const marketInventoryRef = ref(null);
    const maintainableRef = ref(null);
    const adoptableAssetsRef = ref(null);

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

    // ---- Maintained-application filter: switches the gallery list to the maintainable query ----
    const maintainedValue = computed({
      get: () => values.value.maintained === true,
      set: (value) => {
        instance.state.set("maintained", value === true ? true : null);
      },
    });

    // ---- Permission & readiness outputs from official components ----
    const canMarketReadOutput = usePanelOutput("marketAccess", "canRead");
    const canMarketChangeOutput = usePanelOutput("marketAccess", "canChange");
    const privateConfiguredOutput = usePanelOutput("marketAccess", "privateConfigured");
    const canMarketRead = computed(() => canMarketReadOutput.value === true);
    const canMarketChange = computed(() => canMarketChangeOutput.value === true);
    const canSeeMarket = computed(() => canMarketRead.value || canMarketChange.value);
    const privateSourceConfigured = computed(() => privateConfiguredOutput.value === true);

    // ---- Top-level view state ----
    const availableViews = computed(() => {
      const list = ["gallery"];
      if (canSeeMarket.value) list.push("market");
      return list;
    });
    const showViewSwitch = computed(() => availableViews.value.length > 1);

    const view = computed(() => {
      const raw = typeof values.value.view === "string" && VIEWS.includes(values.value.view) ? values.value.view : "gallery";
      if (raw === "market" && canMarketReadOutput.value !== null && canMarketChangeOutput.value !== null && !canSeeMarket.value) {
        return "gallery";
      }
      return raw;
    });

    function selectView(next) {
      instance.state.set("view", next);
    }

    // ---- Market tab switch (installable catalog vs installed inventory) ----
    const marketTab = computed(() => {
      const raw = values.value.marketTab;
      return typeof raw === "string" && MARKET_TABS.includes(raw) ? raw : "installable";
    });

    function selectMarketTab(next) {
      instance.state.set("marketTab", next);
    }

    function refreshMarket() {
      marketCatalogRef.value?.refresh?.();
      marketInventoryRef.value?.refresh?.();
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

    const catalogSourceValue = computed({
      get: () => {
        const raw = values.value.catalogSource;
        return typeof raw === "string" && CATALOG_SOURCES.includes(raw) ? raw : "all";
      },
      set: (value) => {
        instance.state.set("catalogSource", CATALOG_SOURCES.includes(value) ? value : "all");
      },
    });

    // ---- Catalog entry detail: version picking and on-demand install/offline action sections ----
    const selectedCatalogEntryKey = computed(() => {
      const entry = values.value.selectedCatalogEntry;
      return entry && typeof entry === "object" && typeof entry.primaryKey === "string" ? entry.primaryKey : null;
    });
    const catalogEntrySelected = computed(() => selectedCatalogEntryKey.value !== null);

    const hasOtherVersionsOutput = usePanelOutput("catalogHeader", "hasOtherVersions");
    const hasOtherVersions = computed(() => hasOtherVersionsOutput.value === true);

    const versionsOpened = ref(false);
    const catalogAction = ref(null); // null | "install" | "offline"

    // A different entry makes a previously picked version meaningless and the entry-specific form drafts stale.
    watch(selectedCatalogEntryKey, (next, previous) => {
      if (next === previous) return;
      catalogAction.value = null;
      versionsOpened.value = false;
      if (values.value.selectedCatalogVersion !== null) {
        instance.state.set("selectedCatalogVersion", null);
      }
      instance.forms.discard("sourceInstallForm");
      instance.forms.discard("offlinePlanForm");
    });

    function onVersionsToggle(event) {
      if (event.target?.open) versionsOpened.value = true;
    }

    function onCatalogVersionSelected(selection) {
      const next = selection?.primaryKey ?? null;
      if (next !== (values.value.selectedCatalogVersion ?? null)) {
        instance.forms.discard("sourceInstallForm");
        instance.forms.discard("offlinePlanForm");
      }
      instance.state.set("selectedCatalogVersion", next);
    }

    function toggleCatalogAction(next) {
      catalogAction.value = catalogAction.value === next ? null : next;
    }

    function closeCatalogDetail() {
      catalogAction.value = null;
      versionsOpened.value = false;
      instance.forms.discard("sourceInstallForm");
      instance.forms.discard("offlinePlanForm");
      instance.state.setState({
        selectedCatalogEntry: null,
        selectedCatalogVersion: null,
      });
    }

    function onSourceInstallApplied(_ref, saved) {
      captureInstallGuidance(saved);
      closeCatalogDetail();
      refreshMarket();
      applicationsRef.value?.refresh?.();
      maintainableRef.value?.refresh?.();
    }

    function onBundleDownloaded(result) {
      if (result?.kind === "file") {
        // Clear dirty state once the archive download has succeeded so leaving the detail does not prompt.
        instance.forms.discard("offlinePlanForm");
      }
    }

    // ---- Skill adoption guidance: the owner receipt carries the message and the agents that can select it ----
    const skillGuidance = ref([]);

    function guidanceTarget(target) {
      if (!target || typeof target !== "object") return null;
      if (typeof target.className !== "string" || typeof target.primaryKey !== "string") return null;
      return {
        className: target.className,
        primaryKey: target.primaryKey,
        label: typeof target.label === "string" && target.label ? target.label : target.primaryKey,
        editable: target.editable === false ? false : undefined,
      };
    }

    function installGuidanceEntries(saved) {
      const completed = saved?.data?.completed;
      if (!Array.isArray(completed)) return [];
      return completed.flatMap((receipt) => {
        const guidance = receipt?.guidance;
        if (!guidance || typeof guidance !== "object" || typeof guidance.message !== "string" || !guidance.message) return [];
        return [{
          message: guidance.message,
          settingsPath: typeof guidance.settingsPath === "string" ? guidance.settingsPath : "",
          targets: Array.isArray(guidance.targets) ? guidance.targets.map(guidanceTarget).filter(Boolean) : [],
        }];
      });
    }

    function captureInstallGuidance(saved) {
      skillGuidance.value = installGuidanceEntries(saved);
    }

    function agentSettingsAddress(target) {
      const params = new URLSearchParams();
      params.set("selected", target.primaryKey);
      params.set("tab", "capabilities");
      return `/agents/settings/detail?${params.toString()}`;
    }

    function dismissSkillGuidance() {
      skillGuidance.value = [];
    }

    // ---- Instance flows: upgrade (source or file) and uninstall, all keyed by activeInstanceId ----
    const upgradeDialogOpen = ref(false);
    const uninstallDialogOpen = ref(false);

    const activeInstanceIdValue = computed(() =>
      typeof values.value.activeInstanceId === "string" && values.value.activeInstanceId
        ? values.value.activeInstanceId
        : null,
    );

    function openUpgradeDialog(installationRef) {
      if (!installationRef?.primaryKey) return;
      instance.state.set("activeInstanceId", installationRef.primaryKey);
      upgradeDialogOpen.value = true;
    }

    function closeUpgradeDialog() {
      upgradeDialogOpen.value = false;
      instance.forms.discard("upgradeForm");
      instance.state.set("activeInstanceId", null);
    }

    function onUpgradeDialogClosed() {
      instance.forms.discard("upgradeForm");
      instance.state.set("activeInstanceId", null);
    }

    function onUpgradeApplied(_ref, saved) {
      captureInstallGuidance(saved);
      closeUpgradeDialog();
      refreshMarket();
      applicationsRef.value?.refresh?.();
      maintainableRef.value?.refresh?.();
    }

    function openUninstallDialog(installationRef) {
      if (!installationRef?.primaryKey) return;
      instance.state.set("activeInstanceId", installationRef.primaryKey);
      uninstallDialogOpen.value = true;
    }

    function closeUninstallDialog() {
      uninstallDialogOpen.value = false;
      instance.state.set("activeInstanceId", null);
    }

    function onUninstallDialogClosed() {
      instance.state.set("activeInstanceId", null);
    }

    function onUninstallDone(outcome) {
      if (outcome?.kind !== "success") return;
      closeUninstallDialog();
      refreshMarket();
    }

    function onMarketMutationDone() {
      refreshMarket();
      maintainableRef.value?.refresh?.();
    }

    function onInventoryRowAction({ id, ref: rowRef }) {
      if (id === "upgrade") openUpgradeDialog(rowRef);
      else if (id === "upgradeFile") openFileUpgrade(rowRef);
      else if (id === "uninstall") openUninstallDialog(rowRef);
    }

    // ---- File install/upgrade flow: stage archives, then confirm in the owner prepare form ----
    const fileDialogOpen = ref(false);
    const stagedReceipts = usePanelOutput("marketPackages", "receipts");
    const hasStagedPackages = computed(() => Array.isArray(stagedReceipts.value) && stagedReceipts.value.length > 0);
    const fileUpgradeActive = computed(() => activeInstanceIdValue.value !== null);
    const fileDialogTitle = computed(() => fileUpgradeActive.value ? t("market.upgradeFile") : t("market.fileInstallTitle"));

    function openFileInstall() {
      instance.state.set("activeInstanceId", null);
      fileDialogOpen.value = true;
    }

    function openFileUpgrade(installationRef) {
      if (!installationRef?.primaryKey) return;
      instance.state.set("activeInstanceId", installationRef.primaryKey);
      fileDialogOpen.value = true;
    }

    function closeFileDialog() {
      fileDialogOpen.value = false;
      instance.forms.discard("installForm");
      instance.state.set("activeInstanceId", null);
    }

    function onFileDialogClosed() {
      instance.forms.discard("installForm");
      instance.state.set("activeInstanceId", null);
    }

    function onInstallApplied(_ref, saved) {
      captureInstallGuidance(saved);
      closeFileDialog();
      refreshMarket();
      applicationsRef.value?.refresh?.();
      maintainableRef.value?.refresh?.();
    }

    // ---- Domain adoption flow: select one unmanaged local asset, verify it, then adopt it in place ----
    const adoptDialogOpen = computed({
      get: () => values.value.adoptDialogOpen === true,
      set: (value) => {
        instance.state.set("adoptDialogOpen", Boolean(value));
      },
    });
    const adoptVerification = computed({
      get: () => values.value.adoptVerification === "file" ? "file" : "source",
      set: (value) => {
        instance.state.set("adoptVerification", value === "file" ? "file" : "source");
      },
    });
    const adoptStagedReceipts = usePanelOutput("adoptPackages", "receipts");
    const hasAdoptStagedPackage = computed(() => Array.isArray(adoptStagedReceipts.value) && adoptStagedReceipts.value.length > 0);
    const stagedAdoptReceiptsKey = computed(() => (
      Array.isArray(adoptStagedReceipts.value)
        ? JSON.stringify(adoptStagedReceipts.value.map(receipt => (
          receipt && typeof receipt === "object" && typeof receipt.uploadId === "string" ? receipt.uploadId : receipt
        )))
        : ""
    ));

    function adoptAssetParts(key) {
      if (typeof key !== "string") return null;
      const separator = key.indexOf(":");
      if (separator <= 0 || separator === key.length - 1) return null;
      const kind = key.slice(0, separator);
      if (!ADOPT_KINDS.slice(1).includes(kind)) return null;
      return { kind, assetId: key.slice(separator + 1) };
    }

    const adoptAssetKey = computed(() => {
      const selected = values.value.selectedAdoptAsset;
      return selected && typeof selected === "object" && typeof selected.primaryKey === "string" ? selected.primaryKey : null;
    });
    const adoptAssetSelected = computed(() => adoptAssetParts(adoptAssetKey.value) !== null);
    const selectedAdoptableKey = computed(() => adoptAssetKey.value ?? "none");

    watch(adoptAssetKey, (key) => {
      instance.forms.discard("adoptForm");
      instance.forms.discard("adoptSourceForm");
      const parts = adoptAssetParts(key);
      instance.state.setState({
        adoptKind: parts?.kind ?? null,
        adoptAssetId: parts?.assetId ?? null,
      });
    }, { immediate: true, flush: "sync" });

    watch(stagedAdoptReceiptsKey, (next, previous) => {
      if (next !== previous) instance.forms.discard("adoptForm");
    }, { flush: "sync" });

    const adoptKindFilterValue = computed({
      get: () => {
        const raw = values.value.adoptKindFilter;
        return typeof raw === "string" && ADOPT_KINDS.includes(raw) ? raw : "all";
      },
      set: (value) => {
        instance.state.setState({
          adoptKindFilter: ADOPT_KINDS.includes(value) ? value : "all",
          selectedAdoptAsset: null,
        });
      },
    });

    function resetAdoptDialogState() {
      instance.forms.discard("adoptForm");
      instance.forms.discard("adoptSourceForm");
      instance.state.setState({
        selectedAdoptAsset: null,
        adoptKind: null,
        adoptAssetId: null,
        adoptKindFilter: "all",
      });
    }

    function openAdoptDialog() {
      resetAdoptDialogState();
      adoptVerification.value = "source";
      adoptDialogOpen.value = true;
    }

    function closeAdoptDialog() {
      adoptDialogOpen.value = false;
      resetAdoptDialogState();
    }

    function onAdoptDialogClosed() {
      resetAdoptDialogState();
    }

    function selectAdoptVerification(next) {
      if (adoptVerification.value === next) return;
      instance.forms.discard("adoptForm");
      instance.forms.discard("adoptSourceForm");
      adoptVerification.value = next;
    }

    function onAdoptApplied() {
      closeAdoptDialog();
      refreshMarket();
      applicationsRef.value?.refresh?.();
      maintainableRef.value?.refresh?.();
    }

    // ---- Export flow: one maintainable application's package metadata, downloaded as a ZIP archive ----
    const exportDialogOpen = ref(false);

    function openExportDialog(appRef) {
      if (!appRef?.primaryKey) return;
      const target = { className: "platform:Application", primaryKey: appRef.primaryKey };
      instance.state.setState({
        exportApp: target,
        exportAppId: appRef.primaryKey,
      });
      exportDialogOpen.value = true;
    }

    function closeExportDialog() {
      exportDialogOpen.value = false;
      instance.forms.discard("exportForm");
      instance.state.setState({
        exportApp: null,
        exportAppId: null,
      });
    }

    function onExportDialogClosed() {
      instance.forms.discard("exportForm");
      instance.state.setState({
        exportApp: null,
        exportAppId: null,
      });
    }

    function onMaintainableRowAction({ id, ref: rowRef }) {
      if (id === "export") openExportDialog(rowRef);
    }

    function onExportDownloaded(result) {
      if (result?.kind === "file") {
        // Clear dirty state once the archive download has succeeded so closing does not prompt.
        instance.forms.discard("exportForm");
        closeExportDialog();
      }
    }

    return {
      t,
      appIcon,
      applicationsRef,
      marketCatalogRef,
      marketInventoryRef,
      maintainableRef,
      adoptableAssetsRef,
      categories: CATEGORIES,
      category,
      searchText,
      filtered,
      selectCategory,
      clearFilters,
      maintainedValue,
      canMarketChange,
      availableViews,
      showViewSwitch,
      view,
      selectView,
      marketTabs: MARKET_TABS,
      marketTab,
      selectMarketTab,
      refreshMarket,
      catalogKinds: CATALOG_KINDS,
      catalogSources: CATALOG_SOURCES,
      catalogSearchText,
      catalogKindValue,
      catalogSourceValue,
      privateSourceConfigured,
      catalogEntrySelected,
      hasOtherVersions,
      versionsOpened,
      catalogAction,
      onVersionsToggle,
      onCatalogVersionSelected,
      toggleCatalogAction,
      closeCatalogDetail,
      onSourceInstallApplied,
      onBundleDownloaded,
      skillGuidance,
      agentSettingsAddress,
      dismissSkillGuidance,
      upgradeDialogOpen,
      uninstallDialogOpen,
      onInventoryRowAction,
      onUpgradeDialogClosed,
      onUpgradeApplied,
      onUninstallDialogClosed,
      onUninstallDone,
      onMarketMutationDone,
      fileDialogOpen,
      hasStagedPackages,
      fileUpgradeActive,
      fileDialogTitle,
      openFileInstall,
      onFileDialogClosed,
      onInstallApplied,
      adoptKinds: ADOPT_KINDS,
      adoptDialogOpen,
      adoptVerification,
      adoptVerificationOptions: ADOPT_VERIFICATION_OPTIONS,
      adoptKindFilterValue,
      adoptAssetSelected,
      selectedAdoptableKey,
      stagedAdoptReceiptsKey,
      hasAdoptStagedPackage,
      openAdoptDialog,
      onAdoptDialogClosed,
      selectAdoptVerification,
      onAdoptApplied,
      exportDialogOpen,
      onMaintainableRowAction,
      onExportDialogClosed,
      onExportDownloaded,
    };
  },
});
