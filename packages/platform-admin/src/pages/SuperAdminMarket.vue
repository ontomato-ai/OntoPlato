<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Archive, Copy, RefreshCw, Upload } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { RouterLink } from "vue-router";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { usePageActions } from "@ontomato/platform-shell";
import type {
  MarketAdoptableAsset,
  MarketAdoptPreflightResponse,
  MarketAdoptRequest,
  MarketApplyRequest,
  MarketArtifact,
  MarketCatalogCoordinate,
  MarketInstallation,
  MarketInstallReceipt,
  MarketIssue,
  MarketKind,
  MarketPackageInspection,
  MarketPackageSummary,
  MarketPluginPendingStatus,
  MarketPluginRuntimeFact,
  MarketPluginRuntimeReport,
  MarketPluginRuntimeStatus,
  MarketPostInstallGuidance,
  MarketPreflightResponse,
  MarketDeploymentSourcesResponse,
  MarketUninstallReceipt,
  MarketUpgradeCandidateSummary,
  MarketUpgradeCandidatesResponse,
} from "@ontomato/contracts/market";
import { PlatformHttpError } from "../api";
import type {
  MarketDeploymentCatalogEntryResponse,
  MarketDeploymentCatalogItem,
  MarketDeploymentCatalogRelease,
  MarketDeploymentSourcePreflightResponse,
} from "../api";
import { usePlatformAdminApi } from "../context";
import CopyableId from "../components/CopyableId.vue";
import MarketApplyFailureAlert from "../components/MarketApplyFailureAlert.vue";
import MarketPreflightPanel from "../components/MarketPreflightPanel.vue";

type DeploymentMarketKind = "component-package" | "identity-plugin" | "data-adapter" | "execution-engine-adapter";
type MarketSource = "public" | "private";
type FileDialogMode = "install" | "upgrade";
type AdoptVerification = "source" | "file";
type AdoptableDeploymentKind = "component-package" | "identity-plugin" | "data-adapter";
type AdoptKindFilter = "all" | AdoptableDeploymentKind;
type GuidanceOperation = "install" | "upgrade" | "uninstall";

interface MarketApplyFailureDetails {
  completed: readonly MarketInstallReceipt[];
  failed: MarketArtifact;
  ownerApplied: boolean;
}

interface InstallationTableRow {
  installation: MarketInstallation;
  runtimeFact?: MarketPluginRuntimeFact;
}

interface GuidanceNotice {
  key: string;
  operation: GuidanceOperation;
  instanceId: string;
  name: string;
  version: string;
  restartRequired: boolean;
  pluginKey?: string;
  guidance?: MarketPostInstallGuidance;
}

const deploymentKinds: DeploymentMarketKind[] = [
  "component-package",
  "identity-plugin",
  "data-adapter",
  "execution-engine-adapter",
];

const adoptableDeploymentKinds: AdoptableDeploymentKind[] = [
  "component-package",
  "identity-plugin",
  "data-adapter",
];

const { t, locale } = useI18n();
const adminApi = usePlatformAdminApi();

const loading = ref(false);
const catalogLoading = ref(false);
const installationsLoading = ref(false);
const activeView = ref<"installable" | "installed">("installable");
const sources = ref<MarketDeploymentSourcesResponse | null>(null);
const catalogItems = ref<MarketDeploymentCatalogItem[]>([]);
const catalogDiagnostics = ref<string[]>([]);
const catalogCanChange = ref(false);
const installations = ref<MarketInstallation[]>([]);
const installationsCanChange = ref(false);
const pluginRuntime = ref<MarketPluginRuntimeReport | null>(null);
const guidanceNotices = ref<GuidanceNotice[]>([]);
const catalogFilters = reactive({
  source: "all" as "all" | MarketSource,
  kind: "all" as "all" | DeploymentMarketKind,
  search: "",
});
let searchTimer: ReturnType<typeof setTimeout> | undefined;
let catalogRequestSerial = 0;
let installationsRequestSerial = 0;

const detailRequest = { current: 0 };
const detail = reactive({
  visible: false,
  loading: false,
  error: "",
  source: "public" as MarketSource,
  id: "",
  selectedVersion: "",
  entry: null as MarketDeploymentCatalogEntryResponse | null,
  versions: [] as MarketDeploymentCatalogRelease[],
  installOpen: false,
  installLoading: false,
  installApplying: false,
  installError: "",
  installFailure: null as MarketApplyFailureDetails | null,
  installPreflight: null as MarketDeploymentSourcePreflightResponse | null,
  downloading: false,
});
let detailPreflightSerial = 0;

const fileDialogVisible = ref(false);
const fileMode = ref<FileDialogMode>("install");
const fileTarget = ref<MarketInstallation | null>(null);
const fileInput = ref<HTMLInputElement | null>(null);
const selectedFiles = ref<File[]>([]);
const fileInspection = ref<MarketPackageInspection | null>(null);
const fileRootKey = ref("");
const filePreflight = ref<MarketPreflightResponse | null>(null);
const fileError = ref("");
const fileApplyFailure = ref<MarketApplyFailureDetails | null>(null);
const fileBusy = ref<"" | "inspect" | "preflight" | "apply">("");
let fileFlowSerial = 0;

const upgradeVisible = ref(false);
const upgradeInstallation = ref<MarketInstallation | null>(null);
const upgradeCandidates = ref<MarketUpgradeCandidatesResponse | null>(null);
const selectedUpgradeKey = ref("");
const upgradePreflight = ref<MarketDeploymentSourcePreflightResponse | null>(null);
const upgradeError = ref("");
const upgradeApplyFailure = ref<MarketApplyFailureDetails | null>(null);
const upgradeLoading = ref(false);
const upgradePreflightLoading = ref(false);
const upgradeApplying = ref(false);
let upgradeDialogSerial = 0;
let upgradePreflightSerial = 0;

const uninstallVisible = ref(false);
const uninstallInstallation = ref<MarketInstallation | null>(null);
const uninstallIssues = ref<readonly MarketIssue[]>([]);
const uninstallImpacts = ref<readonly MarketIssue[]>([]);
const uninstallError = ref("");
const uninstallApplyFailure = ref<MarketApplyFailureDetails | null>(null);
const uninstallLoading = ref(false);
const uninstallApplying = ref(false);
const uninstallReady = ref(false);
let uninstallRequestSerial = 0;

const adoptVisible = ref(false);
const adoptLoading = ref(false);
const adoptAssets = ref<MarketAdoptableAsset[]>([]);
const adoptCatalogCoordinates = ref<Array<MarketCatalogCoordinate & { kind: MarketKind; title: string; archived: boolean }>>([]);
const adoptKindFilter = ref<AdoptKindFilter>("all");
const adoptSelectedAssetKey = ref("");
const adoptVerification = ref<AdoptVerification>("source");
const adoptCoordinateKey = ref("");
const adoptFileInput = ref<HTMLInputElement | null>(null);
const adoptFile = ref<File | null>(null);
const adoptPreflight = ref<MarketAdoptPreflightResponse | null>(null);
const adoptError = ref("");
const adoptBusy = ref<"" | "preflight" | "apply">("");
let adoptDialogSerial = 0;
let adoptFlowSerial = 0;

usePageActions(() => ({
  actions: [
    {
      id: "market-file-install",
      label: t("superAdmin.market.installFromFile"),
      icon: Upload,
      primary: true,
      disabled: !installationsCanChange.value,
      onClick: () => openFileDialog("install"),
    },
    {
      id: "market-adopt",
      label: t("superAdmin.market.adoptLocalPackages"),
      icon: Archive,
      disabled: !installationsCanChange.value,
      onClick: () => void openAdoptDialog(),
    },
    {
      id: "refresh",
      label: t("common.refresh"),
      icon: RefreshCw,
      loading: loading.value,
      onClick: () => void refreshAll(),
    },
  ],
}));

const marketCanChange = computed(() => catalogCanChange.value && installationsCanChange.value);
const showSourceFilter = computed(() => sources.value?.privateConfigured === true);
const diagnosticsLine = computed(() => catalogDiagnostics.value.join(" · "));
const platformCoreVersion = computed(() => sources.value?.platformCoreVersion ?? null);
const sourceInstallBlocked = computed(() => planBlocked(detail.installPreflight?.plan ?? null));
const fileApplyBlocked = computed(() => planBlocked(filePreflight.value));
const upgradeApplyBlocked = computed(() => planBlocked(upgradePreflight.value?.plan ?? null));
const fileDialogTitle = computed(() => fileMode.value === "upgrade"
  ? t("superAdmin.market.fileUpgradeTitle")
  : t("superAdmin.market.fileInstallTitle"));
const selectedAdoptAsset = computed(() => adoptAssets.value.find(asset => adoptAssetKey(asset) === adoptSelectedAssetKey.value) ?? null);
const fileRootOptions = computed(() => {
  const packages = fileInspection.value?.packages ?? [];
  if (fileMode.value === "install") return packages;
  return packages.filter(pack => pack.id === fileTarget.value?.id);
});
const fileCanConfirm = computed(() => Boolean(
  filePreflight.value && currentFileRequest() && !fileApplyBlocked.value && fileBusy.value !== "apply",
));
const selectedUpgradeCandidate = computed(() => {
  const candidates = upgradeCandidates.value?.candidates ?? [];
  return candidates.find(candidate => upgradeCandidateKey(candidate) === selectedUpgradeKey.value) ?? null;
});
const upgradeCanConfirm = computed(() => Boolean(
  upgradePreflight.value && selectedUpgradeCandidate.value && !upgradeApplyBlocked.value && !upgradeApplying.value,
));
const adoptCoordinateOptions = computed(() => {
  const kind = selectedAdoptAsset.value?.kind;
  return adoptCatalogCoordinates.value
    .filter(item => !kind || item.kind === kind)
    .map(item => ({
      key: coordinateKey(item),
      coordinate: { source: item.source, id: item.id, version: item.version } satisfies MarketCatalogCoordinate,
      label: `${item.title} ${item.version} · ${sourceLabel(item.source)}${item.archived ? ` · ${t("superAdmin.market.archived")}` : ""}`,
    }));
});
const adoptCanConfirm = computed(() => adoptPreflight.value?.ok === true && adoptBusy.value !== "apply");
const filteredAdoptAssets = computed(() => adoptAssets.value.filter(asset =>
  adoptKindFilter.value === "all" || asset.kind === adoptKindFilter.value,
));
const runtimeFactsByInstance = computed(() => {
  const facts = new Map<string, MarketPluginRuntimeFact>();
  for (const fact of pluginRuntime.value?.plugins ?? []) {
    if (fact.instanceId) facts.set(fact.instanceId, fact);
  }
  return facts;
});
const runtimeFactsByPlugin = computed(() => {
  const facts = new Map<string, MarketPluginRuntimeFact>();
  for (const fact of pluginRuntime.value?.plugins ?? []) {
    if (!fact.instanceId) facts.set(`${fact.kind}:${fact.pluginId}`, fact);
  }
  return facts;
});
const pendingRemovalFacts = computed(() => (pluginRuntime.value?.plugins ?? []).filter(fact =>
  fact.instanceId === undefined && fact.pendingStatus === "pending_remove",
));
const installationRows = computed<InstallationTableRow[]>(() => installations.value.map(installation => ({
  installation,
  runtimeFact: runtimeFactForInstallation(installation),
})));

