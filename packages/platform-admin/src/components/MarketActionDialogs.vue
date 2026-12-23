<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage } from "element-plus";
import { useI18n } from "vue-i18n";
import type {
  MarketApplyRequest,
  MarketArtifact,
  MarketInstallation,
  MarketInstallReceipt,
  MarketIssue,
  MarketPackageInspection,
  MarketPackageSummary,
  MarketPreflightResponse,
  MarketUninstallReceipt,
  MarketUpgradeCandidateSummary,
  MarketUpgradeCandidatesResponse,
} from "@ontomato/contracts/market";
import type { MarketDeploymentSourcePreflightResponse } from "../api";
import { usePlatformAdminApi } from "../context";
import MarketApplyFailureAlert from "./MarketApplyFailureAlert.vue";
import MarketPreflightPanel from "./MarketPreflightPanel.vue";
import {
  applyFailureDetails,
  compatibleLabel,
  installationTitle,
  issueReference,
  marketErrorMessage,
  planBlocked,
  sourceLabel,
  uninstallRecheckDetails,
  type CatalogInstallTarget,
  type FileDialogMode,
  type GuidanceOperation,
  type MarketApplyFailureDetails,
} from "./market-format";

const emit = defineEmits<{
  applied: [receipts: readonly MarketInstallReceipt[], operation: GuidanceOperation];
  uninstalled: [receipt: MarketUninstallReceipt, installation: MarketInstallation];
  "partial-failure": [completed: readonly MarketInstallReceipt[], operation?: GuidanceOperation];
}>();

const { t } = useI18n();
const adminApi = usePlatformAdminApi();

// ---- Catalog (source) install dialog ----
const sourceInstallVisible = ref(false);
const sourceInstallTarget = ref<CatalogInstallTarget | null>(null);
const sourceInstallPreflight = ref<MarketDeploymentSourcePreflightResponse | null>(null);
const sourceInstallLoading = ref(false);
const sourceInstallApplying = ref(false);
const sourceInstallError = ref("");
const sourceInstallFailure = ref<MarketApplyFailureDetails | null>(null);
let sourceInstallSerial = 0;

const sourceInstallBlocked = computed(() => planBlocked(sourceInstallPreflight.value?.plan ?? null));

// ---- File install / upgrade dialog ----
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

const fileApplyBlocked = computed(() => planBlocked(filePreflight.value));
const fileDialogTitle = computed(() => fileMode.value === "upgrade"
  ? t("superAdmin.market.fileUpgradeTitle")
  : t("superAdmin.market.fileInstallTitle"));
const fileRootOptions = computed(() => {
  const packages = fileInspection.value?.packages ?? [];
  if (fileMode.value === "install") return packages;
  return packages.filter(pack => pack.id === fileTarget.value?.id);
});
const fileCanConfirm = computed(() => Boolean(
  filePreflight.value && currentFileRequest() && !fileApplyBlocked.value && fileBusy.value !== "apply",
));
const fileLoadingText = computed(() => {
  if (fileBusy.value === "inspect") return t("superAdmin.market.inspectingPackages");
  if (fileBusy.value === "preflight") return t("superAdmin.market.preflightRunning");
  return "";
});

// ---- Online upgrade dialog ----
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

const upgradeApplyBlocked = computed(() => planBlocked(upgradePreflight.value?.plan ?? null));
const selectedUpgradeCandidate = computed(() => {
  const candidates = upgradeCandidates.value?.candidates ?? [];
  return candidates.find(candidate => upgradeCandidateKey(candidate) === selectedUpgradeKey.value) ?? null;
});
const upgradeCanConfirm = computed(() => Boolean(
  upgradePreflight.value && selectedUpgradeCandidate.value && !upgradeApplyBlocked.value && !upgradeApplying.value,
));

// ---- Uninstall dialog ----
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

function captureFailure(error: unknown, operation?: GuidanceOperation): MarketApplyFailureDetails | null {
  const failure = applyFailureDetails(error);
  if (failure) emit("partial-failure", failure.completed, operation);
  return failure;
}

