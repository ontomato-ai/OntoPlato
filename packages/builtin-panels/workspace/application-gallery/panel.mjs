import { computed, ref, watch } from "vue";
import {
  appIcon,
  mountPanel,
  usePanelContext,
  usePanelOperation,
  usePanelOutputs,
} from "@ontomato/sdk/panel";

/*
 * Built-in merged application gallery & market panel:
 * - Default gallery view renders available applications (`platform:Application`) and enabled agents
 *   (`platform:AgentDefinition`) via `platform:Application.available` with categories, search, and
 *   favorite pinning unchanged for every domain member.
 * - Users with `market.read` or `market.change` additionally see Market management: domain
 *   installations, install from ZIP file(s), upgrade, and uninstall.
 * - Users who maintain applications see Export & maintenance: export publishable market ZIP packages
 *   with required/optional input declarations, and (with `market.change`) transfer managed
 *   applications to local maintenance.
 */

const CATEGORIES = ["all", "business", "agents", "build", "admin"];
const VIEWS = ["gallery", "market", "maintain"];
const APPLICATION_TYPE = "platform:Application";

function targetKey(target) {
  return target ? JSON.stringify(target) : "";
}

function unwrapReadEnvelope(result) {
  if (!result || typeof result !== "object") return null;
  if (result.kind === "json" && result.value && typeof result.value === "object") {
    return result.value;
  }
  return result;
}

function errorText(error, fallback) {
  if (error instanceof Error && error.message) return error.message;
  if (error && typeof error === "object" && typeof error.message === "string" && error.message) {
    return error.message;
  }
  return fallback;
}