watch(() => [catalogFilters.source, catalogFilters.kind], () => {
  void loadCatalog().catch(showError);
});

watch(() => catalogFilters.search, () => {
  if (searchTimer) clearTimeout(searchTimer);
  searchTimer = setTimeout(() => void loadCatalog().catch(showError), 300);
});

onBeforeUnmount(() => {
  if (searchTimer) clearTimeout(searchTimer);
});

onMounted(() => {
  void refreshAll();
});

function errorMessage(error: unknown): string {
  if (error instanceof PlatformHttpError && error.serviceMessageMissing) {
    return t("admin.requestFailedWithStatus", { status: error.status });
  }
  return error instanceof Error && error.message ? error.message : t("admin.requestFailed");
}

function showError(error: unknown): void {
  ElMessage.error(errorMessage(error));
}

function invalidateDetailPreflight(): void {
  detailPreflightSerial += 1;
  detail.installPreflight = null;
  detail.installFailure = null;
}

function invalidateFileFlow(): void {
  fileFlowSerial += 1;
  filePreflight.value = null;
  fileApplyFailure.value = null;
}

function invalidateAdoptFlow(): void {
  adoptFlowSerial += 1;
  adoptPreflight.value = null;
  if (adoptBusy.value === "preflight") adoptBusy.value = "";
}

function planBlocked(steps: MarketPreflightResponse | null): boolean {
  return (steps ?? []).some(step => step.issues.length > 0);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function artifactDetails(value: unknown): MarketArtifact | null {
  if (!isRecord(value) || typeof value.id !== "string" || typeof value.version !== "string") return null;
  return { id: value.id, version: value.version };
}

function installReceiptDetails(value: unknown): value is MarketInstallReceipt {
  return isRecord(value)
    && isRecord(value.installation)
    && typeof value.installation.instanceId === "string"
    && typeof value.installation.id === "string"
    && typeof value.installation.version === "string"
    && typeof value.restartRequired === "boolean";
}

function applyFailureDetails(error: unknown): MarketApplyFailureDetails | null {
  if (!(error instanceof PlatformHttpError) || !isRecord(error.details)) return null;
  const failed = artifactDetails(error.details.failed);
  const completed = error.details.completed;
  if (!failed || !Array.isArray(completed) || !completed.every(installReceiptDetails) || typeof error.details.ownerApplied !== "boolean") {
    return null;
  }
  return { completed, failed, ownerApplied: error.details.ownerApplied };
}

function captureApplyFailure(error: unknown, operation?: GuidanceOperation): MarketApplyFailureDetails | null {
  const failure = applyFailureDetails(error);
  if (failure) {
    if (operation) captureApplyGuidance(failure.completed, operation);
    void refreshAfterMutation();
  }
  return failure;
}

function uninstallRecheckDetails(error: unknown): { issues: readonly MarketIssue[]; impacts: readonly MarketIssue[] } | null {
  if (!(error instanceof PlatformHttpError) || !isRecord(error.details)) return null;
  if (!Array.isArray(error.details.issues) || error.details.issues.length === 0) return null;
  const impacts = Array.isArray(error.details.impacts) ? error.details.impacts as MarketIssue[] : [];
  return { issues: error.details.issues as MarketIssue[], impacts };
}

function kindLabel(kind: string): string {
  const keys: Record<string, string> = {
    "component-package": "superAdmin.market.kindComponentPackage",
    "identity-plugin": "superAdmin.market.kindIdentityPlugin",
    "data-adapter": "superAdmin.market.kindDataAdapter",
    "execution-engine-adapter": "superAdmin.market.kindExecutionEngineAdapter",
    application: "superAdmin.market.kindApplication",
    skill: "superAdmin.market.kindSkill",
  };
  return keys[kind] ? t(keys[kind]) : kind;
}

function sourceLabel(source: string): string {
  return source === "private" ? t("superAdmin.market.sourcePrivate") : t("superAdmin.market.sourcePublic");
}

function acquisitionLabel(acquisition: string): string {
  return acquisition === "source" ? t("superAdmin.market.acquisitionCatalog") : t("superAdmin.market.acquisitionFile");
}

function compatibleLabel(compatible: boolean | null | undefined): string {
  if (compatible === true) return t("superAdmin.market.compatibleYes");
  if (compatible === false) return t("superAdmin.market.compatibleNo");
  return t("superAdmin.market.compatibleUnknown");
}

function compatibleTagType(compatible: boolean | null | undefined): "success" | "danger" | "info" {
  if (compatible === true) return "success";
  if (compatible === false) return "danger";
  return "info";
}

function installationTitle(installation: MarketInstallation): string {
  return installation.title || installation.id;
}

function productLabel(product: MarketInstallation["products"][number]): string {
  return `${product.kind}:${product.id}`;
}

function issueReference(issue: MarketIssue): string {
  if (issue.reference) return issue.reference;
  return issue.entry ? `${issue.entry.className} (${issue.entry.primaryKey})` : "";
}

function installationKind(installation: MarketInstallation): string {
  return installation.id.split(":")[1] ?? "";
}

function isJavaPluginKind(kind: string): kind is "identity-plugin" | "data-adapter" {
  return kind === "identity-plugin" || kind === "data-adapter";
}

function installedJavaPluginId(installation: MarketInstallation): string {
  const kind = installationKind(installation);
  const productKind = kind === "identity-plugin" ? "IDENTITY_PLUGIN" : "DATA_ADAPTER";
  const owned = installation.products.find(product => product.ownership === "installed" && product.kind === productKind);
  return owned?.id ?? installation.id.split(":")[2] ?? installation.id;
}

function javaPluginKeyForInstallation(installation: MarketInstallation): string | undefined {
  const kind = installationKind(installation);
  return isJavaPluginKind(kind) ? `${kind}:${installedJavaPluginId(installation)}` : undefined;
}

function runtimeFactForInstallation(installation: MarketInstallation): MarketPluginRuntimeFact | undefined {
  const direct = runtimeFactsByInstance.value.get(installation.instanceId);
  if (direct) return direct;
  const kind = installationKind(installation);
  if (!isJavaPluginKind(kind)) return undefined;
  return runtimeFactsByPlugin.value.get(`${kind}:${installedJavaPluginId(installation)}`);
}

function runtimeFactKey(fact: MarketPluginRuntimeFact): string {
  return fact.instanceId ?? `${fact.kind}:${fact.pluginId}`;
}

function runtimeUnreadableForInstallation(installation: MarketInstallation): boolean {
  return pluginRuntime.value?.readable === false && isJavaPluginKind(installationKind(installation));
}

function usesDiskPluginMetadata(fact: MarketPluginRuntimeFact): boolean {
  return fact.runtimeStatus === "not_found" && !fact.loadedVersion && !fact.loadedChecksum;
}

function runtimeStatusLabel(status: MarketPluginRuntimeStatus): string {
  const keys: Record<MarketPluginRuntimeStatus, string> = {
    loaded: "superAdmin.market.runtimeStatusLoaded",
    unconfigured: "superAdmin.market.runtimeStatusUnconfigured",
    not_found: "superAdmin.market.runtimeStatusNotFound",
    failed: "superAdmin.market.runtimeStatusFailed",
    unavailable: "superAdmin.market.runtimeStatusUnavailable",
  };
  return t(keys[status]);
}

function runtimeStatusTagType(status: MarketPluginRuntimeStatus): "success" | "warning" | "danger" | "info" {
  if (status === "loaded") return "success";
  if (status === "failed" || status === "not_found") return "danger";
  if (status === "unavailable") return "warning";
  return "info";
}

function pendingStatusLabel(status: MarketPluginPendingStatus | null | undefined): string {
  if (!status) return t("superAdmin.market.pendingStatusUnavailable");
  const keys: Record<MarketPluginPendingStatus, string> = {
    active: "superAdmin.market.pendingStatusActive",
    pending_enable: "superAdmin.market.pendingStatusPendingEnable",
    pending_replace: "superAdmin.market.pendingStatusPendingReplace",
    pending_remove: "superAdmin.market.pendingStatusPendingRemove",
  };
  return t(keys[status]);
}

function pendingStatusTagType(status: MarketPluginPendingStatus | null | undefined): "success" | "warning" | "info" {
  if (!status) return "info";
  return status === "active" ? "success" : "warning";
}

function showPendingRestart(fact: MarketPluginRuntimeFact): boolean {
  if (fact.runtimeStatus === "failed" && fact.pendingStatus === "active") return false;
  return fact.restartRequired && fact.pendingStatus !== null && fact.pendingStatus !== "active";
}

function spiCompatibilityLabel(compatible: boolean | undefined): string {
  if (compatible === true) return t("superAdmin.market.spiCompatible");
  if (compatible === false) return t("superAdmin.market.spiIncompatible");
  return "—";
}

function guidanceOperationLabel(operation: GuidanceOperation): string {
  if (operation === "install") return t("superAdmin.market.install");
  if (operation === "upgrade") return t("superAdmin.market.upgrade");
  return t("superAdmin.market.uninstall");
}

function guidanceNoticeTitle(notice: GuidanceNotice): string {
  if (notice.guidance?.message) return notice.guidance.message;
  if (notice.restartRequired && notice.guidance?.restartService) {
    return t("superAdmin.market.guidanceRestartFallback", { service: notice.guidance.restartService });
  }
  if (notice.restartRequired) return t("superAdmin.market.guidanceRestartGeneric");
  return t("superAdmin.market.guidanceNoticeFallback");
}

function isSuperAdminVerifyPath(path: string | undefined): boolean {
  return path === "/super-admin" || path?.startsWith("/super-admin?") === true;
}

function addGuidanceNotices(notices: readonly GuidanceNotice[]): void {
  if (!notices.length) return;
  const keys = new Set(notices.map(notice => notice.key));
  const pluginKeys = new Set(notices.map(notice => notice.pluginKey).filter((key): key is string => Boolean(key)));
  guidanceNotices.value = [
    ...notices,
    ...guidanceNotices.value.filter(notice =>
      !keys.has(notice.key) && (!notice.pluginKey || !pluginKeys.has(notice.pluginKey)),
    ),
  ];
}

function clearGuidanceNoticesForPlugins(pluginKeys: readonly (string | undefined)[]): void {
  const keys = new Set(pluginKeys.filter((key): key is string => Boolean(key)));
  if (!keys.size) return;
  guidanceNotices.value = guidanceNotices.value.filter(notice => !notice.pluginKey || !keys.has(notice.pluginKey));
}

function captureApplyGuidance(receipts: readonly MarketInstallReceipt[], operation: GuidanceOperation): void {
  clearGuidanceNoticesForPlugins(receipts.map(receipt => javaPluginKeyForInstallation(receipt.installation)));
  addGuidanceNotices(receipts
    .filter(receipt => receipt.restartRequired || receipt.guidance)
    .map(receipt => {
      const pluginKey = javaPluginKeyForInstallation(receipt.installation);
      return {
        key: `${operation}:${receipt.installation.instanceId}`,
        operation,
        instanceId: receipt.installation.instanceId,
        name: installationTitle(receipt.installation),
        version: receipt.installation.version,
        restartRequired: receipt.restartRequired,
        ...(pluginKey ? { pluginKey } : {}),
        ...(receipt.guidance ? { guidance: receipt.guidance } : {}),
      };
    }));
}

function captureUninstallGuidance(receipt: MarketUninstallReceipt, installation: MarketInstallation): void {
  const pluginKey = javaPluginKeyForInstallation(installation);
  clearGuidanceNoticesForPlugins([pluginKey]);
  if (!receipt.restartRequired && !receipt.guidance) return;
  addGuidanceNotices([{
    key: `uninstall:${receipt.instanceId}`,
    operation: "uninstall",
    instanceId: receipt.instanceId,
    name: installationTitle(installation),
    version: installation.version,
    restartRequired: receipt.restartRequired,
    ...(pluginKey ? { pluginKey } : {}),
    ...(receipt.guidance ? { guidance: receipt.guidance } : {}),
  }]);
}

function dismissGuidanceNotice(key: string): void {
  guidanceNotices.value = guidanceNotices.value.filter(notice => notice.key !== key);
}

async function copyGuidanceSnippet(snippet: string | undefined): Promise<void> {
  if (!snippet) return;
  if (await copyText(snippet)) {
    ElMessage.success(t("common.copiedToClipboard"));
  } else {
    ElMessage.warning(t("common.copyFailedManual"));
  }
}

async function loadSources(): Promise<void> {
  sources.value = await adminApi.getMarketDeploymentSources();
}

async function loadCatalog(): Promise<void> {
  const serial = ++catalogRequestSerial;
  catalogLoading.value = true;
  try {
    const result = await adminApi.getMarketDeploymentCatalog({
      source: catalogFilters.source,
      kind: catalogFilters.kind,
      search: catalogFilters.search,
    });
    if (serial !== catalogRequestSerial) return;
    catalogItems.value = result.items;
    catalogDiagnostics.value = result.diagnostics;
    catalogCanChange.value = result.canChange;
  } catch (error) {
    if (serial === catalogRequestSerial) throw error;
  } finally {
    if (serial === catalogRequestSerial) catalogLoading.value = false;
  }
}

function reconcileGuidanceNoticesWithRuntime(): void {
  const report = pluginRuntime.value;
  if (report?.readable !== true) return;
  const factsByPlugin = new Map(report.plugins.map(fact => [`${fact.kind}:${fact.pluginId}`, fact]));
  guidanceNotices.value = guidanceNotices.value.filter(notice => {
    if (!notice.pluginKey) return true;
    const fact = factsByPlugin.get(notice.pluginKey);
    if (notice.operation === "uninstall") {
      return Boolean(fact && fact.instanceId === undefined && fact.pendingStatus === "pending_remove");
    }
    if (!fact) return true;
    return fact.pendingStatus === "pending_enable" || fact.pendingStatus === "pending_replace";
  });
}

async function loadInstallations(): Promise<void> {
  const serial = ++installationsRequestSerial;
  installationsLoading.value = true;
  try {
    const result = await adminApi.getMarketDeploymentInstallations();
    if (serial !== installationsRequestSerial) return;
    installations.value = result.installations ?? [];
    installationsCanChange.value = result.canChange;
    pluginRuntime.value = result.pluginRuntime ?? null;
    reconcileGuidanceNoticesWithRuntime();
  } catch (error) {
    if (serial === installationsRequestSerial) throw error;
  } finally {
    if (serial === installationsRequestSerial) installationsLoading.value = false;
  }
}

async function refreshAll(): Promise<void> {
  loading.value = true;
  const results = await Promise.allSettled([loadSources(), loadCatalog(), loadInstallations()]);
  loading.value = false;
  const failure = results.find(result => result.status === "rejected");
  if (failure && failure.status === "rejected") showError(failure.reason);
}

async function refreshAfterMutation(): Promise<void> {
  const results = await Promise.allSettled([loadCatalog(), loadInstallations()]);
  const failure = results.find(result => result.status === "rejected");
  if (failure && failure.status === "rejected") showError(failure.reason);
}

async function openCatalogEntry(row: MarketDeploymentCatalogItem): Promise<void> {
  detail.visible = true;
  detail.source = row.source;
  detail.id = row.id;
  detail.selectedVersion = row.version;
  detail.entry = null;
  detail.versions = [];
  detail.installOpen = false;
  invalidateDetailPreflight();
  detail.installError = "";
  await loadCatalogEntry(true);
}

async function loadCatalogEntry(includeVersions: boolean): Promise<void> {
  const request = ++detailRequest.current;
  detail.loading = true;
  detail.error = "";
  try {
    const entryPromise = adminApi.getMarketDeploymentCatalogEntry(detail.source, detail.id, detail.selectedVersion || undefined);
    const versionsPromise = includeVersions
      ? adminApi.getMarketDeploymentCatalogVersions(detail.source, detail.id)
      : Promise.resolve(null);
    const [entry, versions] = await Promise.all([entryPromise, versionsPromise]);
    if (request !== detailRequest.current) return;
    detail.entry = entry;
    detail.selectedVersion = entry.release.version;
    if (versions) detail.versions = versions.versions;
  } catch (error) {
    if (request === detailRequest.current) detail.error = errorMessage(error);
  } finally {
    if (request === detailRequest.current) detail.loading = false;
  }
}

async function changeDetailVersion(version: string): Promise<void> {
  detail.selectedVersion = version;
  detail.installOpen = false;
  invalidateDetailPreflight();
  detail.installError = "";
  await loadCatalogEntry(false);
}

function detailVersionLabel(version: MarketDeploymentCatalogRelease): string {
  const suffix = version.recommended ? ` · ${t("superAdmin.market.recommended")}` : "";
  return `${version.version}${suffix}`;
}

async function toggleSourceInstall(): Promise<void> {
  if (!detail.entry?.installSupported) return;
  if (detail.installOpen) {
    detail.installOpen = false;
    invalidateDetailPreflight();
    return;
  }
  detail.installOpen = true;
  await runSourcePreflight();
}

async function runSourcePreflight(): Promise<void> {
  if (!detail.id || !detail.selectedVersion) return;
  invalidateDetailPreflight();
  const serial = detailPreflightSerial;
  detail.installLoading = true;
  detail.installError = "";
  try {
    const preflight = await adminApi.preflightMarketDeploymentSource({
      operation: "install",
      source: detail.source,
      id: detail.id,
      version: detail.selectedVersion,
    });
    if (serial === detailPreflightSerial) detail.installPreflight = preflight;
  } catch (error) {
    if (serial === detailPreflightSerial) detail.installError = errorMessage(error);
  } finally {
    if (serial === detailPreflightSerial) detail.installLoading = false;
  }
}

async function confirmSourceInstall(): Promise<void> {
  const preflight = detail.installPreflight;
  if (!preflight || sourceInstallBlocked.value) return;
  detail.installApplying = true;
  detail.installError = "";
  detail.installFailure = null;
  try {
    const applied = await adminApi.applyMarketDeploymentSource({
      operation: "install",
      source: detail.source,
      artifact: preflight.artifact,
      coordinates: preflight.coordinates,
    });
    const restart = applied.completed.some(receipt => receipt.restartRequired);
    captureApplyGuidance(applied.completed, "install");
    ElMessage.success(t(restart ? "superAdmin.market.installSuccessRestart" : "superAdmin.market.installSuccess"));
    detail.installOpen = false;
    invalidateDetailPreflight();
    await refreshAfterMutation();
  } catch (error) {
    detail.installFailure = captureApplyFailure(error, "install");
    detail.installError = errorMessage(error);
  } finally {
    detail.installApplying = false;
  }
}

async function downloadOfflineBundle(): Promise<void> {
  if (!detail.entry || detail.downloading) return;
  if (!platformCoreVersion.value) {
    ElMessage.error(t("superAdmin.market.platformVersionUnknown"));
    return;
  }
  detail.downloading = true;
  try {
    const download = await adminApi.downloadMarketDeploymentBundle({
      source: detail.source,
      id: detail.id,
      version: detail.selectedVersion,
      platformVersion: platformCoreVersion.value,
    });
    saveBlob(download.blob, download.filename);
  } catch (error) {
    showError(error);
  } finally {
    detail.downloading = false;
  }
}

function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 0);
}

