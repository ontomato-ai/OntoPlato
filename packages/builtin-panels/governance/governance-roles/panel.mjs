import { computed, onBeforeUnmount, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
  copyText,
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
    const createRoleOp = usePanelOperation("createRoleForm", "save", { entry: false });
    const createRoleUnavailableReason = computed(() => {
      if (createRoleOp.state.value.status !== "ready") return "";
      const reason = createRoleOp.state.value.value?.save?.unavailable?.reason;
      return typeof reason === "string" ? reason.trim() : "";
    });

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
      if (createRoleUnavailableReason.value) return;
      state.set("creating", true);
    }

    function submitCreateForm() {
      createDraft.value?.save();
    }

    function onCreated(target) {
      closeDialogImmediate();
      if (target?.primaryKey) {
        void navigate(panelAddress(state.values.value.detailPath, { selected: target.primaryKey }));
      }
    }

    const copiedId = ref("");
    let copyTimer = null;

    async function copyRoleId(value) {
      const text = typeof value === "string" ? value : "";
      if (!text) return;
      if (await copyText(text)) {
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
      createRoleUnavailableReason,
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
