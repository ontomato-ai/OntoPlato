import { computed, ref, watch } from "vue";
import { mountPanel, panelAddress, usePanelContext } from "@ontomato/sdk/panel";

const DETAIL_PATH = "/ontology/applications/detail";
const APP_BUILDER_PATH = "/app-builder";
const APPLICATION_TYPE = "platform:Application";

const ApplicationsCatalogPanel = {
  setup() {
    const { instance, navigate, notify, t } = usePanelContext();
    const values = instance.state.values;

    const copySourceKey = computed(() => values.value.copySource?.primaryKey ?? "");
    const copyDialog = computed({
      get: () => Boolean(copySourceKey.value),
      set: (open) => {
        if (!open && copySourceKey.value) cancelCopy();
      },
    });

    const scopeModel = computed({
      get: () => values.value.scope || "visible",
      set: (next) => instance.state.set("scope", next || "visible"),
    });
    const sortModel = computed({
      get: () => values.value.sort || "id",
      set: (next) => instance.state.set("sort", next || "id"),
    });
    const scopeOptions = computed(() => [
      { value: "visible", label: t("scope.visible") },
      { value: "mine", label: t("scope.mine") },
      { value: "shared", label: t("scope.shared") },
      { value: "maintainable", label: t("scope.maintainable") },
    ]);

    // Prefill default copy suffix once when the copy form loads so the user can submit immediately or edit.
    const copyNameSeededFor = ref("");
    watch(
      [copySourceKey, () => instance.forms.handle("copyForm")?.values.value?.declaration?.names],
      ([sourceKey, names]) => {
        if (!sourceKey) {
          copyNameSeededFor.value = "";
          return;
        }
        if (copyNameSeededFor.value === sourceKey || !names || typeof names !== "object") return;
        const handle = instance.forms.handle("copyForm");
        if (!handle) return;
        const entries = Object.entries(names).filter(([, v]) => typeof v === "string" && v.trim());
        if (!entries.length) return;
        copyNameSeededFor.value = sourceKey;
        const nextNames = Object.fromEntries(
          entries.map(([lang, text]) => [lang, t("copy.suffix", { name: text.trim() })]),
        );
        handle.set("/declaration/names", nextNames);
      },
      { deep: true },
    );

    function detailAddress(primaryKey) {
      return panelAddress(DETAIL_PATH, { selected: primaryKey });
    }

    let forwarding = false;
    async function navigateToDetail(primaryKey) {
      if (!primaryKey || forwarding) return;
      forwarding = true;
      try {
        await navigate(detailAddress(primaryKey));
      } catch (reason) {
        notify({ kind: "error", text: reason instanceof Error ? reason.message : String(reason) });
      } finally {
        forwarding = false;
      }
    }

    function openDetail(item) {
      if (!item?.primaryKey) return;
      void navigateToDetail(item.primaryKey);
    }

    function openAppBuilder() {
      void navigate(APP_BUILDER_PATH).catch((reason) => {
        notify({ kind: "error", text: reason instanceof Error ? reason.message : String(reason) });
      });
    }

    function onRowAction({ id, ref: rowRef }) {
      if (id === "copy" && rowRef?.primaryKey) {
        instance.state.set("copySource", { className: APPLICATION_TYPE, primaryKey: rowRef.primaryKey });
      }
    }

    function cancelCopy() {
      copyNameSeededFor.value = "";
      instance.state.set("copySource", null);
    }

    function onCopied(saved, result) {
      copyNameSeededFor.value = "";
      instance.state.set("copySource", null);
      notify({ kind: "success", text: result?.message ?? t("notify.copied") });
      if (saved?.primaryKey) {
        void navigateToDetail(saved.primaryKey);
      }
    }

    const domainWideTarget = ref(null);
    const domainWideDialogOpen = computed({
      get: () => Boolean(domainWideTarget.value),
      set: (open) => {
        if (!open) domainWideTarget.value = null;
      },
    });
    const domainWideDialogTitle = computed(() =>
      domainWideTarget.value ? t("domainWide.dialogTitle", { name: domainWideTarget.value.label }) : "",
    );
    const domainWideEntries = computed(() => domainWideTarget.value?.entries ?? []);

    function tagType(tone) {
      if (tone === "success" || tone === "warning" || tone === "danger") return tone;
      return "info";
    }

    function openDomainWide(row) {
      if (!row?.primaryKey) return;
      const raw = row.fields?.domainWideDetail;
      const detail = raw && typeof raw === "object" && "value" in raw ? raw.value : raw;
      const entries = Array.isArray(detail?.entries) ? detail.entries : [];
      domainWideTarget.value = {
        primaryKey: row.primaryKey,
        label: row.label || row.primaryKey,
        entries,
      };
    }

    function openDomainWideDetail() {
      const key = domainWideTarget.value?.primaryKey;
      domainWideTarget.value = null;
      if (key) void navigateToDetail(key);
    }
    return {
      t,
      copyDialog,
      scopeModel,
      scopeOptions,
      sortModel,
      openDetail,
      openAppBuilder,
      onRowAction,
      domainWideTarget,
      domainWideDialogOpen,
      domainWideDialogTitle,
      domainWideEntries,
      tagType,
      openDomainWide,
      openDomainWideDetail,
      cancelCopy,
      onCopied,
      refresh: () => instance.refreshObjects(),
    };
  },
};

await mountPanel(ApplicationsCatalogPanel);