function artifactKey(artifact: MarketArtifact): string {
  return `${artifact.id}@${artifact.version}`;
}

function packageKey(pack: MarketPackageSummary): string {
  return artifactKey(pack);
}

function openFileDialog(mode: FileDialogMode, installation: MarketInstallation | null = null): void {
  fileMode.value = mode;
  fileTarget.value = installation;
  fileDialogVisible.value = true;
  selectedFiles.value = [];
  fileInspection.value = null;
  fileRootKey.value = "";
  invalidateFileFlow();
  fileError.value = "";
  fileBusy.value = "";
}

function pickFiles(): void {
  fileInput.value?.click();
}

function onFilesPicked(event: Event): void {
  const input = event.target as HTMLInputElement;
  const files = Array.from(input.files ?? []);
  input.value = "";
  if (!files.length) return;
  fileError.value = "";
  if (files.length > 16 || files.some(file => !file.name.toLowerCase().endsWith(".zip"))) {
    selectedFiles.value = [];
    fileInspection.value = null;
    fileRootKey.value = "";
    invalidateFileFlow();
    fileBusy.value = "";
    fileError.value = t(files.length > 16 ? "superAdmin.market.tooManyFiles" : "superAdmin.market.onlyZipFiles");
    return;
  }
  selectedFiles.value = files;
  fileInspection.value = null;
  fileRootKey.value = "";
  invalidateFileFlow();
  void inspectSelectedFiles();
}

async function inspectSelectedFiles(): Promise<void> {
  if (!selectedFiles.value.length) return;
  const serial = fileFlowSerial;
  fileBusy.value = "inspect";
  fileError.value = "";
  try {
    const inspection = await adminApi.inspectMarketDeploymentPackages(selectedFiles.value);
    if (serial !== fileFlowSerial) return;
    fileInspection.value = inspection;
    const root = defaultFileRoot(inspection);
    fileRootKey.value = root ? artifactKey(root) : "";
    if (root) await runFilePreflight();
  } catch (error) {
    if (serial === fileFlowSerial) fileError.value = errorMessage(error);
  } finally {
    if (serial === fileFlowSerial && fileBusy.value === "inspect") fileBusy.value = "";
  }
}