// ---- Source install flow ----
async function openSourceInstall(target: CatalogInstallTarget): Promise<void> {
  const serial = ++sourceInstallSerial;
  sourceInstallTarget.value = target;
  sourceInstallVisible.value = true;
  sourceInstallPreflight.value = null;
  sourceInstallError.value = "";
  sourceInstallFailure.value = null;
  sourceInstallLoading.value = true;
  try {
    const preflight = await adminApi.preflightMarketDeploymentSource({
      operation: "install",
      source: target.source,
      id: target.id,
      version: target.version,
    });
    if (serial === sourceInstallSerial) sourceInstallPreflight.value = preflight;
  } catch (error) {
    if (serial === sourceInstallSerial) sourceInstallError.value = marketErrorMessage(error, t);
  } finally {
    if (serial === sourceInstallSerial) sourceInstallLoading.value = false;
  }
}

async function confirmSourceInstall(): Promise<void> {
  const target = sourceInstallTarget.value;
  const preflight = sourceInstallPreflight.value;
  if (!target || !preflight || sourceInstallBlocked.value) return;
  sourceInstallApplying.value = true;
  sourceInstallError.value = "";
  sourceInstallFailure.value = null;
  try {
    const applied = await adminApi.applyMarketDeploymentSource({
      operation: "install",
      source: target.source,
      artifact: preflight.artifact,
      coordinates: preflight.coordinates,
    });
    const restart = applied.completed.some(receipt => receipt.restartRequired);
    ElMessage.success(t(restart ? "superAdmin.market.installSuccessRestart" : "superAdmin.market.installSuccess"));
    sourceInstallVisible.value = false;
    emit("applied", applied.completed, "install");
  } catch (error) {
    sourceInstallFailure.value = captureFailure(error, "install");
    sourceInstallError.value = marketErrorMessage(error, t);
  } finally {
    sourceInstallApplying.value = false;
  }
}

// ---- File install / upgrade flow ----
function artifactKey(artifact: MarketArtifact): string {
  return `${artifact.id}@${artifact.version}`;
}

function packageKey(pack: MarketPackageSummary): string {
  return artifactKey(pack);
}

function invalidateFileFlow(): void {
  fileFlowSerial += 1;
  filePreflight.value = null;
  fileApplyFailure.value = null;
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
    if (serial === fileFlowSerial) fileError.value = marketErrorMessage(error, t);
  } finally {
    if (serial === fileFlowSerial && fileBusy.value === "inspect") fileBusy.value = "";
  }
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
    if (serial === fileFlowSerial) fileError.value = marketErrorMessage(error, t);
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
  const operation: GuidanceOperation = fileMode.value === "upgrade" ? "upgrade" : "install";
  fileBusy.value = "apply";
  fileError.value = "";
  fileApplyFailure.value = null;
  try {
    const applied = await adminApi.applyMarketDeploymentFiles(request, selectedFiles.value);
    const restart = applied.completed.some(receipt => receipt.restartRequired);
    ElMessage.success(t(restart ? "superAdmin.market.applySuccessRestart" : "superAdmin.market.applySuccess"));
    fileDialogVisible.value = false;
    emit("applied", applied.completed, operation);
  } catch (error) {
    fileApplyFailure.value = captureFailure(error, operation);
    fileError.value = marketErrorMessage(error, t);
  } finally {
    if (fileBusy.value === "apply") fileBusy.value = "";
  }
}

// ---- Online upgrade flow ----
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
    if (serial === upgradeDialogSerial) upgradeError.value = marketErrorMessage(error, t);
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
    if (serial === upgradePreflightSerial) upgradeError.value = marketErrorMessage(error, t);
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
    ElMessage.success(t(restart ? "superAdmin.market.upgradeSuccessRestart" : "superAdmin.market.upgradeSuccess"));
    upgradeVisible.value = false;
    emit("applied", applied.completed, "upgrade");
  } catch (error) {
    upgradeApplyFailure.value = captureFailure(error, "upgrade");
    upgradeError.value = marketErrorMessage(error, t);
  } finally {
    upgradeApplying.value = false;
  }
}

// ---- Uninstall flow ----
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
    if (serial === uninstallRequestSerial) uninstallError.value = marketErrorMessage(error, t);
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
    ElMessage.success(t(receipt.restartRequired ? "superAdmin.market.uninstallSuccessRestart" : "superAdmin.market.uninstallSuccess"));
    uninstallVisible.value = false;
    emit("uninstalled", receipt, installation);
  } catch (error) {
    const recheck = uninstallRecheckDetails(error);
    if (recheck) {
      uninstallIssues.value = recheck.issues;
      uninstallImpacts.value = recheck.impacts;
      uninstallReady.value = true;
    }
    uninstallApplyFailure.value = captureFailure(error);
    uninstallError.value = marketErrorMessage(error, t);
  } finally {
    uninstallApplying.value = false;
  }
}

