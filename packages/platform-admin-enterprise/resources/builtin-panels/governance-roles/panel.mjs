import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
} from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance, navigate, notify } = ctx;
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

    function openDetail(ref) {
      if (!ref?.primaryKey) return;
      void navigate(panelAddress(state.values.value.detailPath, { selected: ref.primaryKey }));
    }

    const creating = computed(() => state.values.value.creating === true);
    const createDraft = usePanelFormDraft("createRoleForm", { when: creating });

    function closeDialogImmediate() {
      state.set("creating", false);
    }

    const dialogBack = usePanelBack(
      () => creating.value,
      closeDialogImmediate,
      { pushHistory: false, forms: ["createRoleForm"] },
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

    function submitCreateForm() {
      createDraft.value?.save();
    }

    function onCreated(target) {
      closeDialogImmediate();
      if (target?.primaryKey) {
        void navigate(panelAddress(state.values.value.detailPath, { selected: target.primaryKey }));
        return;
      }
      instance.refreshObjects();
    }

    const copiedId = ref("");
    let copyTimer = null;

    async function copyRoleId(value) {
      const text = typeof value === "string" ? value : "";
      if (!text) return;
      let copied = false;
      try {
        if (typeof navigator !== "undefined" && navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(text);
          copied = true;
        }
      } catch {
        copied = false;
      }
      if (!copied && typeof document !== "undefined" && document.body) {
        const textarea = document.createElement("textarea");
        textarea.value = text;
        textarea.setAttribute("readonly", "");
        textarea.style.position = "fixed";
        textarea.style.opacity = "0";
        document.body.appendChild(textarea);
        textarea.select();
        try {
          copied = document.execCommand("copy");
        } catch {
          copied = false;
        } finally {
          document.body.removeChild(textarea);
        }
      }
      if (copied) {
        copiedId.value = text;
        if (copyTimer) clearTimeout(copyTimer);
        copyTimer = setTimeout(() => {
          copiedId.value = "";
          copyTimer = null;
        }, 1800);
        notify({ kind: "success", text: t("roles.copiedToast") });
      } else {
        notify({ kind: "warning", text: t("roles.copyFailedToast") });
      }
    }

    onBeforeUnmount(() => {
      if (copyTimer) clearTimeout(copyTimer);
    });

    return {
      t,
      draftSearch,
      applySearch,
      openDetail,
      creating,
      createDraft,
      openCreateDialog,
      handleDialogClose,
      requestCloseDialog,
      submitCreateForm,
      onCreated,
      copiedId,
      copyRoleId,
    };
  },
});