function defaultFileRoot(inspection: MarketPackageInspection): MarketArtifact | null {
  if (fileMode.value === "install") return inspection.root;
  const targetId = fileTarget.value?.id;
  if (!targetId) return null;
  if (inspection.root?.id === targetId) return inspection.root;
  const match = inspection.packages.find(pack => pack.id === targetId);
  return match ? { id: match.id, version: match.version } : null;
}

function currentFileRoot(): MarketPackageSummary | null {
  return fileRootOptions.value.find(pack => packageKey(pack) === fileRootKey.value) ?? null;
}

function currentFileRequest(): MarketApplyRequest | null {
  const root = currentFileRoot();
  if (!root) return null;
  const artifact = { id: root.id, version: root.version };
  if (fileMode.value === "upgrade") {
    const target = fileTarget.value;
    if (!target) return null;
    return { operation: "upgrade", instanceId: target.instanceId, artifact };
  }
  return { operation: "install", artifact };
}

async function runFilePreflight(): Promise<void> {
  const request = currentFileRequest();
  invalidateFileFlow();
  const serial = fileFlowSerial;
  if (!request || !selectedFiles.value.length) return;
  fileBusy.value = "preflight";
  fileError.value = "";
  try {
    const preflight = await adminApi.preflightMarketDeploymentFiles(request, selectedFiles.value);
    if (serial === fileFlowSerial) filePreflight.value = preflight;
  } catch (error) {
    if (serial === fileFlowSerial) fileError.value = errorMessage(error);
  } finally {
    if (serial === fileFlowSerial && fileBusy.value === "preflight") fileBusy.value = "";
  }
}

function onFileRootChanged(): void {
  invalidateFileFlow();
  void runFilePreflight();
}

async function confirmFileApply(): Promise<void> {
  const request = currentFileRequest();
  if (!request || !filePreflight.value || fileApplyBlocked.value) return;
  fileBusy.value = "apply";
  fileError.value = "";
  fileApplyFailure.value = null;
  try {
    const applied = await adminApi.applyMarketDeploymentFiles(request, selectedFiles.value);
    const restart = applied.completed.some(receipt => receipt.restartRequired);
    captureApplyGuidance(applied.completed, fileMode.value === "upgrade" ? "upgrade" : "install");
    ElMessage.success(t(restart ? "superAdmin.market.applySuccessRestart" : "superAdmin.market.applySuccess"));
    fileDialogVisible.value = false;
    await refreshAfterMutation();
  } catch (error) {
    fileApplyFailure.value = captureApplyFailure(error, fileMode.value === "upgrade" ? "upgrade" : "install");
    fileError.value = errorMessage(error);
  } finally {
    if (fileBusy.value === "apply") fileBusy.value = "";
  }
}

function upgradeCandidateKey(candidate: MarketUpgradeCandidateSummary): string {
  return `${candidate.source}@${candidate.version}`;
}

async function openUpgradeDialog(installation: MarketInstallation): Promise<void> {
  const serial = ++upgradeDialogSerial;
  upgradeVisible.value = true;
  upgradeInstallation.value = installation;
  upgradeCandidates.value = null;
  selectedUpgradeKey.value = "";
  upgradePreflight.value = null;
  upgradePreflightSerial += 1;
  upgradeError.value = "";
  upgradeApplyFailure.value = null;
  upgradeLoading.value = true;
  try {
    const response = await adminApi.getMarketDeploymentUpgradeCandidates(installation.instanceId);
    if (serial !== upgradeDialogSerial) return;
    upgradeCandidates.value = response;
    const recommended = response.candidates.find(candidate => candidate.version === response.recommendedVersion)
      ?? response.candidates.find(candidate => candidate.compatible === true)
      ?? response.candidates[0];
    if (recommended) {
      selectedUpgradeKey.value = upgradeCandidateKey(recommended);
      await runUpgradePreflight();
    }
  } catch (error) {
    if (serial === upgradeDialogSerial) upgradeError.value = errorMessage(error);
  } finally {
    if (serial === upgradeDialogSerial) upgradeLoading.value = false;
  }
}

async function runUpgradePreflight(): Promise<void> {
  const installation = upgradeInstallation.value;
  const candidate = selectedUpgradeCandidate.value;
  upgradePreflight.value = null;
  const serial = ++upgradePreflightSerial;
  if (!installation || !candidate) return;
  upgradePreflightLoading.value = true;
  upgradeError.value = "";
  upgradeApplyFailure.value = null;
  try {
    const preflight = await adminApi.preflightMarketDeploymentSource({
      operation: "upgrade",
      instanceId: installation.instanceId,
      source: candidate.source,
      id: installation.id,
      version: candidate.version,
    });
    if (serial === upgradePreflightSerial) upgradePreflight.value = preflight;
  } catch (error) {
    if (serial === upgradePreflightSerial) upgradeError.value = errorMessage(error);
  } finally {
    if (serial === upgradePreflightSerial) upgradePreflightLoading.value = false;
  }
}

async function confirmOnlineUpgrade(): Promise<void> {
  const installation = upgradeInstallation.value;
  const candidate = selectedUpgradeCandidate.value;
  const preflight = upgradePreflight.value;
  if (!installation || !candidate || !preflight || upgradeApplyBlocked.value) return;
  upgradeApplying.value = true;
  upgradeError.value = "";
  upgradeApplyFailure.value = null;
  try {
    const applied = await adminApi.applyMarketDeploymentSource({
      operation: "upgrade",
      instanceId: installation.instanceId,
      source: candidate.source,
      artifact: preflight.artifact,
      coordinates: preflight.coordinates,
    });
    const restart = applied.completed.some(receipt => receipt.restartRequired);
    captureApplyGuidance(applied.completed, "upgrade");
    ElMessage.success(t(restart ? "superAdmin.market.upgradeSuccessRestart" : "superAdmin.market.upgradeSuccess"));
    upgradeVisible.value = false;
    await refreshAfterMutation();
  } catch (error) {
    upgradeApplyFailure.value = captureApplyFailure(error, "upgrade");
    upgradeError.value = errorMessage(error);
  } finally {
    upgradeApplying.value = false;
  }
}

async function openUninstallDialog(installation: MarketInstallation): Promise<void> {
  const serial = ++uninstallRequestSerial;
  uninstallVisible.value = true;
  uninstallInstallation.value = installation;
  uninstallIssues.value = [];
  uninstallImpacts.value = [];
  uninstallError.value = "";
  uninstallApplyFailure.value = null;
  uninstallReady.value = false;
  uninstallLoading.value = true;
  try {
    const preflight = await adminApi.preflightMarketDeploymentUninstall(installation.instanceId);
    if (serial !== uninstallRequestSerial) return;
    uninstallIssues.value = preflight.issues;
    uninstallImpacts.value = preflight.impacts;
    uninstallReady.value = true;
  } catch (error) {
    if (serial === uninstallRequestSerial) uninstallError.value = errorMessage(error);
  } finally {
    if (serial === uninstallRequestSerial) uninstallLoading.value = false;
  }
}

async function confirmUninstall(): Promise<void> {
  const installation = uninstallInstallation.value;
  if (!installation || uninstallIssues.value.length) return;
  uninstallApplying.value = true;
  uninstallError.value = "";
  uninstallApplyFailure.value = null;
  try {
    const receipt = await adminApi.uninstallMarketDeploymentInstallation(installation.instanceId);
    captureUninstallGuidance(receipt, installation);
    ElMessage.success(t(receipt.restartRequired ? "superAdmin.market.uninstallSuccessRestart" : "superAdmin.market.uninstallSuccess"));
    uninstallVisible.value = false;
    await refreshAfterMutation();
  } catch (error) {
    const recheck = uninstallRecheckDetails(error);
    if (recheck) {
      uninstallIssues.value = recheck.issues;
      uninstallImpacts.value = recheck.impacts;
      uninstallReady.value = true;
    }
    uninstallApplyFailure.value = captureApplyFailure(error);
    uninstallError.value = errorMessage(error);
  } finally {
    uninstallApplying.value = false;
  }
}

function coordinateKey(coordinate: MarketCatalogCoordinate): string {
  return `${coordinate.source}|${coordinate.id}|${coordinate.version}`;
}

function adoptAssetKey(asset: MarketAdoptableAsset): string {
  return `${asset.kind}:${asset.assetId}`;
}

function resetAdoptVerification(): void {
  invalidateAdoptFlow();
  adoptError.value = "";
}

async function openAdoptDialog(): Promise<void> {
  const serial = ++adoptDialogSerial;
  adoptVisible.value = true;
  adoptAssets.value = [];
  adoptCatalogCoordinates.value = [];
  adoptKindFilter.value = "all";
  adoptSelectedAssetKey.value = "";
  adoptVerification.value = "source";
  adoptCoordinateKey.value = "";
  adoptFile.value = null;
  resetAdoptVerification();
  adoptLoading.value = true;
  try {
    const [adoptable, catalog] = await Promise.all([
      adminApi.getMarketDeploymentAdoptable(),
      adminApi.getMarketDeploymentCatalog(),
    ]);
    if (serial !== adoptDialogSerial) return;
    adoptAssets.value = adoptable.assets.filter(asset => isAdoptableDeploymentKind(asset.kind));
    const entries = catalog.items.filter(item => isAdoptableDeploymentKind(item.kind));
    const versioned = await Promise.all(entries.map(async item => {
      try {
        const answer = await adminApi.getMarketDeploymentCatalogVersions(item.source, item.id);
        return answer.versions.map(release => ({
          source: item.source as MarketSource,
          kind: item.kind,
          id: item.id,
          version: release.version,
          title: release.title,
          archived: release.archived === true,
        }));
      } catch {
        return [{
          source: item.source as MarketSource,
          kind: item.kind,
          id: item.id,
          version: item.version,
          title: item.title,
          archived: item.archived,
        }];
      }
    }));
    if (serial !== adoptDialogSerial) return;
    adoptCatalogCoordinates.value = versioned.flat();
  } catch (error) {
    if (serial === adoptDialogSerial) adoptError.value = errorMessage(error);
  } finally {
    if (serial === adoptDialogSerial) adoptLoading.value = false;
  }
}

function isAdoptableDeploymentKind(kind: MarketKind): kind is AdoptableDeploymentKind {
  return kind === "component-package" || kind === "identity-plugin" || kind === "data-adapter";
}

function selectAdoptAsset(asset: MarketAdoptableAsset | undefined): void {
  adoptSelectedAssetKey.value = asset ? adoptAssetKey(asset) : "";
  adoptCoordinateKey.value = "";
  resetAdoptVerification();
}

function changeAdoptKindFilter(): void {
  const selected = selectedAdoptAsset.value;
  if (selected && (adoptKindFilter.value === "all" || selected.kind === adoptKindFilter.value)) return;
  adoptSelectedAssetKey.value = "";
  adoptCoordinateKey.value = "";
  resetAdoptVerification();
}

function pickAdoptFile(): void {
  adoptFileInput.value?.click();
}

