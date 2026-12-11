import { computed, watch } from "vue";
import { mountPanel, panelAddress, useCanOpenEntry, usePanelBack, usePanelContext, usePanelFormDraft } from "@ontomato/sdk/panel";

const ORG_UNIT = "platform:OrgUnit";
const ORG_POSITION = "platform:OrgPosition";
const ORG_GRANT = "platform:OrgGrant";

function extractMembershipUserId(membershipKey) {
  if (typeof membershipKey !== "string") return "";
  const sep = membershipKey.indexOf(":");
  if (sep <= 0 || sep >= membershipKey.length - 1) return "";
  return membershipKey.slice(sep + 1);
}

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance } = ctx;
    const { state } = instance;
    const t = ctx.t ?? ((key) => key);
    const canOpenEntry = useCanOpenEntry();

    const memberRowActions = computed(() => {
      const items = [
        ...(canOpenEntry(state.values.value.memberDetailPath)
          ? [{ kind: "local", id: "viewPermissions", labelKey: "members.viewPermissions" }]
          : []),
        { kind: "operation", operation: "lockMember", labelKey: "members.lock", when: { field: "locked", equals: false } },
        { kind: "operation", operation: "unlockMember", labelKey: "members.unlock", when: { field: "locked", equals: true } },
        { kind: "operation", operation: "removeMember", labelKey: "members.remove", tone: "danger", when: { field: "locked", equals: false } },
      ];
      return { labelKey: "common.operation", minWidth: 220, maxVisible: 3, items };
    });

    const selectedOrg = computed(() => state.values.value.selectedOrg ?? null);
    const unitDialog = computed(() => {
      const value = state.values.value.unitDialog;
      return value === "create" || value === "edit" ? value : "";
    });
    const addMemberDialog = computed(() => state.values.value.addMemberDialog === true);
    const addingMember = computed(() => state.values.value.addingMember ?? null);
    const addingMemberUserId = computed(() => {
      const value = state.values.value.addingMemberUserId;
      return typeof value === "string" && value.length > 0 ? value : "";
    });
    const positionDialog = computed(() => {
      const value = state.values.value.positionDialog;
      return value === "create" || value === "edit" ? value : "";
    });
    const editingPosition = computed(() => state.values.value.editingPosition ?? null);
    const editingGrant = computed(() => state.values.value.editingGrant ?? null);

    const hasUnits = computed(() => Boolean(selectedOrg.value));

    const activeTab = computed(() => {
      const value = state.values.value.tab;
      return value === "positions" || value === "grants" ? value : "members";
    });

    const tabOptions = computed(() => [
      { value: "members", label: t("tabs.members") },
      { value: "positions", label: t("tabs.positions") },
      { value: "grants", label: t("tabs.grants") },
    ]);

    function setTab(value) {
      state.set("tab", value === "positions" || value === "grants" ? value : "members");
    }

    function clearSelectedOrg() {
      state.set("selectedOrg", null);
    }

    // Sync scalar userId parameter for the declared add-member OperationButton.
    watch(
      addingMember,
      (picked) => {
        const nextId = typeof picked?.primaryKey === "string" && picked.primaryKey.length > 0 ? picked.primaryKey : null;
        if ((state.values.value.addingMemberUserId ?? null) !== nextId) {
          state.set("addingMemberUserId", nextId);
        }
      },
      { immediate: true, flush: "sync" },
    );

    const canSubmitAddMember = computed(() => Boolean(selectedOrg.value && addingMemberUserId.value));

    function closeUnitDialogImmediate() {
      state.set("unitDialog", "");
    }

    function closePositionDialogImmediate() {
      state.setState({ positionDialog: "", editingPosition: null });
    }

    function closeGrantDialogImmediate() {
      state.set("editingGrant", null);
    }

    const unitDialogBack = usePanelBack(
      () => unitDialog.value !== "",
      closeUnitDialogImmediate,
      { pushHistory: false, forms: ["createUnitForm", "editUnitForm"] },
    );
    const positionDialogBack = usePanelBack(
      () => positionDialog.value !== "",
      closePositionDialogImmediate,
      { pushHistory: false, forms: ["createPositionForm", "editPositionForm"] },
    );
    const grantDialogBack = usePanelBack(
      () => Boolean(editingGrant.value),
      closeGrantDialogImmediate,
      { pushHistory: false, forms: ["grantForm"] },
    );

    const unitDialogOpen = computed(() => unitDialog.value !== "");
    const activeUnitFormSlot = computed(() => {
      if (unitDialog.value === "create") return "createUnitForm";
      if (unitDialog.value === "edit" && selectedOrg.value) return "editUnitForm";
      return null;
    });
    const unitDraft = usePanelFormDraft(activeUnitFormSlot, { when: unitDialogOpen });
    const unitSaving = computed(() => Boolean(unitDraft.value?.saving));
    async function handleUnitDialogClose(done) {
      if (unitSaving.value) return;
      if (await unitDialogBack.back()) done();
    }

    const addMemberDialogOpen = computed({
      get: () => addMemberDialog.value,
      set: (open) => {
        if (!open) {
          state.setState({ addMemberDialog: false, addingMember: null, addingMemberUserId: null });
        }
      },
    });

    const positionDialogOpen = computed(() => positionDialog.value !== "");
    const activePositionFormSlot = computed(() => {
      if (positionDialog.value === "create" && selectedOrg.value) return "createPositionForm";
      if (positionDialog.value === "edit" && editingPosition.value) return "editPositionForm";
      return null;
    });
    const positionDraft = usePanelFormDraft(activePositionFormSlot, { when: positionDialogOpen });
    const positionSaving = computed(() => Boolean(positionDraft.value?.saving));
    async function handlePositionDialogClose(done) {
      if (positionSaving.value) return;
      if (await positionDialogBack.back()) done();
    }

    const grantDialogOpen = computed(() => Boolean(editingGrant.value));
    const activeGrantFormSlot = computed(() => (editingGrant.value ? "grantForm" : null));
    const grantDraft = usePanelFormDraft(activeGrantFormSlot, { when: grantDialogOpen });
    const grantSaving = computed(() => Boolean(grantDraft.value?.saving));
    async function handleGrantDialogClose(done) {
      if (grantSaving.value) return;
      if (await grantDialogBack.back()) done();
    }

    // When switching organizations, close org-scoped dialogs unless explicitly patched in the same state update.
    watch(
      () => selectedOrg.value?.primaryKey ?? null,
      (nextId, prevId) => {
        if (prevId === undefined || nextId === prevId) return;
        const patched = state.lastPatchedKeys;
        const patch = {};
        if (addMemberDialog.value && !patched.has("addMemberDialog")) {
          patch.addMemberDialog = false;
          patch.addingMember = null;
          patch.addingMemberUserId = null;
        }
        if (positionDialog.value !== "" && !patched.has("positionDialog")) {
          patch.positionDialog = "";
          patch.editingPosition = null;
        }
        if (editingGrant.value && !patched.has("editingGrant")) {
          patch.editingGrant = null;
        }
        if (Object.keys(patch).length > 0) state.setState(patch);
      },
    );

    function openCreateUnit() {
      state.setState({
        createParentId: selectedOrg.value?.primaryKey ?? "",
        unitDialog: "create",
      });
    }

    function openEditUnit() {
      if (!selectedOrg.value) return;
      state.set("unitDialog", "edit");
    }

    function closeUnitDialog() {
      closeUnitDialogImmediate();
    }

    function onUnitCreated(saved) {
      const key = saved?.primaryKey ?? saved?.id ?? null;
      const nextOrg = typeof key === "string" && key.length > 0 ? { className: ORG_UNIT, primaryKey: key } : selectedOrg.value;
      state.setState({
        unitDialog: "",
        ...(nextOrg ? { selectedOrg: nextOrg } : {}),
      });
    }

    function onUnitUpdated() {
      state.set("unitDialog", "");
    }

    function onOrgHeaderDone(operation, outcome) {
      if (operation === "delete" && outcome?.kind === "success") {
        state.setState({
          unitDialog: "",
          addMemberDialog: false,
          addingMember: null,
          addingMemberUserId: null,
          positionDialog: "",
          editingPosition: null,
          editingGrant: null,
        });
      }
    }

    function onOrgDeleteDone(outcome) {
      onOrgHeaderDone("delete", outcome);
    }

    function openAddMember() {
      if (!selectedOrg.value) return;
      state.setState({ addMemberDialog: true, addingMember: null, addingMemberUserId: null });
    }

    function closeAddMember() {
      state.setState({ addMemberDialog: false, addingMember: null, addingMemberUserId: null });
    }

    function onMemberAdded(outcome) {
      if (outcome?.kind === "success") {
        closeAddMember();
      }
    }

    function openCreatePosition() {
      if (!selectedOrg.value) return;
      state.setState({ positionDialog: "create", editingPosition: null });
    }

    function openEditPosition(ref) {
      if (!ref?.primaryKey) return;
      state.setState({
        positionDialog: "edit",
        editingPosition: { className: ORG_POSITION, primaryKey: ref.primaryKey },
      });
    }

    function closePositionDialog() {
      closePositionDialogImmediate();
    }

    function onPositionSaved() {
      state.setState({ positionDialog: "", editingPosition: null });
    }

    function openGrantDialog(grantKey) {
      if (!grantKey) return;
      state.set("editingGrant", { className: ORG_GRANT, primaryKey: grantKey });
    }

    function closeGrantDialog() {
      closeGrantDialogImmediate();
    }

    function onGrantSaved() {
      state.set("editingGrant", null);
    }

    function onMemberNavigate(ref) {
      if (!ref?.primaryKey) return;
      if (ref.className === ORG_POSITION) {
        openEditPosition(ref);
      }
    }

    // A member's effective permissions have one place: the member detail page, on its roles-and-organizations tab.
    function onMemberRowAction(payload) {
      if (payload?.id !== "viewPermissions") return;
      const userId = extractMembershipUserId(payload.ref?.primaryKey);
      if (!userId) return;
      void ctx.navigate(panelAddress(state.values.value.memberDetailPath, { selected: userId, tab: "roles" }));
    }

    // Grant keys are `subtree:<org>`, `organization:<org>` or `position:<position>`; an inherited row is edited in
    // the organization that gives it.
    function onGrantRowAction(payload) {
      const key = payload?.ref?.primaryKey;
      if (typeof key !== "string") return;
      if (payload.id === "editGrant") {
        openGrantDialog(key);
      } else if (payload.id === "goToSource") {
        state.setState({ selectedOrg: { className: ORG_UNIT, primaryKey: key.slice(key.indexOf(":") + 1) }, tab: "grants" });
      }
    }

    function onPositionRowAction(payload) {
      if (!payload?.ref?.primaryKey) return;
      if (payload.id === "editPosition") {
        openEditPosition(payload.ref);
      } else if (payload.id === "setPermissions") {
        openGrantDialog(`position:${payload.ref.primaryKey}`);
      }
    }

    return {
      t,
      selectedOrg,
      hasUnits,
      activeTab,
      tabOptions,
      setTab,
      clearSelectedOrg,
      unitDialog,
      unitDialogOpen,
      unitSaving,
      handleUnitDialogClose,
      addMemberDialogOpen,
      canSubmitAddMember,
      positionDialog,
      positionDialogOpen,
      positionSaving,
      handlePositionDialogClose,
      editingPosition,
      grantDialogOpen,
      grantSaving,
      handleGrantDialogClose,
      editingGrant,
      refresh: () => instance.refreshObjects(),
      openCreateUnit,
      openEditUnit,
      closeUnitDialog,
      onUnitCreated,
      onUnitUpdated,
      onOrgHeaderDone,
      onOrgDeleteDone,
      openAddMember,
      closeAddMember,
      onMemberAdded,
      openCreatePosition,
      openEditPosition,
      closePositionDialog,
      onPositionSaved,
      closeGrantDialog,
      onGrantSaved,
      onMemberNavigate,
      onMemberRowAction,
      memberRowActions,
      onGrantRowAction,
      onPositionRowAction,
    };
  },
});
