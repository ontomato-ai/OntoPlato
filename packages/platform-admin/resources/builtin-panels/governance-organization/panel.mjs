import { computed, ref, watch } from "vue";
import { mountPanel, usePanelBack, usePanelContext, usePanelFormDraft } from "@ontomato/sdk/panel";

const ORG_UNIT = "platform:OrgUnit";
const ORG_POSITION = "platform:OrgPosition";
const ORG_GRANT = "platform:OrgGrant";
const USER = "platform:User";

function extractMembershipUserId(membershipKey) {
  if (typeof membershipKey !== "string") return "";
  const sep = membershipKey.indexOf(":");
  if (sep <= 0 || sep >= membershipKey.length - 1) return "";
  return membershipKey.slice(sep + 1);
}

function formatRuleText(raw) {
  const text = typeof raw === "string" ? raw : String(raw ?? "");
  try {
    return JSON.stringify(JSON.parse(text), null, 2);
  } catch {
    return text;
  }
}

function parseColumnDetail(raw) {
  const text = typeof raw === "string" ? raw : String(raw ?? "");
  const match = text.match(/^(.*?)\s*·\s*([012])\s*—\s*(.+)$/);
  if (!match) {
    return { text, title: text, type: "info", effect: "light" };
  }
  const [, name, level, status] = match;
  const label = name.trim();
  const statusText = status.trim();
  if (level === "1") {
    return { text: label, title: text, type: "primary", effect: "light" };
  }
  if (level === "2") {
    return { text: `${label} · ${statusText}`, title: text, type: "warning", effect: "light" };
  }
  return { text: `${label} · ${statusText}`, title: text, type: "info", effect: "plain" };
}

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance } = ctx;
    const { state } = instance;
    const t = ctx.t ?? ((key) => key);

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
    const grantDialog = computed(() => {
      const value = state.values.value.grantDialog;
      return value === "roles" || value === "scopes" ? value : "";
    });
    const editingGrant = computed(() => state.values.value.editingGrant ?? null);
    const permissionUser = computed(() => state.values.value.permissionUser ?? null);

    const hasUnits = computed(() => Boolean(selectedOrg.value));

    const ruleDialogOpen = ref(false);
    const formattedRowRules = ref([]);

    const activeTab = computed(() => {
      const value = state.values.value.tab;
      return value === "positions" || value === "orgPermissions" ? value : "members";
    });

    const tabOptions = computed(() => [
      { value: "members", label: t("tabs.members") },
      { value: "positions", label: t("tabs.positions") },
      { value: "orgPermissions", label: t("tabs.orgPermissions") },
    ]);

    function setTab(value) {
      state.set("tab", value === "positions" || value === "orgPermissions" ? value : "members");
    }

    function clearSelectedOrg() {
      state.set("selectedOrg", null);
    }

    const activePermissionTab = computed({
      get: () => {
        const value = state.values.value.permissionTab;
        return value === "orgShares" || value === "api" || value === "data" ? value : "overview";
      },
      set: (value) => {
        const next = value === "orgShares" || value === "api" || value === "data" ? value : "overview";
        state.set("permissionTab", next);
      },
    });

    const permissionTabOptions = computed(() => [
      { value: "overview", label: t("permissions.tabOverview") },
      { value: "orgShares", label: t("permissions.tabOrgShares") },
      { value: "api", label: t("permissions.tabApi") },
      { value: "data", label: t("permissions.tabData") },
    ]);

    const activePermissionDataScope = computed({
      get: () => {
        const value = state.values.value.permissionDataScope;
        return value === "subject" || value === "managed" ? value : "effective";
      },
      set: (value) => {
        const next = value === "subject" || value === "managed" ? value : "effective";
        state.set("permissionDataScope", next);
      },
    });

    const permissionDataScopeOptions = computed(() => [
      { value: "effective", label: t("permissions.dataScopeEffective") },
      { value: "subject", label: t("permissions.dataScopeSubject") },
      { value: "managed", label: t("permissions.dataScopeManaged") },
    ]);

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
      state.setState({ grantDialog: "", editingGrant: null });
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
      () => grantDialog.value !== "",
      closeGrantDialogImmediate,
      { pushHistory: false, forms: ["grantRolesForm", "grantScopesForm"] },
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

    const grantDialogOpen = computed(() => grantDialog.value !== "");
    const activeGrantFormSlot = computed(() => {
      if (grantDialog.value === "roles" && editingGrant.value) return "grantRolesForm";
      if (grantDialog.value === "scopes" && editingGrant.value) return "grantScopesForm";
      return null;
    });
    const grantDraft = usePanelFormDraft(activeGrantFormSlot, { when: grantDialogOpen });
    const grantSaving = computed(() => Boolean(grantDraft.value?.saving));
    async function handleGrantDialogClose(done) {
      if (grantSaving.value) return;
      if (await grantDialogBack.back()) done();
    }

    const permissionDialogOpen = computed({
      get: () => Boolean(permissionUser.value),
      set: (open) => {
        if (!open) closePermissions();
      },
    });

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
        if (grantDialog.value !== "" && !patched.has("grantDialog")) {
          patch.grantDialog = "";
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
          grantDialog: "",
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

    function openGrantDialog(ref, mode) {
      if (!ref?.primaryKey) return;
      state.setState({
        grantDialog: mode === "scopes" ? "scopes" : "roles",
        editingGrant: { className: ORG_GRANT, primaryKey: ref.primaryKey },
      });
    }

    function closeGrantDialog() {
      closeGrantDialogImmediate();
    }

    function onGrantSaved() {
      state.setState({ grantDialog: "", editingGrant: null });
    }

    function openPermissions(userRef) {
      if (!userRef?.primaryKey) return;
      state.setState({
        permissionUser: { className: USER, primaryKey: userRef.primaryKey },
        permissionTab: "overview",
        permissionDataScope: "effective",
      });
    }

    function closePermissions() {
      ruleDialogOpen.value = false;
      formattedRowRules.value = [];
      state.setState({
        permissionUser: null,
        permissionTab: "overview",
        permissionDataScope: "effective",
      });
    }

    function openRuleDialog(rules) {
      formattedRowRules.value = Array.isArray(rules) ? rules.map(formatRuleText) : [];
      ruleDialogOpen.value = true;
    }

    function closeRuleDialog() {
      ruleDialogOpen.value = false;
    }

    function onRuleDialogChange(open) {
      if (!open) closeRuleDialog();
    }

    function parseColumnDetails(items) {
      return Array.isArray(items) ? items.map(parseColumnDetail) : [];
    }

    function onMemberNavigate(ref) {
      if (!ref?.primaryKey) return;
      if (ref.className === ORG_POSITION) {
        openEditPosition(ref);
      }
    }

    function onMemberRowAction(payload) {
      if (payload?.id !== "viewPermissions") return;
      const userId = extractMembershipUserId(payload.ref?.primaryKey);
      if (userId) openPermissions({ className: USER, primaryKey: userId });
    }

    function onCommonGrantRowAction(payload) {
      if (!payload?.ref?.primaryKey) return;
      if (payload.id === "setRoles") {
        openGrantDialog(payload.ref, "roles");
      } else if (payload.id === "setScopes") {
        openGrantDialog(payload.ref, "scopes");
      }
    }

    function onPositionRowAction(payload) {
      if (!payload?.ref?.primaryKey) return;
      if (payload.id === "editPosition") {
        openEditPosition(payload.ref);
      } else if (payload.id === "setRoles") {
        openGrantDialog({ className: ORG_GRANT, primaryKey: `position:${payload.ref.primaryKey}` }, "roles");
      } else if (payload.id === "setScopes") {
        openGrantDialog({ className: ORG_GRANT, primaryKey: `position:${payload.ref.primaryKey}` }, "scopes");
      }
    }

    function goToPolicies() {
      closePermissions();
      void ctx.navigate(state.values.value.policiesPath);
    }

    return {
      t,
      selectedOrg,
      hasUnits,
      activeTab,
      tabOptions,
      setTab,
      clearSelectedOrg,
      activePermissionTab,
      permissionTabOptions,
      activePermissionDataScope,
      permissionDataScopeOptions,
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
      grantDialog,
      grantDialogOpen,
      grantSaving,
      handleGrantDialogClose,
      editingGrant,
      permissionUser,
      permissionDialogOpen,
      ruleDialogOpen,
      formattedRowRules,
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
      closePermissions,
      openRuleDialog,
      closeRuleDialog,
      onRuleDialogChange,
      parseColumnDetails,
      onMemberNavigate,
      onMemberRowAction,
      onCommonGrantRowAction,
      onPositionRowAction,
      goToPolicies,
    };
  },
});