function onAdoptFilePicked(event: Event): void {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  input.value = "";
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".zip")) {
    adoptFile.value = null;
    resetAdoptVerification();
    adoptError.value = t("superAdmin.market.onlyZipFiles");
    return;
  }
  adoptFile.value = file;
  resetAdoptVerification();
}

function currentAdoptRequest(): MarketAdoptRequest | null {
  const asset = selectedAdoptAsset.value;
  if (!asset) return null;
  if (adoptVerification.value === "file") {
    return adoptFile.value ? { kind: asset.kind, assetId: asset.assetId } : null;
  }
  const option = adoptCoordinateOptions.value.find(item => item.key === adoptCoordinateKey.value);
  return option ? { kind: asset.kind, assetId: asset.assetId, source: option.coordinate } : null;
}

async function preflightAdopt(): Promise<void> {
  const request = currentAdoptRequest();
  if (!request) return;
  invalidateAdoptFlow();
  const serial = adoptFlowSerial;
  adoptBusy.value = "preflight";
  adoptError.value = "";
  try {
    const preflight = await adminApi.preflightMarketDeploymentAdopt(
      request,
      adoptVerification.value === "file" ? adoptFile.value ?? undefined : undefined,
    );
    if (serial === adoptFlowSerial) adoptPreflight.value = preflight;
  } catch (error) {
    if (serial === adoptFlowSerial) adoptError.value = errorMessage(error);
  } finally {
    if (serial === adoptFlowSerial && adoptBusy.value === "preflight") adoptBusy.value = "";
  }
}

async function confirmAdopt(): Promise<void> {
  const request = currentAdoptRequest();
  if (!request || !adoptPreflight.value?.ok) return;
  adoptBusy.value = "apply";
  try {
    await adminApi.applyMarketDeploymentAdopt(
      request,
      adoptVerification.value === "file" ? adoptFile.value ?? undefined : undefined,
    );
    ElMessage.success(t("superAdmin.market.adoptSuccess"));
    adoptVisible.value = false;
    await refreshAfterMutation();
  } catch (error) {
    adoptError.value = errorMessage(error);
  } finally {
    if (adoptBusy.value === "apply") adoptBusy.value = "";
  }
}

function formatList(values: readonly string[]): string {
  return values.length ? values.join(", ") : "—";
}

function localeList(values: readonly string[]): string {
  return new Intl.ListFormat(locale.value, { type: "conjunction" }).format(values);
}
</script>

