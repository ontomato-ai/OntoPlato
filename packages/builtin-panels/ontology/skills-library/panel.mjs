import { computed, ref } from "vue";
import { mountPanel, panelAddress, usePanelContext, usePanelOperation } from "@ontomato/sdk/panel";

/*
 * Built-in skills library catalog panel: full-width responsive card grid backed by `ObjectList` (`query` read with
 * server search, owner diagnostics, and per-card export/delete row operations), a header action opening the external
 * Agent skill bundle download dialog (language selector + optional self-service API key), plus a centered ZIP import
 * dialog hosting `FileUploadControl` (`skills.import`). Clicking a card navigates to the non-menu full-width detail entry.
 */

const DETAIL_PATH = "/ontology/skills/detail";

await mountPanel({
  setup() {
    const { instance, navigate, notify, t } = usePanelContext();
    const importing = computed(() => instance.state.values.value.importing === true);
    const setImporting = (value) => instance.state.set("importing", value ? true : null);

    const importDialog = computed({
      get: () => importing.value,
      set: (value) => {
        if (!value && importing.value) setImporting(false);
      },
    });

    const downloadBundleDialog = ref(false);
    const bundleLanguage = ref("en");
    const includeApiKey = ref(false);

    const downloadBundleOp = usePanelOperation("downloadBundle", "downloadPlatformBundle", {
      onSettled() {
        downloadBundleDialog.value = false;
        includeApiKey.value = false;
        notify({ kind: "success", text: t("panel.downloadBundleDone") });
      },
      onError(error) {
        const message = error instanceof Error && error.message ? error.message : String(error);
        notify({ kind: "error", text: message || t("panel.downloadBundleFailed") });
      },
    });
    const downloadingBundle = downloadBundleOp.running;
    const defaultBundleLanguage = computed(() =>
      downloadBundleOp.operation.value?.inputSchema?.properties?.language?.default ?? "en",
    );
    const canIncludeApiKey = computed(() =>
      Boolean(downloadBundleOp.operation.value?.inputSchema?.properties?.includeApiKey),
    );

    function openDownloadBundle() {
      bundleLanguage.value = defaultBundleLanguage.value;
      includeApiKey.value = false;
      downloadBundleDialog.value = true;
    }

    function closeDownloadBundle() {
      downloadBundleDialog.value = false;
      includeApiKey.value = false;
    }

    async function confirmDownloadBundle() {
      await downloadBundleOp.run({
        language: bundleLanguage.value,
        ...(canIncludeApiKey.value && includeApiKey.value ? { includeApiKey: true } : {}),
      });
    }

    function open(ref) {
      if (!ref?.primaryKey) return;
      if (importing.value) setImporting(false);
      void navigate(panelAddress(DETAIL_PATH, { selected: ref.primaryKey })).catch(() => undefined);
    }

    function openImport() {
      setImporting(true);
    }

    function closeImport() {
      setImporting(false);
    }

    const importOp = usePanelOperation("import", "import", { entry: false });

    function onImported(response) {
      const outcome = response?.kind === "dispatched" ? response.outcome : null;
      if (outcome?.kind !== "success") return;
      setImporting(false);
      if (outcome.message) notify({ kind: "success", text: outcome.message });
    }

    async function onImportRefused(response, meta) {
      const outcome = response?.kind === "dispatched" ? response.outcome : null;
      const uploadId = meta?.file?.uploadId;
      if (outcome?.kind !== "refusal" || outcome.code !== "SKILL_EXISTS" || !uploadId) return;
      const answer = await importOp.run({
        file: { kind: "upload", uploadId },
        overwrite: true,
      });
      if (answer?.decision !== "confirm" || !answer.response) return;
      if (answer.response.kind !== "dispatched") {
        if (answer.response.message) notify({ kind: "error", text: answer.response.message });
        return;
      }
      const retryOutcome = answer.response.outcome;
      if (retryOutcome?.kind === "success") {
        setImporting(false);
        if (retryOutcome.message) notify({ kind: "success", text: retryOutcome.message });
      } else if (retryOutcome && retryOutcome.kind !== "batch" && retryOutcome.message) {
        notify({ kind: "error", text: retryOutcome.message });
      }
    }

    return {
      t,
      importing,
      importDialog,
      downloadBundleDialog,
      bundleLanguage,
      includeApiKey,
      canIncludeApiKey,
      downloadingBundle,
      openDownloadBundle,
      closeDownloadBundle,
      confirmDownloadBundle,
      open,
      openImport,
      closeImport,
      onImported,
      onImportRefused,
    };
  },
});