defineExpose({
  openSourceInstall,
  openFileDialog,
  openUpgradeDialog,
  openUninstallDialog,
});
</script>

<template>
  <el-dialog
    v-model="sourceInstallVisible"
    :title="t('superAdmin.market.installPreflight')"
    width="760px"
    class="admin-dialog market-source-install-dialog"
    :show-close="!sourceInstallApplying"
    :close-on-click-modal="!sourceInstallApplying"
    :close-on-press-escape="!sourceInstallApplying"
  >
    <div data-test="source-install-panel">
      <div v-if="sourceInstallTarget" class="file-target-note">
        {{ sourceInstallTarget.title }} {{ sourceInstallTarget.version }}
      </div>
      <el-alert v-if="sourceInstallError" class="market-dialog-alert" type="error" show-icon :closable="false" :title="sourceInstallError" />
      <MarketApplyFailureAlert
        v-if="sourceInstallFailure"
        class="market-dialog-alert"
        :completed="sourceInstallFailure.completed"
        :failed="sourceInstallFailure.failed"
        :owner-applied="sourceInstallFailure.ownerApplied"
      />
      <MarketPreflightPanel :steps="sourceInstallPreflight?.plan ?? null" :loading="sourceInstallLoading" />
    </div>
    <template #footer>
      <div class="dialog-footer">
        <el-button :disabled="sourceInstallApplying" @click="sourceInstallVisible = false">{{ t("common.cancel") }}</el-button>
        <el-button
          type="primary"
          :loading="sourceInstallApplying"
          :disabled="!sourceInstallPreflight || sourceInstallBlocked"
          @click="confirmSourceInstall"
        >
          {{ t("superAdmin.market.confirmInstall") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog
    v-model="fileDialogVisible"
    :title="fileDialogTitle"
    width="760px"
    class="admin-dialog market-file-dialog"
    :show-close="fileBusy !== 'apply'"
    :close-on-click-modal="fileBusy !== 'apply'"
    :close-on-press-escape="fileBusy !== 'apply'"
  >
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

    <MarketPreflightPanel
      :steps="filePreflight"
      :loading="fileBusy === 'inspect' || fileBusy === 'preflight'"
      :loading-text="fileLoadingText"
    />

    <template #footer>
      <div class="dialog-footer">
        <el-button :disabled="fileBusy === 'apply'" @click="fileDialogVisible = false">{{ t("common.cancel") }}</el-button>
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

  <el-dialog
    v-model="upgradeVisible"
    :title="t('superAdmin.market.upgradeOnline')"
    width="760px"
    class="admin-dialog market-upgrade-dialog"
    :show-close="!upgradeApplying"
    :close-on-click-modal="!upgradeApplying"
    :close-on-press-escape="!upgradeApplying"
  >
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
            <el-select v-model="selectedUpgradeKey" class="full-width" :disabled="upgradeApplying" @change="runUpgradePreflight">
              <el-option
                v-for="candidate in upgradeCandidates.candidates"
                :key="upgradeCandidateKey(candidate)"
                :label="`${candidate.version} · ${sourceLabel(candidate.source, t)} · ${compatibleLabel(candidate.compatible, t)}`"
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
        <el-button :disabled="upgradeApplying" @click="upgradeVisible = false">{{ t("common.cancel") }}</el-button>
        <el-button type="primary" :loading="upgradeApplying" :disabled="!upgradeCanConfirm" @click="confirmOnlineUpgrade">
          {{ t("superAdmin.market.confirmUpgrade") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog
    v-model="uninstallVisible"
    :title="t('superAdmin.market.uninstallTitle')"
    width="720px"
    class="admin-dialog market-uninstall-dialog"
    :show-close="!uninstallApplying"
    :close-on-click-modal="!uninstallApplying"
    :close-on-press-escape="!uninstallApplying"
  >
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
        <el-button :disabled="uninstallApplying" @click="uninstallVisible = false">{{ t("common.cancel") }}</el-button>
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
</template>

<style scoped>
.full-width {
  width: 100%;
}

.cell-subtitle {
  color: var(--el-text-color-secondary);
  font-size: 12px;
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

.uninstall-section h4 {
  margin: 0 0 10px;
  font-size: 13px;
}
</style>