<template>
  <section class="admin-card super-admin-market" data-test="super-admin-market">
    <div v-if="guidanceNotices.length" class="market-guidance-list" data-test="post-install-guidance">
      <el-alert
        v-for="notice in guidanceNotices"
        :key="notice.key"
        class="market-guidance-alert"
        type="warning"
        show-icon
        closable
        @close="dismissGuidanceNotice(notice.key)"
      >
        <template #title>{{ guidanceNoticeTitle(notice) }}</template>
        <div class="guidance-body">
          <div class="guidance-package">
            <strong>{{ guidanceOperationLabel(notice.operation) }}</strong>
            <span>{{ notice.name }} {{ notice.version }}</span>
          </div>
          <dl class="guidance-facts">
            <div v-if="notice.guidance?.restartService">
              <dt>{{ t("superAdmin.market.guidanceRestartService") }}</dt>
              <dd>{{ notice.guidance.restartService }}</dd>
            </div>
            <div v-if="notice.guidance?.configFile">
              <dt>{{ t("superAdmin.market.guidanceConfigFile") }}</dt>
              <dd class="mono-value">{{ notice.guidance.configFile }}</dd>
            </div>
            <div v-if="notice.guidance?.settingsPath">
              <dt>{{ t("superAdmin.market.guidanceSettingsPath") }}</dt>
              <dd>{{ notice.guidance.settingsPath }}</dd>
            </div>
          </dl>
          <p v-if="notice.guidance?.restartHint" class="guidance-note">{{ notice.guidance.restartHint }}</p>
          <div v-if="notice.guidance?.envVars?.length" class="guidance-env">
            <span>{{ t("superAdmin.market.guidanceEnvVars") }}</span>
            <el-tag v-for="name in notice.guidance.envVars" :key="name" size="small" effect="plain">{{ name }}</el-tag>
          </div>
          <section v-if="notice.guidance?.steps?.length" class="guidance-steps">
            <h4>{{ t("superAdmin.market.guidanceSteps") }}</h4>
            <ol>
              <li v-for="(step, index) in notice.guidance.steps" :key="`${notice.key}-step-${index}`">{{ step }}</li>
            </ol>
          </section>
          <section v-if="notice.guidance?.configSnippet" class="guidance-config">
            <div class="guidance-config-head">
              <strong>{{ t("superAdmin.market.guidanceExampleConfig") }}</strong>
              <el-button
                link
                type="primary"
                size="small"
                :icon="Copy"
                :aria-label="t('superAdmin.market.guidanceCopyConfig')"
                @click="copyGuidanceSnippet(notice.guidance?.configSnippet)"
              >
                {{ t("superAdmin.market.guidanceCopyConfig") }}
              </el-button>
            </div>
            <details>
              <summary>{{ t("superAdmin.market.guidanceShowExample") }}</summary>
              <pre>{{ notice.guidance.configSnippet }}</pre>
            </details>
          </section>
          <RouterLink
            v-if="isSuperAdminVerifyPath(notice.guidance?.verifyPath)"
            class="guidance-verify-link"
            :to="notice.guidance?.verifyPath ?? ''"
          >
            {{ t("superAdmin.market.guidanceVerify") }}
          </RouterLink>
          <span v-else-if="notice.guidance?.verifyPath" class="guidance-verify-text">
            {{ t("superAdmin.market.guidanceVerifyManual", { path: notice.guidance.verifyPath }) }}
          </span>
        </div>
      </el-alert>
    </div>
    <el-tabs v-model="activeView" class="market-tabs">
      <el-tab-pane :label="t('superAdmin.market.installable')" name="installable">
        <div class="market-toolbar">
          <el-select
            v-if="showSourceFilter"
            v-model="catalogFilters.source"
            class="market-filter market-source-filter"
            :aria-label="t('superAdmin.market.source')"
          >
            <el-option :label="t('superAdmin.market.allSources')" value="all" />
            <el-option :label="t('superAdmin.market.sourcePublic')" value="public" />
            <el-option :label="t('superAdmin.market.sourcePrivate')" value="private" />
          </el-select>
          <el-select
            v-model="catalogFilters.kind"
            class="market-filter market-kind-filter"
            :aria-label="t('superAdmin.market.kind')"
          >
            <el-option :label="t('superAdmin.market.allKinds')" value="all" />
            <el-option v-for="kind in deploymentKinds" :key="kind" :label="kindLabel(kind)" :value="kind" />
          </el-select>
          <el-input
            v-model="catalogFilters.search"
            class="search-input market-search"
            clearable
            :placeholder="t('superAdmin.market.searchPlaceholder')"
          />
        </div>
        <el-alert
          v-if="diagnosticsLine"
          class="market-diagnostic"
          type="warning"
          show-icon
          :closable="false"
          :title="diagnosticsLine"
        />
        <el-table
          v-loading="catalogLoading"
          :data="catalogItems"
          class="admin-table market-catalog-table"
          :empty-text="t('superAdmin.market.catalogEmpty')"
          @row-click="openCatalogEntry"
        >
          <el-table-column :label="t('superAdmin.market.package')" min-width="280">
            <template #default="{ row }">
              <div class="market-package-cell">
                <strong>{{ row.title }}</strong>
                <CopyableId :value="row.id" @click.stop />
                <span v-if="row.description" class="cell-subtitle">{{ row.description }}</span>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.kind')" width="170">
            <template #default="{ row }">{{ kindLabel(row.kind) }}</template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.source')" width="105">
            <template #default="{ row }">{{ sourceLabel(row.source) }}</template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.version')" width="110">
            <template #default="{ row }">{{ row.version }}</template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.platformRange')" width="135">
            <template #default="{ row }"><span class="mono-value">{{ row.platformRange }}</span></template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.compatibility')" width="125">
            <template #default="{ row }">
              <el-tag size="small" :type="compatibleTagType(row.compatible)" effect="plain">
                {{ compatibleLabel(row.compatible) }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.installed')" width="110">
            <template #default="{ row }">
              <span v-if="row.installedCount">{{ row.installedVersion || row.installedCount }}</span>
              <span v-else class="cell-placeholder">—</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('common.operation')" width="105" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click.stop="openCatalogEntry(row)">
                {{ t("common.detail") }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane :label="t('superAdmin.market.installedTab')" name="installed">
        <el-alert
          v-if="pluginRuntime && pluginRuntime.readable === false"
          class="market-runtime-alert"
          data-test="runtime-unreadable"
          type="error"
          show-icon
          :closable="false"
          :title="t('superAdmin.market.runtimeUnreadableTitle')"
          :description="pluginRuntime.error || t('superAdmin.market.runtimeUnreadableFallback')"
        />
        <div v-if="pendingRemovalFacts.length" class="pending-remove-list" data-test="pending-remove-list">
          <el-alert
            v-for="fact in pendingRemovalFacts"
            :key="`pending-remove-${runtimeFactKey(fact)}`"
            class="market-runtime-alert"
            type="warning"
            show-icon
            :closable="false"
            :title="t('superAdmin.market.pendingRemoveTitle', { name: fact.pluginId })"
          >
            <div class="pending-remove-body">
              <div class="runtime-status-line">
                <el-tag size="small" :type="runtimeStatusTagType(fact.runtimeStatus)" effect="plain">
                  {{ runtimeStatusLabel(fact.runtimeStatus) }}
                </el-tag>
                <el-tag v-if="fact.pendingStatus" size="small" :type="pendingStatusTagType(fact.pendingStatus)" effect="plain">
                  {{ pendingStatusLabel(fact.pendingStatus) }}
                </el-tag>
              </div>
              <span>{{ kindLabel(fact.kind) }}</span>
              <span v-if="fact.diskVersion || fact.loadedVersion">{{ t('superAdmin.market.version') }} {{ fact.diskVersion || fact.loadedVersion }}</span>
              <span v-if="fact.jarName" class="mono-value">{{ fact.jarName }}</span>
              <span
                v-if="fact.failureReason"
                :class="fact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
                :data-test="fact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
              >{{ fact.failureReason }}</span>
              <span>{{ t('superAdmin.market.pendingRemoveHint', { service: 'data-engine' }) }}</span>
            </div>
          </el-alert>
        </div>
        <el-table
          v-loading="installationsLoading"
          :data="installationRows"
          class="admin-table market-installations-table"
          :empty-text="t('superAdmin.market.installationsEmpty')"
        >
          <el-table-column :label="t('superAdmin.market.package')" min-width="260">
            <template #default="{ row }">
              <div class="market-package-cell">
                <strong>{{ installationTitle(row.installation) }}</strong>
                <CopyableId :value="row.installation.id" @click.stop />
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.version')" width="105">
            <template #default="{ row }">{{ row.installation.version }}</template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.source')" width="105">
            <template #default="{ row }">{{ sourceLabel(row.installation.sourceLevel) }}</template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.acquisition')" width="110">
            <template #default="{ row }">{{ acquisitionLabel(row.installation.acquisition) }}</template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.scope')" width="110">
            <template #default>
              <el-tag size="small" effect="plain">{{ t("superAdmin.market.scopeDeployment") }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.platformRange')" width="135">
            <template #default="{ row }"><span class="mono-value">{{ row.installation.platformRange }}</span></template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.runtimeLoadedColumn')" min-width="270">
            <template #default="{ row }">
              <div v-if="row.runtimeFact" class="runtime-fact" :data-test="`runtime-fact-${runtimeFactKey(row.runtimeFact)}`">
                <div class="runtime-status-line">
                  <el-tag size="small" :type="runtimeStatusTagType(row.runtimeFact.runtimeStatus)" effect="plain">
                    {{ runtimeStatusLabel(row.runtimeFact.runtimeStatus) }}
                  </el-tag>
                  <span v-if="row.runtimeFact.loadedVersion" class="mono-value">{{ row.runtimeFact.loadedVersion }}</span>
                  <span v-else class="cell-placeholder">—</span>
                </div>
                <div
                  v-if="row.runtimeFact.failureReason"
                  :class="row.runtimeFact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
                  :data-test="row.runtimeFact.runtimeStatus === 'failed' ? 'runtime-failure' : 'runtime-diagnostic'"
                >
                  {{ row.runtimeFact.failureReason }}
                </div>
                <div class="runtime-meta">
                  <span v-if="row.runtimeFact.loadedMarketId" class="mono-value">
                    {{ t('superAdmin.market.runtimeLoadedMarketId', { id: row.runtimeFact.loadedMarketId }) }}
                  </span>
                  <span v-if="row.runtimeFact.jarName && !usesDiskPluginMetadata(row.runtimeFact)">{{ t('superAdmin.market.runtimeJar', { name: row.runtimeFact.jarName }) }}</span>
                  <span v-if="row.runtimeFact.loadedChecksum" class="mono-value">{{ t('superAdmin.market.runtimeChecksum', { checksum: row.runtimeFact.loadedChecksum }) }}</span>
                  <span v-if="(row.runtimeFact.declaredApiVersion || row.runtimeFact.expectedApiVersion) && !usesDiskPluginMetadata(row.runtimeFact)">
                    {{ t('superAdmin.market.runtimeApi', {
                      declared: row.runtimeFact.declaredApiVersion || '—',
                      expected: row.runtimeFact.expectedApiVersion || '—',
                    }) }}
                  </span>
                  <span v-if="row.runtimeFact.capabilities?.length">
                    {{ t('superAdmin.market.runtimeCapabilities', { values: localeList(row.runtimeFact.capabilities) }) }}
                  </span>
                  <span v-if="row.runtimeFact.adapterTypes?.length">
                    {{ t('superAdmin.market.runtimeAdapterTypes', { values: localeList(row.runtimeFact.adapterTypes) }) }}
                  </span>
                  <span v-if="row.runtimeFact.nativeStatus">
                    {{ t('superAdmin.market.runtimeNativeStatus', { status: row.runtimeFact.nativeStatus }) }}
                  </span>
                </div>
              </div>
              <div v-else-if="runtimeUnreadableForInstallation(row.installation)" class="runtime-fact">
                <div class="runtime-status-line">
                  <el-tag size="small" :type="runtimeStatusTagType('unavailable')" effect="plain">
                    {{ runtimeStatusLabel('unavailable') }}
                  </el-tag>
                </div>
              </div>
              <span v-else class="cell-placeholder">—</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.pendingChangesColumn')" min-width="220">
            <template #default="{ row }">
              <div v-if="row.runtimeFact" class="pending-fact" :data-test="`pending-fact-${runtimeFactKey(row.runtimeFact)}`">
                <div class="pending-status-line">
                  <el-tag size="small" :type="pendingStatusTagType(row.runtimeFact.pendingStatus)" effect="plain">
                    {{ pendingStatusLabel(row.runtimeFact.pendingStatus) }}
                  </el-tag>
                </div>
                <span v-if="row.runtimeFact.diskMarketId" class="mono-value">
                  {{ t('superAdmin.market.pendingDiskMarketId', { id: row.runtimeFact.diskMarketId }) }}
                </span>
                <span v-if="row.runtimeFact.pendingStatus !== 'active' && row.runtimeFact.diskVersion" class="cell-subtitle">
                  {{ t('superAdmin.market.pendingDiskVersion', { version: row.runtimeFact.diskVersion }) }}
                </span>
                <span v-if="row.runtimeFact.pendingStatus !== 'active' && row.runtimeFact.diskChecksum" class="mono-value">
                  {{ t('superAdmin.market.pendingDiskChecksum', { checksum: row.runtimeFact.diskChecksum }) }}
                </span>
                <span v-if="row.runtimeFact.pendingStatus !== 'active' && usesDiskPluginMetadata(row.runtimeFact) && row.runtimeFact.jarName">
                  {{ t('superAdmin.market.runtimeJar', { name: row.runtimeFact.jarName }) }}
                </span>
                <span v-if="row.runtimeFact.pendingStatus !== 'active' && usesDiskPluginMetadata(row.runtimeFact) && (row.runtimeFact.declaredApiVersion || row.runtimeFact.expectedApiVersion)">
                  {{ t('superAdmin.market.runtimeApi', {
                    declared: row.runtimeFact.declaredApiVersion || '—',
                    expected: row.runtimeFact.expectedApiVersion || '—',
                  }) }}
                </span>
                <span v-if="showPendingRestart(row.runtimeFact)" class="pending-restart">
                  {{ t('superAdmin.market.restartRequiredForService', { service: 'data-engine' }) }}
                </span>
              </div>
              <div v-else-if="runtimeUnreadableForInstallation(row.installation)" class="pending-fact">
                <div class="pending-status-line">
                  <el-tag size="small" :type="pendingStatusTagType(null)" effect="plain">
                    {{ pendingStatusLabel(null) }}
                  </el-tag>
                </div>
              </div>
              <span v-else class="cell-placeholder">—</span>
            </template>
          </el-table-column>
          <el-table-column :label="t('superAdmin.market.products')" min-width="210">
            <template #default="{ row }">
              <div class="product-tags">
                <el-tag v-for="product in row.installation.products" :key="`${product.kind}:${product.id}`" size="small" effect="plain">
                  {{ productLabel(product) }}
                </el-tag>
              </div>
            </template>
          </el-table-column>
          <el-table-column :label="t('common.operation')" width="260" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" :disabled="!marketCanChange" @click="openUpgradeDialog(row.installation)">
                {{ t("superAdmin.market.upgradeOnline") }}
              </el-button>
              <el-button link type="primary" :disabled="!marketCanChange" @click="openFileDialog('upgrade', row.installation)">
                {{ t("superAdmin.market.upgradeFromFile") }}
              </el-button>
              <el-button link type="danger" :disabled="!marketCanChange" @click="openUninstallDialog(row.installation)">
                {{ t("superAdmin.market.uninstall") }}
              </el-button>
            </template>
          </el-table-column>
        </el-table>
      </el-tab-pane>
    </el-tabs>
  </section>

  <el-drawer
    v-model="detail.visible"
    size="720px"
    class="market-detail-drawer"
    :title="detail.entry?.release.title || t('superAdmin.market.packageDetails')"
  >
    <div v-loading="detail.loading" class="market-detail-body">
      <el-alert v-if="detail.error" type="error" show-icon :closable="false" :title="detail.error" />
      <template v-if="detail.entry">
        <section class="market-detail-head">
          <div>
            <h3>{{ detail.entry.release.title }}</h3>
            <CopyableId :value="detail.entry.entry.id" />
          </div>
          <el-tag size="small" :type="compatibleTagType(detail.entry.compatible)" effect="plain">
            {{ compatibleLabel(detail.entry.compatible) }}
          </el-tag>
        </section>
        <p v-if="detail.entry.release.description" class="market-description">{{ detail.entry.release.description }}</p>

        <el-form label-position="top" class="market-detail-form">
          <el-form-item :label="t('superAdmin.market.version')">
            <el-select
              :model-value="detail.selectedVersion"
              class="market-version-select"
              :disabled="detail.loading || detail.installApplying"
              @update:model-value="changeDetailVersion"
            >
              <el-option
                v-for="version in detail.versions"
                :key="version.version"
                :label="detailVersionLabel(version)"
                :value="version.version"
              />
            </el-select>
          </el-form-item>
        </el-form>

        <dl class="market-facts">
          <div><dt>{{ t("superAdmin.market.kind") }}</dt><dd>{{ kindLabel(detail.entry.entry.kind) }}</dd></div>
          <div><dt>{{ t("superAdmin.market.source") }}</dt><dd>{{ sourceLabel(detail.entry.source) }}</dd></div>
          <div><dt>{{ t("superAdmin.market.platformRange") }}</dt><dd class="mono-value">{{ detail.entry.release.platformRange }}</dd></div>
          <div><dt>{{ t("superAdmin.market.provides") }}</dt><dd>{{ formatList(detail.entry.release.provides) }}</dd></div>
          <div><dt>{{ t("superAdmin.market.installed") }}</dt><dd>{{ detail.entry.installedCount ? (detail.entry.installedVersion || detail.entry.installedCount) : "—" }}</dd></div>
        </dl>

        <el-alert
          v-if="!detail.entry.installSupported"
          class="market-detail-alert"
          type="info"
          show-icon
          :closable="false"
          :title="detail.entry.installUnavailableReason || t('superAdmin.market.installUnsupported')"
        />

        <div class="market-detail-actions">
          <el-button
            v-if="detail.entry.installSupported"
            type="primary"
            :disabled="!marketCanChange || detail.installApplying"
            @click="toggleSourceInstall"
          >
            {{ detail.installOpen ? t("common.collapse") : t("superAdmin.market.install") }}
          </el-button>
          <el-button
            :loading="detail.downloading"
            :disabled="!platformCoreVersion"
            @click="downloadOfflineBundle"
          >
            {{ t("superAdmin.market.downloadOfflineBundle") }}
          </el-button>
        </div>

        <section v-if="detail.installOpen" class="market-action-panel" data-test="source-install-panel">
          <h4>{{ t("superAdmin.market.installPreflight") }}</h4>
          <el-alert v-if="detail.installError" type="error" show-icon :closable="false" :title="detail.installError" />
          <MarketApplyFailureAlert
            v-if="detail.installFailure"
            :completed="detail.installFailure.completed"
            :failed="detail.installFailure.failed"
            :owner-applied="detail.installFailure.ownerApplied"
          />
          <MarketPreflightPanel :steps="detail.installPreflight?.plan ?? null" :loading="detail.installLoading" />
          <div class="dialog-footer inline-footer">
            <el-button @click="detail.installOpen = false">{{ t("common.cancel") }}</el-button>
            <el-button
              type="primary"
              :loading="detail.installApplying"
              :disabled="!detail.installPreflight || sourceInstallBlocked"
              @click="confirmSourceInstall"
            >
              {{ t("superAdmin.market.confirmInstall") }}
            </el-button>
          </div>
        </section>
      </template>
    </div>
  </el-drawer>

  <el-dialog v-model="fileDialogVisible" :title="fileDialogTitle" width="760px" class="admin-dialog market-file-dialog">
    <div class="file-picker-row">
      <input ref="fileInput" type="file" multiple accept=".zip,application/zip" class="visually-hidden" @change="onFilesPicked">
      <el-button type="primary" plain :disabled="fileBusy === 'inspect' || fileBusy === 'apply'" @click="pickFiles">
        {{ t("superAdmin.market.chooseFiles") }}
      </el-button>
      <span class="cell-subtitle">{{ t("superAdmin.market.fileLimitHint") }}</span>
    </div>
    <div v-if="fileMode === 'upgrade' && fileTarget" class="file-target-note">
      {{ t("superAdmin.market.upgradeTarget", { name: installationTitle(fileTarget), version: fileTarget.version }) }}
    </div>
    <div v-if="selectedFiles.length" class="selected-files">
      <el-tag v-for="file in selectedFiles" :key="`${file.name}:${file.size}`" size="small" effect="plain">{{ file.name }}</el-tag>
    </div>
    <el-alert v-if="fileError" class="market-dialog-alert" type="error" show-icon :closable="false" :title="fileError" />
    <MarketApplyFailureAlert
      v-if="fileApplyFailure"
      class="market-dialog-alert"
      :completed="fileApplyFailure.completed"
      :failed="fileApplyFailure.failed"
      :owner-applied="fileApplyFailure.ownerApplied"
    />

    <template v-if="fileInspection">
      <el-form label-position="top" class="market-dialog-form">
        <el-form-item :label="t('superAdmin.market.rootPackage')">
          <el-select
            v-model="fileRootKey"
            class="full-width"
            :disabled="fileBusy === 'inspect' || fileBusy === 'apply'"
            :placeholder="t('superAdmin.market.selectRootPackage')"
            @change="onFileRootChanged"
          >
            <el-option
              v-for="pack in fileRootOptions"
              :key="packageKey(pack)"
              :label="`${pack.title} ${pack.version}`"
              :value="packageKey(pack)"
            />
          </el-select>
        </el-form-item>
      </el-form>
      <el-alert
        v-if="!fileRootOptions.length"
        type="warning"
        show-icon
        :closable="false"
        :title="t('superAdmin.market.noMatchingUpgradePackage')"
      />
    </template>

    <MarketPreflightPanel :steps="filePreflight" :loading="fileBusy === 'inspect' || fileBusy === 'preflight'" />

    <template #footer>
      <div class="dialog-footer">
        <el-button @click="fileDialogVisible = false">{{ t("common.cancel") }}</el-button>
        <el-button
          type="primary"
          :loading="fileBusy === 'apply'"
          :disabled="!fileCanConfirm"
          @click="confirmFileApply"
        >
          {{ fileMode === "upgrade" ? t("superAdmin.market.confirmUpgrade") : t("superAdmin.market.confirmInstall") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog v-model="upgradeVisible" :title="t('superAdmin.market.upgradeOnline')" width="760px" class="admin-dialog market-upgrade-dialog">
    <div v-loading="upgradeLoading">
      <template v-if="upgradeInstallation">
        <div class="file-target-note">
          {{ t("superAdmin.market.currentVersion", { name: installationTitle(upgradeInstallation), version: upgradeInstallation.version }) }}
        </div>
        <el-alert
          v-if="upgradeCandidates?.sourceErrors.length"
          class="market-dialog-alert"
          type="warning"
          show-icon
          :closable="false"
          :title="upgradeCandidates.sourceErrors.join(' · ')"
        />
        <el-alert v-if="upgradeError" class="market-dialog-alert" type="error" show-icon :closable="false" :title="upgradeError" />
        <MarketApplyFailureAlert
          v-if="upgradeApplyFailure"
          class="market-dialog-alert"
          :completed="upgradeApplyFailure.completed"
          :failed="upgradeApplyFailure.failed"
          :owner-applied="upgradeApplyFailure.ownerApplied"
        />
        <el-empty v-if="upgradeCandidates && !upgradeCandidates.candidates.length" :description="t('superAdmin.market.noUpgradeCandidates')" />
        <el-form v-if="upgradeCandidates?.candidates.length" label-position="top" class="market-dialog-form">
          <el-form-item :label="t('superAdmin.market.targetVersion')">
            <el-select v-model="selectedUpgradeKey" class="full-width" @change="runUpgradePreflight">
              <el-option
                v-for="candidate in upgradeCandidates.candidates"
                :key="upgradeCandidateKey(candidate)"
                :label="`${candidate.version} · ${sourceLabel(candidate.source)} · ${compatibleLabel(candidate.compatible)}`"
                :value="upgradeCandidateKey(candidate)"
              />
            </el-select>
          </el-form-item>
        </el-form>
        <MarketPreflightPanel :steps="upgradePreflight?.plan ?? null" :loading="upgradePreflightLoading" />
      </template>
    </div>
    <template #footer>
      <div class="dialog-footer">
        <el-button @click="upgradeVisible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="upgradeApplying" :disabled="!upgradeCanConfirm" @click="confirmOnlineUpgrade">
          {{ t("superAdmin.market.confirmUpgrade") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog v-model="uninstallVisible" :title="t('superAdmin.market.uninstallTitle')" width="720px" class="admin-dialog market-uninstall-dialog">
    <div v-loading="uninstallLoading">
      <template v-if="uninstallInstallation">
        <el-alert
          type="warning"
          show-icon
          :closable="false"
          :title="t('superAdmin.market.uninstallWarning', { name: installationTitle(uninstallInstallation), version: uninstallInstallation.version })"
        />
        <el-alert v-if="uninstallError" class="market-dialog-alert" type="error" show-icon :closable="false" :title="uninstallError" />
        <MarketApplyFailureAlert
          v-if="uninstallApplyFailure"
          class="market-dialog-alert"
          :completed="uninstallApplyFailure.completed"
          :failed="uninstallApplyFailure.failed"
          :owner-applied="uninstallApplyFailure.ownerApplied"
        />
        <section v-if="uninstallIssues.length" class="uninstall-section">
          <h4>{{ t("superAdmin.market.blockingIssues") }}</h4>
          <el-alert
            v-for="(issue, index) in uninstallIssues"
            :key="`uninstall-issue-${index}`"
            class="preflight-alert"
            type="error"
            show-icon
            :closable="false"
          >
            <template #title>{{ issue.message }}</template>
            <p v-if="issueReference(issue)" class="preflight-note">{{ issueReference(issue) }}</p>
            <p v-if="issue.resolution" class="preflight-note">{{ issue.resolution }}</p>
          </el-alert>
        </section>
        <section v-if="uninstallImpacts.length" class="uninstall-section">
          <h4>{{ t("superAdmin.market.impacts") }}</h4>
          <el-alert
            v-for="(impact, index) in uninstallImpacts"
            :key="`uninstall-impact-${index}`"
            class="preflight-alert"
            type="warning"
            show-icon
            :closable="false"
          >
            <template #title>{{ impact.message }}</template>
            <p v-if="issueReference(impact)" class="preflight-note">{{ issueReference(impact) }}</p>
            <p v-if="impact.resolution" class="preflight-note">{{ impact.resolution }}</p>
          </el-alert>
        </section>
      </template>
    </div>
    <template #footer>
      <div class="dialog-footer">
        <el-button @click="uninstallVisible = false">{{ t("common.cancel") }}</el-button>
        <el-button
          type="danger"
          :loading="uninstallApplying"
          :disabled="!uninstallReady || uninstallLoading || uninstallIssues.length > 0"
          @click="confirmUninstall"
        >
          {{ t("superAdmin.market.confirmUninstall") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog v-model="adoptVisible" :title="t('superAdmin.market.adoptLocalPackages')" width="1020px" class="admin-dialog market-adopt-dialog">
    <div v-loading="adoptLoading">
      <el-alert v-if="adoptError" class="market-dialog-alert" type="error" show-icon :closable="false" :title="adoptError" />
      <div class="adopt-toolbar">
        <el-select v-model="adoptKindFilter" class="adopt-kind-filter" :aria-label="t('superAdmin.market.kind')" @change="changeAdoptKindFilter">
          <el-option :label="t('superAdmin.market.allKinds')" value="all" />
          <el-option v-for="kind in adoptableDeploymentKinds" :key="kind" :label="kindLabel(kind)" :value="kind" />
        </el-select>
      </div>
      <el-table
        :data="filteredAdoptAssets"
        highlight-current-row
        class="admin-table adopt-asset-table"
        :empty-text="t('superAdmin.market.adoptableEmpty')"
        @current-change="selectAdoptAsset"
      >
        <el-table-column :label="t('superAdmin.market.localAsset')" min-width="230">
          <template #default="{ row }">
            <div class="market-package-cell">
              <strong>{{ row.label }}</strong>
              <CopyableId :value="row.assetId" @click.stop />
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('superAdmin.market.kind')" width="145">
          <template #default="{ row }">{{ kindLabel(row.kind) }}</template>
        </el-table-column>
        <el-table-column :label="t('superAdmin.market.version')" width="110">
          <template #default="{ row }">{{ row.version || "—" }}</template>
        </el-table-column>
        <el-table-column :label="t('superAdmin.market.members')" min-width="150">
          <template #default="{ row }">{{ row.members?.length ? localeList(row.members) : "—" }}</template>
        </el-table-column>
        <el-table-column :label="t('superAdmin.market.pluginDiagnostics')" min-width="250">
          <template #default="{ row }">
            <div v-if="row.marketId || row.jarName || row.declaredApiVersion || row.expectedApiVersion || row.spiCompatible !== undefined" class="adopt-diagnostics">
              <span v-if="row.marketId">
                {{ t('superAdmin.market.adoptDiagnosticMarketId') }} <span class="mono-value">{{ row.marketId }}</span>
              </span>
              <span v-if="row.jarName">
                {{ t('superAdmin.market.adoptDiagnosticJar') }} <span class="mono-value">{{ row.jarName }}</span>
              </span>
              <span v-if="row.declaredApiVersion || row.expectedApiVersion">
                {{ t('superAdmin.market.adoptDiagnosticApi', {
                  declared: row.declaredApiVersion || '—',
                  expected: row.expectedApiVersion || '—',
                }) }}
              </span>
              <span v-if="row.spiCompatible !== undefined">
                <el-tag size="small" :type="row.spiCompatible ? 'success' : 'danger'" effect="plain">
                  {{ spiCompatibilityLabel(row.spiCompatible) }}
                </el-tag>
              </span>
            </div>
            <span v-else class="cell-placeholder">—</span>
          </template>
        </el-table-column>
      </el-table>

      <template v-if="selectedAdoptAsset">
        <el-form label-position="top" class="market-dialog-form adopt-form">
          <el-form-item :label="t('superAdmin.market.verificationMethod')">
            <el-radio-group v-model="adoptVerification" @change="resetAdoptVerification">
              <el-radio-button value="source">{{ t("superAdmin.market.verifyFromCatalog") }}</el-radio-button>
              <el-radio-button value="file">{{ t("superAdmin.market.verifyFromFile") }}</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="adoptVerification === 'source'" :label="t('superAdmin.market.catalogEntry')">
            <el-select
              v-model="adoptCoordinateKey"
              class="full-width"
              filterable
              :placeholder="t('superAdmin.market.selectCatalogEntry')"
              @change="resetAdoptVerification"
            >
              <el-option
                v-for="option in adoptCoordinateOptions"
                :key="option.key"
                :label="option.label"
                :value="option.key"
              />
            </el-select>
          </el-form-item>
          <el-form-item v-else :label="t('superAdmin.market.marketZip')">
            <div class="file-picker-row">
              <input ref="adoptFileInput" type="file" accept=".zip,application/zip" class="visually-hidden" @change="onAdoptFilePicked">
              <el-button plain @click="pickAdoptFile">{{ t("superAdmin.market.chooseFile") }}</el-button>
              <span v-if="adoptFile" class="cell-subtitle">{{ adoptFile.name }}</span>
            </div>
          </el-form-item>
        </el-form>
        <div class="market-detail-actions">
          <el-button
            type="primary"
            plain
            :loading="adoptBusy === 'preflight'"
            :disabled="!currentAdoptRequest() || adoptBusy === 'apply'"
            @click="preflightAdopt"
          >
            {{ t("superAdmin.market.verifyAdoption") }}
          </el-button>
        </div>
      </template>

      <template v-if="adoptPreflight">
        <el-alert
          class="market-dialog-alert"
          :type="adoptPreflight.ok ? 'success' : 'error'"
          show-icon
          :closable="false"
          :title="adoptPreflight.ok ? t('superAdmin.market.adoptVerified') : t('superAdmin.market.adoptMismatch')"
        />
        <div v-if="adoptPreflight.artifact" class="adopt-artifact">
          <strong>{{ adoptPreflight.artifact.title }} {{ adoptPreflight.artifact.version }}</strong>
          <span class="mono-value">{{ adoptPreflight.artifact.id }}</span>
        </div>
        <section v-if="adoptPreflight.issues.length" class="uninstall-section">
          <h4>{{ t("superAdmin.market.blockingIssues") }}</h4>
          <el-alert
            v-for="(issue, index) in adoptPreflight.issues"
            :key="`adopt-issue-${index}`"
            class="preflight-alert"
            type="error"
            show-icon
            :closable="false"
            :title="issue.message"
          />
        </section>
        <section v-if="adoptPreflight.impacts.length" class="uninstall-section">
          <h4>{{ t("superAdmin.market.impacts") }}</h4>
          <el-alert
            v-for="(impact, index) in adoptPreflight.impacts"
            :key="`adopt-impact-${index}`"
            class="preflight-alert"
            type="warning"
            show-icon
            :closable="false"
            :title="impact.message"
          />
        </section>
      </template>
    </div>
    <template #footer>
      <div class="dialog-footer">
        <el-button @click="adoptVisible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="adoptBusy === 'apply'" :disabled="!adoptCanConfirm" @click="confirmAdopt">
          {{ t("superAdmin.market.confirmAdopt") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.super-admin-market {
  min-height: 420px;
}

.market-tabs :deep(.el-tabs__header) {
  margin-bottom: 14px;
}

.market-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 12px;
}

.market-filter {
  width: 190px;
}

.market-search {
  width: 280px;
  margin-left: auto;
}

.market-diagnostic {
  margin-bottom: 10px;
}

.market-diagnostic :deep(.el-alert__title) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.market-package-cell {
  display: grid;
  gap: 3px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  white-space: normal;
}

.market-package-cell > strong {
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.market-package-cell :deep(.copyable-id) {
  max-width: 100%;
  min-width: 0;
  white-space: normal;
}

.market-package-cell :deep(.copyable-id-value) {
  min-width: 0;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.market-package-cell .cell-subtitle {
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.cell-subtitle,
.cell-placeholder {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.mono-value {
  font-family: var(--el-font-family-monospace, ui-monospace, SFMono-Regular, Menlo, monospace);
  font-size: 12px;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
  max-width: 100%;
}

.market-guidance-list {
  display: grid;
  gap: 10px;
  margin-bottom: 12px;
}

.market-guidance-alert :deep(.el-alert__content) {
  flex: 1;
  min-width: 0;
}

.market-guidance-alert :deep(.el-alert__title) {
  display: block;
  padding-right: 28px;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.guidance-body {
  display: grid;
  gap: 10px;
  margin-top: 6px;
  color: var(--el-text-color-regular);
}

.guidance-package {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.guidance-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px 16px;
  margin: 0;
}

.guidance-facts dt {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.guidance-facts dd {
  margin: 2px 0 0;
  word-break: break-word;
}

.guidance-note {
  margin: 0;
  white-space: pre-wrap;
}

.guidance-env {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.guidance-steps h4 {
  margin: 0 0 4px;
  font-size: 13px;
}

.guidance-steps ol {
  margin: 0;
  padding-left: 20px;
}

.guidance-config {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 8px;
}

.guidance-config-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.guidance-config summary {
  cursor: pointer;
  color: var(--el-text-color-secondary);
}

.guidance-config pre {
  overflow-x: auto;
  margin: 8px 0 0;
  padding: 8px;
  border-radius: 6px;
  background: var(--el-fill-color-light);
  white-space: pre-wrap;
  word-break: break-word;
}

.guidance-verify-link {
  color: var(--el-color-primary);
  font-weight: 500;
  text-decoration: none;
}

.guidance-verify-link:hover {
  text-decoration: underline;
}

.guidance-verify-text {
  color: var(--el-text-color-secondary);
  overflow-wrap: anywhere;
}

.market-runtime-alert {
  margin-bottom: 10px;
}

.pending-remove-list {
  display: grid;
  gap: 8px;
}

.pending-remove-body {
  display: grid;
  gap: 3px;
  margin-top: 4px;
}

.runtime-fact,
.pending-fact {
  display: grid;
  gap: 5px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  white-space: normal;
}

.runtime-status-line,
.pending-status-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  max-width: 100%;
}

.runtime-fact > span,
.pending-fact > span,
.runtime-meta > span {
  min-width: 0;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.runtime-failure,
.runtime-diagnostic {
  font-size: 12px;
  line-height: 1.45;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
  max-width: 100%;
}

.runtime-failure {
  color: var(--el-color-danger);
}

.runtime-diagnostic {
  color: var(--el-color-warning);
}

.runtime-meta {
  display: grid;
  gap: 2px;
  min-width: 0;
  max-width: 100%;
  justify-items: start;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.45;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.pending-restart {
  color: var(--el-color-warning);
  font-size: 12px;
}

.adopt-toolbar {
  display: flex;
  justify-content: flex-end;
  margin-bottom: 10px;
}

.adopt-kind-filter {
  width: 210px;
}

.adopt-diagnostics {
  display: grid;
  gap: 3px;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.45;
  word-break: break-word;
}

.product-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
  min-width: 0;
  max-width: 100%;
  white-space: normal;
}

.product-tags :deep(.el-tag) {
  max-width: 100%;
  height: auto;
  min-height: 20px;
  padding-block: 2px;
  line-height: 1.4;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.product-tags :deep(.el-tag__content) {
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.market-catalog-table :deep(td.el-table__cell),
.market-installations-table :deep(td.el-table__cell) {
  height: auto;
}

.market-catalog-table :deep(td.el-table__cell .cell),
.market-installations-table :deep(td.el-table__cell .cell) {
  overflow: hidden;
  padding-block: 8px;
}

.super-admin-market :deep(.el-table th.el-table__cell.el-table-fixed-column--right) {
  background-color: var(--el-table-header-bg-color, var(--el-fill-color));
  z-index: 3;
}

.super-admin-market :deep(.el-table td.el-table__cell.el-table-fixed-column--right) {
  background-color: var(--el-bg-color);
  z-index: 3;
}

.super-admin-market :deep(.el-table .el-table__body tr:hover > td.el-table__cell.el-table-fixed-column--right) {
  background: linear-gradient(
    var(--ui-fill-tertiary, var(--el-fill-color-light)),
    var(--ui-fill-tertiary, var(--el-fill-color-light))
  ) var(--el-bg-color) !important;
}

.market-detail-body {
  display: grid;
  gap: 16px;
}

.market-detail-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.market-detail-head h3 {
  margin: 0 0 4px;
}

.market-description {
  margin: 0;
  color: var(--el-text-color-regular);
  line-height: 1.6;
  white-space: pre-wrap;
}

.market-detail-form {
  max-width: 320px;
}

.market-version-select,
.full-width {
  width: 100%;
}

.market-facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 18px;
  margin: 0;
}

.market-facts div {
  min-width: 0;
}

.market-facts dt {
  color: var(--el-text-color-secondary);
  font-size: 12px;
}

.market-facts dd {
  margin: 2px 0 0;
  word-break: break-word;
}

.market-detail-actions {
  display: flex;
  gap: 10px;
  align-items: center;
}

.market-action-panel {
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
  padding: 14px;
}

.market-action-panel h4,
.uninstall-section h4 {
  margin: 0 0 10px;
  font-size: 13px;
}

.inline-footer {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 14px;
}

.file-picker-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.visually-hidden {
  position: absolute;
  width: 1px;
  height: 1px;
  opacity: 0;
  pointer-events: none;
}

.file-target-note {
  margin-top: 10px;
  color: var(--el-text-color-secondary);
  font-size: 13px;
}

.selected-files {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 10px;
}

.market-dialog-alert {
  margin-top: 12px;
}

.market-dialog-form {
  margin-top: 14px;
}

.preflight-alert + .preflight-alert {
  margin-top: 8px;
}

.preflight-note {
  margin: 4px 0 0;
  color: var(--el-text-color-secondary);
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
}

.uninstall-section {
  margin-top: 14px;
}

.adopt-asset-table {
  margin-bottom: 14px;
}

.adopt-form {
  border-top: 1px solid var(--el-border-color-light);
  padding-top: 14px;
}

.adopt-artifact {
  display: grid;
  gap: 4px;
  margin-top: 10px;
  padding: 10px;
  border: 1px solid var(--el-border-color-light);
  border-radius: 8px;
}

@media (max-width: 720px) {
  .market-toolbar {
    align-items: stretch;
    flex-direction: column;
  }

  .market-filter,
  .market-search {
    width: 100%;
    margin-left: 0;
  }

  .market-facts,
  .guidance-facts {
    grid-template-columns: 1fr;
  }

  .adopt-toolbar {
    justify-content: stretch;
  }

  .adopt-kind-filter {
    width: 100%;
  }
}
</style>