await mountPanel({
  setup() {
    const { instance, notify, t } = usePanelContext();
    const values = instance.state.values;

    const applicationsRef = ref(null);
    const marketRef = ref(null);
    const maintainableRef = ref(null);
    const exportPreviewRef = ref(null);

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

    // ---- Market inventory & maintainable apps readiness ----
    const inventoryState = computed(() => marketRef.value?.component?.data?.inventory ?? { status: "loading" });
    const inventory = computed(() => (inventoryState.value.status === "ready" ? inventoryState.value.value : null));
    const canMarketRead = computed(() => inventory.value?.canRead === true);
    const canMarketChange = computed(() => inventory.value?.canChange === true);
    const canSeeMarket = computed(() => canMarketRead.value || canMarketChange.value);
    const installations = computed(() => inventory.value?.installations ?? null);
    const firstPublicationOptions = computed(() => inventory.value?.firstPublicationOptions ?? null);

    const maintainableOutputs = usePanelOutputs("maintainableApps");
    const maintainableStatus = computed(() => maintainableOutputs.value.status ?? "loading");
    const maintainableTotal = computed(() => Number(maintainableOutputs.value.total ?? 0));
    const canSeeMaintain = computed(
      () => maintainableTotal.value > 0 || maintainableStatus.value === "error",
    );

    const availableViews = computed(() => {
      const list = ["gallery"];
      if (canSeeMarket.value || inventoryState.value.status === "error") list.push("market");
      if (canSeeMaintain.value) list.push("maintain");
      return list;
    });
    const showViewSwitch = computed(() => availableViews.value.length > 1);

    const view = computed(() => {
      const raw = typeof values.value.view === "string" && VIEWS.includes(values.value.view) ? values.value.view : "gallery";
      if (raw === "market" && inventoryState.value.status === "ready" && !canSeeMarket.value) return "gallery";
      if (raw === "maintain" && maintainableStatus.value === "ready" && maintainableTotal.value === 0) return "gallery";
      return raw;
    });

    function selectView(next) {
      instance.state.set("view", next);
    }

    function refreshAll() {
      marketRef.value?.refresh?.();
      applicationsRef.value?.refresh?.();
      maintainableRef.value?.refresh?.();
    }

    function refreshMarket() {
      marketRef.value?.refresh?.();
    }

    // ---- Registered market operations ----
    // inspect / preflight / apply share the single `marketPackages` placement so staged ZIPs are reused across all 3 steps.
    const preflightOp = usePanelOperation("marketPackages", "preflight", { entry: false });
    const applyOp = usePanelOperation("marketPackages", "apply", { entry: false });
    const uninstallPreflightOp = usePanelOperation("market", "uninstallPreflight", { entry: false });
    const uninstallOp = usePanelOperation("market", "uninstall", { entry: false });
    const exportAppOp = usePanelOperation("market", "exportApplication", { entry: false });
    const localMaintenanceOp = usePanelOperation("market", "localMaintenance", { entry: false });

    // ---- Install / Upgrade wizard ----
    const wizardOpen = ref(false);
    const wizardMode = ref("install");
    const wizardTarget = ref(null);
    const wizardUploadKey = ref(0);
    const stagedPackages = ref([]);
    const inspectedPackages = ref([]);
    const selectedRootKey = ref("");
    const choicesByArtifact = ref({});
    const preflightPlan = ref(null);
    const preflightError = ref(null);
    const audienceKind = ref("self");
    const audiencePolicyId = ref("");
    const applyResult = ref(null);

    const preflightLoading = preflightOp.running;
    const applyLoading = applyOp.running;

    function resetWizardState() {
      stagedPackages.value = [];
      inspectedPackages.value = [];
      selectedRootKey.value = "";
      choicesByArtifact.value = {};
      preflightPlan.value = null;
      preflightError.value = null;
      applyResult.value = null;
      audienceKind.value = firstPublicationOptions.value?.defaultKind ?? "self";
      audiencePolicyId.value = "";
      wizardUploadKey.value += 1;
    }

    function openInstallWizard() {
      wizardMode.value = "install";
      wizardTarget.value = null;
      resetWizardState();
      wizardOpen.value = true;
    }

    function openUpgradeWizard(installation) {
      wizardMode.value = "upgrade";
      wizardTarget.value = installation;
      resetWizardState();
      wizardOpen.value = true;
    }

    function closeWizard() {
      wizardOpen.value = false;
    }

    const selectedRoot = computed(() =>
      inspectedPackages.value.find((pkg) => `${pkg.id}@${pkg.version}` === selectedRootKey.value) ?? null,
    );

    const hasPlanIssues = computed(() =>
      Boolean(preflightPlan.value?.some((step) => step.issues.length > 0)),
    );

    const canSubmitApply = computed(() => {
      if (!stagedPackages.value.length || !selectedRoot.value) return false;
      if (!preflightPlan.value || preflightError.value || preflightLoading.value || applyLoading.value) return false;
      if (hasPlanIssues.value) return false;
      if (wizardMode.value === "install" && firstPublicationOptions.value) {
        if (audienceKind.value === "policy") {
          return Boolean(audiencePolicyId.value && firstPublicationOptions.value.policies.length > 0);
        }
      }
      return true;
    });

    function buildApplyRequest() {
      const root = selectedRoot.value;
      const artifact = { id: root.id, version: root.version };
      const choices = {};
      for (const [artifactId, entry] of Object.entries(choicesByArtifact.value)) {
        if (entry?.inputs && Object.keys(entry.inputs).length > 0) {
          choices[artifactId] = { inputs: { ...entry.inputs } };
        }
      }
      if (wizardMode.value === "install" && firstPublicationOptions.value) {
        const publicationAccess = audienceKind.value === "policy"
          ? { kind: "policy", policyId: audiencePolicyId.value }
          : { kind: audienceKind.value };
        const targetArtifactIds = new Set([artifact.id]);
        for (const step of preflightPlan.value ?? []) {
          targetArtifactIds.add(step.artifact.id);
        }
        for (const artifactId of targetArtifactIds) {
          choices[artifactId] = { ...(choices[artifactId] ?? {}), publicationAccess };
        }
      }
      const hasChoices = Object.keys(choices).length > 0;
      if (wizardMode.value === "upgrade") {
        return {
          operation: "upgrade",
          instanceId: wizardTarget.value.instanceId,
          artifact,
          ...(hasChoices ? { choices } : {}),
        };
      }
      return {
        operation: "install",
        artifact,
        ...(hasChoices ? { choices } : {}),
      };
    }

    async function runPreflight() {
      if (!stagedPackages.value.length || !selectedRoot.value) return;
      preflightError.value = null;
      applyResult.value = null;
      try {
        const raw = await preflightOp.run({
          packages: stagedPackages.value,
          request: buildApplyRequest(),
        });
        const envelope = unwrapReadEnvelope(raw);
        if (!envelope || envelope.success === false) {
          preflightPlan.value = null;
          preflightError.value = {
            message: envelope?.error?.message ?? envelope?.error?.code ?? t("market.inventoryFailed"),
            code: envelope?.error?.code ?? "",
            details: envelope?.details ?? null,
          };
          return;
        }
        preflightPlan.value = Array.isArray(envelope.data) ? envelope.data : [];
      } catch (error) {
        preflightPlan.value = null;
        preflightError.value = {
          message: errorText(error, t("market.inventoryFailed")),
          code: error?.code ?? "",
          details: null,
        };
      }
    }

    async function onPackagesInspected(response, meta) {
      const files = Array.isArray(meta?.files) && meta.files.length > 0 ? meta.files : (meta?.file ? [meta.file] : []);
      const envelope = unwrapReadEnvelope(response);
      if (!envelope || envelope.success !== true || !envelope.data) {
        stagedPackages.value = [];
        inspectedPackages.value = [];
        selectedRootKey.value = "";
        preflightPlan.value = null;
        return;
      }
      stagedPackages.value = files.map((file) => ({ kind: "upload", uploadId: file.uploadId }));
      inspectedPackages.value = Array.isArray(envelope.data.packages) ? envelope.data.packages : [];
      choicesByArtifact.value = {};
      preflightPlan.value = null;
      preflightError.value = null;
      applyResult.value = null;

      if (envelope.data.root) {
        selectedRootKey.value = `${envelope.data.root.id}@${envelope.data.root.version}`;
        await runPreflight();
        return;
      }
      if (wizardMode.value === "upgrade" && wizardTarget.value) {
        const matching = inspectedPackages.value.filter((pkg) => pkg.id === wizardTarget.value.id);
        if (matching.length === 1) {
          selectedRootKey.value = `${matching[0].id}@${matching[0].version}`;
          await runPreflight();
          return;
        }
      }
      selectedRootKey.value = "";
    }

    function onPackagesInspectError() {
      stagedPackages.value = [];
      inspectedPackages.value = [];
      selectedRootKey.value = "";
      choicesByArtifact.value = {};
      preflightPlan.value = null;
      preflightError.value = null;
      applyResult.value = null;
    }

    async function onRootChange(nextKey) {
      selectedRootKey.value = nextKey;
      choicesByArtifact.value = {};
      preflightPlan.value = null;
      preflightError.value = null;
      applyResult.value = null;
      if (nextKey) await runPreflight();
    }

    function selectedInputKey(step, input) {
      const explicit = choicesByArtifact.value[step.artifact.id]?.inputs;
      if (explicit && Object.hasOwn(explicit, input.key)) {
        return explicit[input.key] ? targetKey(explicit[input.key]) : "";
      }
      return input.selected ? targetKey(input.selected) : "";
    }

    function hasUnselectedParent(step, input) {
      if (!Array.isArray(input.dependsOn) || !input.dependsOn.length) return false;
      return input.dependsOn.some((parentKey) => {
        const parent = step.inputs.find((item) => item.key === parentKey);
        return parent ? !selectedInputKey(step, parent) : false;
      });
    }

    function inputIssuesFor(step, inputKey) {
      return step.issues.filter((issue) => issue.input === inputKey);
    }

    function generalIssuesFor(step) {
      return step.issues.filter((issue) => !issue.input);
    }

    async function onInputChoiceChange(step, input, encodedValue) {
      const artifactId = step.artifact.id;
      const current = { ...(choicesByArtifact.value[artifactId]?.inputs ?? {}) };
      if (!encodedValue) {
        current[input.key] = null;
      } else {
        current[input.key] = JSON.parse(encodedValue);
      }
      for (const dependent of step.inputs) {
        if (dependent.dependsOn?.includes(input.key)) {
          delete current[dependent.key];
        }
      }
      choicesByArtifact.value = {
        ...choicesByArtifact.value,
        [artifactId]: { inputs: current },
      };
      await runPreflight();
    }

    async function submitApply() {
      if (!canSubmitApply.value) return;
      applyResult.value = null;
      try {
        const answer = await applyOp.run({
          packages: stagedPackages.value,
          request: buildApplyRequest(),
        });
        if (!answer || answer.decision === "cancel") return;
        if (answer.response?.kind !== "dispatched") {
          applyResult.value = {
            ok: false,
            message: answer.response?.message || t("market.inventoryFailed"),
            code: "",
            completed: [],
            failed: null,
            ownerApplied: false,
          };
          return;
        }
        const outcome = answer.response.outcome;
        if (outcome?.kind === "success") {
          applyResult.value = {
            ok: true,
            completed: Array.isArray(outcome.data?.completed) ? outcome.data.completed : [],
          };
          refreshAll();
          return;
        }
        const details = outcome?.details ?? null;
        if (Array.isArray(details?.plan)) {
          preflightPlan.value = details.plan;
        }
        const completed = Array.isArray(details?.completed) ? details.completed : [];
        const failed = details?.failed ?? null;
        const ownerApplied = details?.ownerApplied === true;
        applyResult.value = {
          ok: false,
          message: outcome?.error?.message || outcome?.message || t("market.inventoryFailed"),
          code: outcome?.code ?? "",
          completed,
          failed,
          ownerApplied,
        };
        if (completed.length > 0 || ownerApplied) {
          refreshAll();
        }
      } catch (error) {
        applyResult.value = {
          ok: false,
          message: errorText(error, t("market.inventoryFailed")),
          code: error?.code ?? "",
          completed: [],
          failed: null,
          ownerApplied: false,
        };
      }
    }

    // ---- Uninstall flow ----
    const uninstallOpen = ref(false);
    const uninstallTarget = ref(null);
    const uninstallPreflight = ref(null);
    const uninstallError = ref("");
    const uninstallResult = ref(null);
    const uninstallChecking = uninstallPreflightOp.running;
    const uninstallRunning = uninstallOp.running;

    async function openUninstallDialog(installation) {
      uninstallTarget.value = installation;
      uninstallPreflight.value = null;
      uninstallError.value = "";
      uninstallResult.value = null;
      uninstallOpen.value = true;
      await runUninstallPreflight();
    }

    async function runUninstallPreflight() {
      if (!uninstallTarget.value) return;
      uninstallError.value = "";
      try {
        const raw = await uninstallPreflightOp.run({ instanceId: uninstallTarget.value.instanceId });
        const envelope = unwrapReadEnvelope(raw);
        if (!envelope || envelope.success === false) {
          uninstallPreflight.value = null;
          uninstallError.value = envelope?.error?.message ?? envelope?.error?.code ?? t("market.uninstallCheckFailed");
          return;
        }
        uninstallPreflight.value = envelope.data;
      } catch (error) {
        uninstallPreflight.value = null;
        uninstallError.value = errorText(error, t("market.uninstallCheckFailed"));
      }
    }

    const canConfirmUninstall = computed(() =>
      Boolean(
        uninstallTarget.value
        && uninstallPreflight.value
        && !uninstallChecking.value
        && !uninstallRunning.value
        && uninstallPreflight.value.issues.length === 0,
      ),
    );

    async function confirmUninstall() {
      if (!canConfirmUninstall.value) return;
      uninstallError.value = "";
      try {
        const answer = await uninstallOp.run({ instanceId: uninstallTarget.value.instanceId });
        if (!answer || answer.decision === "cancel") return;
        if (answer.response?.kind !== "dispatched") {
          uninstallError.value = answer.response?.message || t("market.uninstallCheckFailed");
          return;
        }
        const outcome = answer.response.outcome;
        if (outcome?.kind === "success") {
          uninstallResult.value = outcome.data;
          refreshAll();
          if (!outcome.data?.restartRequired) {
            uninstallOpen.value = false;
            notify({ kind: "success", text: t("market.uninstallDone") });
          }
          return;
        }
        if (outcome?.details?.issues) {
          uninstallPreflight.value = outcome.details;
        }
        uninstallError.value = outcome?.error?.message || outcome?.message || t("market.uninstallCheckFailed");
      } catch (error) {
        uninstallError.value = errorText(error, t("market.uninstallCheckFailed"));
      }
    }

    // ---- Transfer to local maintenance ----
    const transferOpen = ref(false);
    const transferTarget = ref(null);
    const transferError = ref("");
    const transferRunning = localMaintenanceOp.running;

    function openTransferDialog(appId, label) {
      transferTarget.value = { appId, name: label || appId };
      transferError.value = "";
      transferOpen.value = true;
    }

    function installationAppId(installation) {
      return installation?.products?.find((item) => item.kind === "APPLICATION" && item.ownership === "installed")?.id ?? null;
    }

    async function confirmTransfer() {
      if (!transferTarget.value || transferRunning.value) return;
      transferError.value = "";
      try {
        const answer = await localMaintenanceOp.run({ appId: transferTarget.value.appId });
        if (!answer || answer.decision === "cancel") return;
        if (answer.response?.kind !== "dispatched") {
          transferError.value = answer.response?.message || t("market.inventoryFailed");
          return;
        }
        const outcome = answer.response.outcome;
        if (outcome?.kind === "success") {
          const name = transferTarget.value.name;
          transferOpen.value = false;
          notify({ kind: "success", text: t("market.transferDone", { name }) });
          refreshAll();
          return;
        }
        transferError.value = outcome?.error?.message || outcome?.message || t("market.inventoryFailed");
      } catch (error) {
        transferError.value = errorText(error, t("market.inventoryFailed"));
      }
    }

    // ---- Export application package ----
    const exportOpen = ref(false);
    const exportTarget = ref(null);
    const exportError = ref("");
    const exportForm = ref({
      id: "",
      version: "1.0.0",
      platformRange: "",
      title: "",
      description: "",
      sourceLevel: "private",
      maintainerName: "",
      maintainerContact: "",
    });
    const exportSlots = ref([]);
    const exportRunning = exportAppOp.running;

    const exportPreviewState = computed(() =>
      exportOpen.value ? (exportPreviewRef.value?.component?.data?.preview ?? { status: "loading" }) : { status: "awaiting" },
    );

    function openExportDialog(appId, label) {
      exportTarget.value = { appId, name: label || appId };
      exportError.value = "";
      exportSlots.value = [];
      exportForm.value = {
        id: "",
        version: "1.0.0",
        platformRange: "",
        title: label || appId,
        description: "",
        sourceLevel: "private",
        maintainerName: "",
        maintainerContact: "",
      };
      instance.state.set("exportApp", { className: APPLICATION_TYPE, primaryKey: appId });
      exportOpen.value = true;
    }

    watch(exportOpen, (open) => {
      if (!open) {
        instance.state.set("exportApp", null);
      }
    });

    watch(
      exportPreviewState,
      (state) => {
        if (!exportOpen.value || state.status !== "ready" || !state.value) return;
        const { defaults, slots } = state.value;
        exportForm.value = {
          ...exportForm.value,
          title: defaults.title || exportForm.value.title,
          description: defaults.description || "",
          platformRange: defaults.platformRange || "",
        };
        exportSlots.value = (slots ?? []).map((slot) => {
          const disableableSet = new Set(slot.disableableUsePoints ?? []);
          const canBeOptional = slot.usePoints.length > 0 && slot.usePoints.every((point) => disableableSet.has(point));
          return {
            ...slot,
            canBeOptional,
            required: true,
            disableWhenMissing: [...slot.usePoints],
          };
        });
      },
      { immediate: true },
    );

    function retryExportPreview() {
      exportPreviewRef.value?.refresh?.();
    }

    const canSubmitExport = computed(() => {
      if (exportPreviewState.value.status !== "ready" || exportRunning.value) return false;
      const f = exportForm.value;
      return Boolean(
        f.id.trim()
        && f.version.trim()
        && f.platformRange.trim()
        && f.title.trim()
        && f.description.trim()
        && f.maintainerName.trim()
        && f.maintainerContact.trim(),
      );
    });

    async function submitExport() {
      if (!exportTarget.value || exportRunning.value) return;
      exportError.value = "";
      if (!canSubmitExport.value) {
        exportError.value = t("export.validationRequired");
        return;
      }
      const f = exportForm.value;
      const inputs = {};
      for (const slot of exportSlots.value) {
        inputs[slot.key] = slot.required
          ? { required: true }
          : { required: false, disableWhenMissing: [...slot.usePoints] };
      }
      const request = {
        id: f.id.trim(),
        version: f.version.trim(),
        platformRange: f.platformRange.trim(),
        title: f.title.trim(),
        description: f.description.trim(),
        sourceLevel: f.sourceLevel,
        maintainer: {
          name: f.maintainerName.trim(),
          contact: f.maintainerContact.trim(),
        },
        ...(Object.keys(inputs).length > 0 ? { inputs } : {}),
      };
      try {
        await exportAppOp.run({ appId: exportTarget.value.appId, request });
        exportOpen.value = false;
        notify({ kind: "success", text: t("export.done") });
      } catch (error) {
        exportError.value = errorText(error, t("export.loadFailed"));
      }
    }

    function onMaintainableRowAction({ id, ref: appRef }) {
      if (!appRef?.primaryKey) return;
      if (id === "export") {
        openExportDialog(appRef.primaryKey, appRef.label);
      }
    }

    return {
      t,
      appIcon,
      targetKey,
      applicationsRef,
      marketRef,
      maintainableRef,
      exportPreviewRef,
      categories: CATEGORIES,
      category,
      searchText,
      filtered,
      selectCategory,
      clearFilters,
      maintainSearchText,
      availableViews,
      showViewSwitch,
      view,
      selectView,
      inventoryState,
      inventory,
      canMarketRead,
      canMarketChange,
      canSeeMarket,
      installations,
      firstPublicationOptions,
      refreshAll,
      refreshMarket,
      wizardOpen,
      wizardMode,
      wizardTarget,
      wizardUploadKey,
      stagedPackages,
      inspectedPackages,
      selectedRootKey,
      selectedRoot,
      preflightPlan,
      preflightError,
      preflightLoading,
      hasPlanIssues,
      audienceKind,
      audiencePolicyId,
      canSubmitApply,
      applyLoading,
      applyResult,
      openInstallWizard,
      openUpgradeWizard,
      closeWizard,
      onPackagesInspected,
      onPackagesInspectError,
      onRootChange,
      runPreflight,
      selectedInputKey,
      hasUnselectedParent,
      inputIssuesFor,
      generalIssuesFor,
      onInputChoiceChange,
      submitApply,
      uninstallOpen,
      uninstallTarget,
      uninstallPreflight,
      uninstallError,
      uninstallResult,
      uninstallChecking,
      uninstallRunning,
      canConfirmUninstall,
      openUninstallDialog,
      runUninstallPreflight,
      confirmUninstall,
      transferOpen,
      transferTarget,
      transferError,
      transferRunning,
      openTransferDialog,
      installationAppId,
      confirmTransfer,
      exportOpen,
      exportTarget,
      exportError,
      exportForm,
      exportSlots,
      exportRunning,
      exportPreviewState,
      canSubmitExport,
      openExportDialog,
      retryExportPreview,
      submitExport,
      onMaintainableRowAction,
    };
  },
});
