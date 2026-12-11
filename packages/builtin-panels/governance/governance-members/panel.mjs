import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
} from "@ontomato/sdk/panel";

/*
 * Built-in governance members catalog panel: full-width table backed by platform:User.query with
 * cross-page multi-select batch removal, batch API key generation/export (delegated to the platform's
 * inspectImpact confirmation and unified SecretDeliveryDialog), row actions for password reset,
 * API key lifecycle and domain removal, plus create-member and add-existing-account modals.
 */

await mountPanel({
  setup() {
    const panel = usePanelContext();
    const { instance, navigate, notify, t } = panel;
    const state = instance.state.values;
    const detailPath = computed(() => (typeof state.value.detailPath === "string" ? state.value.detailPath : ""));
    const roleDetailPath = computed(() => (typeof state.value.roleDetailPath === "string" ? state.value.roleDetailPath : ""));

    const creating = computed(() => state.value.creating === true);
    const addingMember = computed(() => state.value.addingMember === true);
    const batchApiKeyDialog = computed(() => state.value.batchApiKeyDialog === true);
    const inspectPolicy = computed(() => (typeof state.value.inspectPolicy === "string" ? state.value.inspectPolicy : ""));

    const draftSearch = ref(typeof state.value.search === "string" ? state.value.search : "");
    watch(
      () => (typeof state.value.search === "string" ? state.value.search : ""),
      (next) => {
        if (draftSearch.value !== next) draftSearch.value = next;
      },
    );

    function applySearch() {
      const next = typeof draftSearch.value === "string" ? draftSearch.value.trim() : "";
      const current = typeof state.value.search === "string" ? state.value.search : "";
      if (next === current) {
        instance.refreshObjects();
        return;
      }
      instance.state.set("search", next);
    }

    const checked = computed(() => (Array.isArray(state.value.checked) ? state.value.checked : []));
    const checkedCount = computed(() => checked.value.length);
    const checkedKeys = computed(() =>
      checked.value
        .map((ref) => (ref && typeof ref === "object" && typeof ref.primaryKey === "string" ? ref.primaryKey : ""))
        .filter((key) => key.length > 0),
    );

    const addAccountKey = computed(() => state.value.addAccount?.primaryKey ?? "");
    const addRoles = computed(() => (Array.isArray(state.value.addRoles) ? state.value.addRoles : []));

    const createDraft = usePanelFormDraft("createForm", { when: creating });
    const createUserOp = usePanelOperation("createForm", "save", { entry: false });
    const assignRolesOp = usePanelOperation("assignRolesForm", "save", { entry: false });
    const addMemberOp = usePanelOperation("addMemberSubmit", "addMember", { entry: false });
    const batchApiKeyOp = usePanelOperation("batchApiKeySubmit", "issueApiKeyBatch", { entry: false });
    const addMemberBusy = computed(() => addMemberOp.running?.value === true || addMemberOp.dispatching?.value === true);
    const batchApiKeyBusy = computed(() => batchApiKeyOp.running?.value === true || batchApiKeyOp.dispatching?.value === true);
    function unavailableReasonOf(handle, name) {
      if (handle.state.value.status !== "ready") return "";
      const reason = handle.state.value.value?.[name]?.unavailable?.reason;
      return typeof reason === "string" ? reason.trim() : "";
    }
    const createUserUnavailableReason = computed(() => unavailableReasonOf(createUserOp, "save"));
    const addMemberUnavailableReason = computed(() => unavailableReasonOf(addMemberOp, "addMember"));
    const assignRolesUnavailableReason = computed(
      () => unavailableReasonOf(assignRolesOp, "save") || createUserUnavailableReason.value,
    );
    const batchApiKeyUnavailableReason = computed(() => unavailableReasonOf(batchApiKeyOp, "issueApiKeyBatch"));
    const listRowActionAvailability = computed(() =>
      assignRolesUnavailableReason.value
        ? { assignRoles: { disabled: true, reason: assignRolesUnavailableReason.value } }
        : {},
    );

    // Keep scalar roleIds state synchronized with checked platform:Role refs for users.addMember.
    watch(
      addRoles,
      (roles) => {
        const nextIds = roles
          .map((ref) => (ref && typeof ref === "object" && typeof ref.primaryKey === "string" ? ref.primaryKey : ""))
          .filter((key) => key.length > 0);
        const current = Array.isArray(state.value.addRoleIds) ? state.value.addRoleIds : [];
        if (current.length !== nextIds.length || current.some((id, index) => id !== nextIds[index])) {
          instance.state.set("addRoleIds", nextIds.length > 0 ? nextIds : null);
        }
      },
      { immediate: true },
    );

    const batchScopeModel = computed({
      get: () => (state.value.batchApiKeyScope === "selected" && checkedCount.value > 0 ? "selected" : "all"),
      set: (value) => {
        const scope = value === "selected" && checkedCount.value > 0 ? "selected" : "all";
        instance.state.setState({
          batchApiKeyScope: scope,
          batchApiKeyUserIds: scope === "selected" ? checkedKeys.value : null,
        });
      },
    });

    const batchRegenerateModel = computed({
      get: () => state.value.batchApiKeyRegenerate === true,
      set: (value) => {
        instance.state.set("batchApiKeyRegenerate", Boolean(value));
      },
    });

    // Keep batchApiKeyUserIds synchronized while batch dialog is open in "selected" scope.
    watch(
      [batchApiKeyDialog, () => state.value.batchApiKeyScope, checkedKeys],
      ([open, rawScope, keys]) => {
        if (!open) return;
        const scope = rawScope === "selected" && keys.length > 0 ? "selected" : "all";
        const desiredIds = scope === "selected" ? keys : null;
        const currentIds = Array.isArray(state.value.batchApiKeyUserIds) ? state.value.batchApiKeyUserIds : null;
        const idsDiffer =
          (desiredIds === null) !== (currentIds === null)
          || (desiredIds !== null
            && currentIds !== null
            && (desiredIds.length !== currentIds.length || desiredIds.some((id, idx) => id !== currentIds[idx])));
        if (rawScope !== scope || idsDiffer) {
          instance.state.setState({
            batchApiKeyScope: scope,
            batchApiKeyUserIds: desiredIds,
          });
        }
      },
      { immediate: true },
    );

    const batchApiKeySubmitDisabled = computed(
      () => batchScopeModel.value === "selected" && checkedCount.value === 0,
    );

    function openDetail(ref, tab) {
      if (!ref?.primaryKey) return;
      const params = {
        selected: ref.primaryKey,
        ...(tab && { tab }),
        ...(inspectPolicy.value && { inspectPolicy: inspectPolicy.value }),
      };
      void navigate(panelAddress(detailPath.value, params));
    }

    const assigningRoles = computed(() => state.value.assigningRoles === true);
    const assignRolesDraft = usePanelFormDraft("assignRolesForm", { when: assigningRoles });
    function onRowAction({ id, ref }) {
      if (id === "assignRoles" && ref?.primaryKey) {
        if (assignRolesUnavailableReason.value) return;
        instance.state.setState({ assigningMember: { className: "platform:User", primaryKey: ref.primaryKey }, assigningRoles: true });
      }
    }
    function closeAssignRoles() { instance.state.setState({ assigningMember: null, assigningRoles: false }); }
    const assignRolesBack = usePanelBack(() => assigningRoles.value, closeAssignRoles, {
      pushHistory: false,
      forms: "assignRolesForm",
    });
    async function beforeCloseAssignRoles(done) {
      if (assignRolesDraft.value?.saving) return;
      if (await assignRolesBack.back()) done();
    }
    function requestCloseAssignRoles() {
      if (assignRolesDraft.value?.saving) return;
      void assignRolesBack.back();
    }
    function onAssignRolesDialogModelChange(open) {
      if (!open && assigningRoles.value) requestCloseAssignRoles();
    }
    function saveAssignRoles() { assignRolesDraft.value?.save(); }
    function onAssignRolesSaved() { closeAssignRoles(); }
    function openRoleDetail(ref) {
      void navigate(panelAddress(roleDetailPath.value, { selected: ref.primaryKey }));
    }
    function onListNavigate(ref, columnKey) {
      if (columnKey === "roles" && ref.className === "platform:Role") openRoleDetail(ref);
    }

    function startCreate() {
      if (createUserUnavailableReason.value) return;
      instance.state.setState({
        creating: true,
        addingMember: false,
        batchApiKeyDialog: false,
      });
    }

    function closeCreateImmediate() {
      instance.state.set("creating", false);
    }

    const createBack = usePanelBack(() => creating.value, closeCreateImmediate, {
      pushHistory: false,
      forms: "createForm",
    });

    function requestCloseCreate() {
      if (createDraft.value?.saving) return;
      void createBack.back();
    }

    function beforeCloseCreate() {
      if (createDraft.value?.saving) return;
      requestCloseCreate();
    }

    function onCreateDialogModelChange(open) {
      if (!open && creating.value && !createDraft.value?.saving) requestCloseCreate();
    }

    function saveCreate() {
      createDraft.value?.save();
    }

    function onCreateSaved() {
      closeCreateImmediate();
      notify({ kind: "success", text: t("create.saved") });
    }

    function openAddMember() {
      if (addMemberUnavailableReason.value) return;
      instance.state.setState({
        addingMember: true,
        addAccount: null,
        addLoginCode: null,
        addRoles: null,
        addRoleIds: null,
        creating: false,
        batchApiKeyDialog: false,
      });
    }

    function closeAddMember() {
      if (addMemberBusy.value) return;
      instance.state.setState({
        addingMember: false,
        addAccount: null,
        addLoginCode: null,
        addRoles: null,
        addRoleIds: null,
      });
    }

    usePanelBack(() => addingMember.value, closeAddMember, { pushHistory: false });

    function beforeCloseAddMember() {
      if (addMemberBusy.value) return;
      closeAddMember();
    }

    function onAddMemberDialogModelChange(open) {
      if (!open && addingMember.value && !addMemberBusy.value) closeAddMember();
    }

    function onAddMemberDone(outcome) {
      if (outcome?.kind !== "success") return;
      closeAddMember();
      notify({ kind: "success", text: t("addMember.added") });
    }

    function openBatchApiKey() {
      if (batchApiKeyUnavailableReason.value) return;
      const initialScope = checkedCount.value > 0 ? "selected" : "all";
      instance.state.setState({
        batchApiKeyDialog: true,
        batchApiKeyScope: initialScope,
        batchApiKeyUserIds: initialScope === "selected" ? checkedKeys.value : null,
        batchApiKeyRegenerate: false,
        creating: false,
        addingMember: false,
      });
    }

    function closeBatchApiKey() {
      if (batchApiKeyBusy.value) return;
      instance.state.setState({
        batchApiKeyDialog: false,
        batchApiKeyUserIds: null,
      });
    }

    usePanelBack(() => batchApiKeyDialog.value, closeBatchApiKey, { pushHistory: false });

    function beforeCloseBatchApiKey() {
      if (batchApiKeyBusy.value) return;
      closeBatchApiKey();
    }

    function onBatchApiKeyDialogModelChange(open) {
      if (!open && batchApiKeyDialog.value && !batchApiKeyBusy.value) closeBatchApiKey();
    }

    function onBatchApiKeyDone(outcome) {
      if (outcome?.kind !== "success") return;
      closeBatchApiKey();
    }

    return {
      t,
      creating,
      addingMember,
      batchApiKeyDialog,
      draftSearch,
      applySearch,
      checkedCount,
      assigningRoles,
      assignRolesDraft,
      addAccountKey,
      createDraft,
      addMemberBusy,
      batchApiKeyBusy,
      batchScopeModel,
      batchRegenerateModel,
      createUserUnavailableReason,
      addMemberUnavailableReason,
      assignRolesUnavailableReason,
      batchApiKeyUnavailableReason,
      listRowActionAvailability,
      batchApiKeySubmitDisabled,
      openDetail,
      onRowAction,
      startCreate,
      requestCloseCreate,
      beforeCloseCreate,
      onCreateDialogModelChange,
      closeCreateImmediate,
      saveCreate,
      onCreateSaved,
      openAddMember,
      closeAddMember,
      beforeCloseAddMember,
      onAddMemberDialogModelChange,
      onAddMemberDone,
      openBatchApiKey,
      closeBatchApiKey,
      beforeCloseBatchApiKey,
      onBatchApiKeyDialogModelChange,
      onBatchApiKeyDone,
      closeAssignRoles,
      beforeCloseAssignRoles,
      requestCloseAssignRoles,
      onAssignRolesDialogModelChange,
      saveAssignRoles,
      onAssignRolesSaved,
      openRoleDetail,
      onListNavigate,
    };
  },
});
