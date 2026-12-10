import { computed, ref, watch } from "vue";
import {
  mountPanel,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
} from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance, notify } = ctx;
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

    // Saving and deleting share the owner's define access: its reason disables Create and Save alike.
    const saveOp = usePanelOperation("createAttributeForm", "save", { entry: false });
    const defineRefusal = computed(() => {
      const descriptor = saveOp.state.value.status === "ready" ? saveOp.state.value.value?.save : null;
      const reason = descriptor?.unavailable?.reason;
      return typeof reason === "string" ? reason.trim() : "";
    });

    const creating = computed(() => state.values.value.creating === true);
    const editing = computed(() => !creating.value && Boolean(state.values.value.selected?.primaryKey));
    const dialogOpen = computed(() => creating.value || editing.value);
    const createDraft = usePanelFormDraft("createAttributeForm", { when: creating });
    const editDraft = usePanelFormDraft("editAttributeForm", { when: editing });
    const activeDraft = computed(() => (creating.value ? createDraft.value : editDraft.value));

    function closeDialogImmediate() {
      if (creating.value) state.set("creating", false);
      else state.set("selected", null);
    }

    const dialogBack = usePanelBack(
      () => dialogOpen.value,
      closeDialogImmediate,
      { pushHistory: false, forms: ["createAttributeForm", "editAttributeForm"] },
    );

    async function handleDialogClose(done) {
      if (activeDraft.value?.saving) return;
      if (await dialogBack.back()) done();
    }

    function requestCloseDialog() {
      if (activeDraft.value?.saving) return;
      void dialogBack.back();
    }

    function openCreateDialog() {
      state.set("creating", true);
    }

    function openEditDialog(reference) {
      if (!reference?.primaryKey) return;
      state.set("selected", { className: "platform:PermissionAttribute", primaryKey: reference.primaryKey });
    }

    function submitDialog() {
      activeDraft.value?.save();
    }

    function onSaved() {
      const created = creating.value;
      closeDialogImmediate();
      notify({ kind: "success", text: t(created ? "attributes.created" : "attributes.saved") });
    }

    return {
      t,
      draftSearch,
      applySearch,
      defineRefusal,
      creating,
      dialogOpen,
      activeDraft,
      openCreateDialog,
      openEditDialog,
      handleDialogClose,
      requestCloseDialog,
      submitDialog,
      onSaved,
    };
  },
});
