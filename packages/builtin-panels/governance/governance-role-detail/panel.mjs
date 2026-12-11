import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  provideEntryTargets,
  useCanOpenEntry,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
  usePanelOutput,
} from "@ontomato/sdk/panel";

/*
 * Built-in governance role detail panel: full-width detail view for one platform:Role with
 * deep-linked `selected`, `tab`, and `accessCategory`, header metadata modal (name & description
 * only), `···` overflow delete, reserved domain-member read-only enforcement, and four single-level
 * tabs (Permission policies, Members, Workflow steps, Permission summary).
 */

const ACCESS_CATEGORIES = [
  { key: "entry", countOutput: "entryCount" },
  { key: "systemInterface", countOutput: "systemInterfaceCount" },
  { key: "object", countOutput: "objectCount" },
  { key: "businessData", countOutput: "businessDataCount" },
  { key: "workflowStep", countOutput: "workflowStepCount" },
];
const ACCESS_CATEGORY_KEYS = new Set(ACCESS_CATEGORIES.map((item) => item.key));

function isWriteSuccess(answer) {
  return (
    answer?.decision === "confirm" &&
    answer?.response?.kind === "dispatched" &&
    answer?.response?.outcome?.kind === "success"
  );
}

function writeOutcomeError(answer, fallback) {
  const outcome = answer?.response?.outcome;
  if (outcome && outcome.kind !== "success" && outcome.message) {
    return outcome.message;
  }
  return fallback;
}

function operationDescriptor(handle, name) {
  return handle.state.value.status === "ready" ? (handle.state.value.value?.[name] ?? null) : null;
}

function isOperationVisible(handle, name) {
  const desc = operationDescriptor(handle, name);
  if (!desc) return false;
  return !desc.unavailable || desc.unavailable.code === "MANAGEMENT_FORBIDDEN";
}

function operationUnavailableReason(handle, name) {
  const unavailable = operationDescriptor(handle, name)?.unavailable;
  return unavailable?.code === "MANAGEMENT_FORBIDDEN" && typeof unavailable.reason === "string"
    ? unavailable.reason.trim()
    : "";
}

await mountPanel({
  setup() {
    const { instance, navigate, navigateBack, notify, t } = usePanelContext();
    const state = instance.state.values;
    const canOpenEntry = useCanOpenEntry();
    provideEntryTargets(() => ({
      "platform:PermissionPolicy": state.value.policyDetailPath,
      "platform:User": state.value.memberDetailPath,
      "platform:Role": state.value.detailPath,
    }));
    const policyDetailPath = computed(() => state.value.policyDetailPath ?? "");
    const memberDetailPath = computed(() => state.value.memberDetailPath ?? "");
    const canOpenPolicyDetail = computed(() => canOpenEntry(policyDetailPath.value));
    const canOpenMemberDetail = computed(() => canOpenEntry(memberDetailPath.value));

    const selected = computed(() => state.value.selected ?? null);
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");

    const activeTab = computed(() => {
      const value = state.value.tab;
      return value === "members" || value === "workflowSteps" || value === "summary" ? value : "policies";
    });
    function setTab(nextTab) {
      if (activeTab.value === nextTab) return;
      instance.state.set("tab", nextTab);
    }

    const accessCategory = computed(() => {
      const value = state.value.accessCategory;
      return typeof value === "string" && ACCESS_CATEGORY_KEYS.has(value) ? value : ACCESS_CATEGORIES[0].key;
    });
    function setAccessCategory(nextCategory) {
      if (!ACCESS_CATEGORY_KEYS.has(nextCategory) || accessCategory.value === nextCategory) return;
      instance.state.set("accessCategory", nextCategory);
    }

    const headerStatus = usePanelOutput("headerTitle", "status");
    const headerError = usePanelOutput("headerTitle", "errorMessage");
    const detailStatus = computed(() => {
      if (!selectedKey.value) return "empty";
      return headerStatus.value ?? "loading";
    });
    const detailReady = computed(() => detailStatus.value === "ready");
    const detailErrorText = computed(() => headerError.value || t("panel.loadFailed"));

    const policiesTotal = usePanelOutput("rolePoliciesList", "total");
    const membersTotal = usePanelOutput("roleMembersList", "total");
    const workflowStepsTotal = usePanelOutput("roleWorkflowStepsList", "total");
    const summaryTotal = usePanelOutput("effectiveAccessCounts", "totalCount");
    const categoryCountOutputs = Object.fromEntries(
      ACCESS_CATEGORIES.map(({ key, countOutput }) => [key, usePanelOutput("effectiveAccessCounts", countOutput)]),
    );
    const categoryOptions = computed(() =>
      ACCESS_CATEGORIES.map(({ key }) => {
        const count = categoryCountOutputs[key].value;
        const label = t(`roleDetail.category.${key}`);
        return {
          value: key,
          label: typeof count === "number" ? t("roleDetail.categoryOption", { category: label, count }) : label,
        };
      }),
    );

    watch(
      selectedKey,
      (nextKey, prevKey) => {
        if (prevKey && nextKey !== prevKey) {
          instance.state.set("accessCategory", ACCESS_CATEGORIES[0].key);
        }
      },
      { flush: "sync" },
    );

    const editMetaOp = usePanelOperation("editMetaForm", "save", { entry: false });
    const addPoliciesOp = usePanelOperation("roleAssignments", "addPolicies", { entry: false });
    const removePoliciesOp = usePanelOperation("roleAssignments", "removePolicies", { entry: false });
    const addMembersOp = usePanelOperation("roleAssignments", "addMembers", { entry: false });
    const removeMembersOp = usePanelOperation("roleAssignments", "removeMembers", { entry: false });

    const canAddPolicies = computed(() => isOperationVisible(addPoliciesOp, "addPolicies"));
    const canRemovePolicies = computed(() => isOperationVisible(removePoliciesOp, "removePolicies"));
    const canAddMembers = computed(() => isOperationVisible(addMembersOp, "addMembers"));
    const canRemoveMembers = computed(() => isOperationVisible(removeMembersOp, "removeMembers"));
    const canEditMeta = computed(
      () => (canAddPolicies.value || canAddMembers.value) && isOperationVisible(editMetaOp, "save"),
    );

    const editMetaUnavailableReason = computed(() => operationUnavailableReason(editMetaOp, "save"));
    const addPoliciesUnavailableReason = computed(() => operationUnavailableReason(addPoliciesOp, "addPolicies"));
    const removePoliciesUnavailableReason = computed(() => operationUnavailableReason(removePoliciesOp, "removePolicies"));
    const addMembersUnavailableReason = computed(() => operationUnavailableReason(addMembersOp, "addMembers"));
    const removeMembersUnavailableReason = computed(() => operationUnavailableReason(removeMembersOp, "removeMembers"));

    const moreActionsOpen = ref(false);
    function closeMoreActions() {
      moreActionsOpen.value = false;
    }

    function requestGoBack() {
      void navigateBack(state.value.catalogPath);
    }

    function retry() {
      instance.refreshObjects();
    }

    // ---- Edit name & description modal ----
    const editingMeta = computed(() => state.value.editingMeta === true);
    const editMetaDraft = usePanelFormDraft("editMetaForm", { when: editingMeta });

    function closeEditMetaImmediate() {
      instance.state.set("editingMeta", false);
    }

    const editMetaBack = usePanelBack(
      () => editingMeta.value,
      closeEditMetaImmediate,
      { pushHistory: false, forms: ["editMetaForm"] },
    );

    function openEditMeta() {
      if (editMetaUnavailableReason.value) return;
      instance.state.set("editingMeta", true);
    }

    async function handleEditMetaClose(done) {
      if (editMetaDraft.value?.saving) return;
      if (await editMetaBack.back()) done();
    }

    function requestCloseEditMeta() {
      if (editMetaDraft.value?.saving) return;
      void editMetaBack.back();
    }

    function submitEditMeta() {
      editMetaDraft.value?.save();
    }

    function onMetaSaved() {
      closeEditMetaImmediate();
      notify({ kind: "success", text: t("roleDetail.metaSaved") });
    }

    // ---- Navigation from rows and reference cells ----
    function openPolicyRow(ref) {
      if (!canOpenPolicyDetail.value || !ref?.primaryKey) return;
      void navigate(panelAddress(state.value.policyDetailPath, { selected: ref.primaryKey }));
    }

    function openMemberRow(ref) {
      if (!canOpenMemberDetail.value || !ref?.primaryKey) return;
      void navigate(panelAddress(state.value.memberDetailPath, { selected: ref.primaryKey }));
    }

    function onListNavigate(ref) {
      if (!ref?.primaryKey) return;
      if (ref.className === "platform:PermissionPolicy") {
        void navigate(panelAddress(state.value.policyDetailPath, { selected: ref.primaryKey }));
      } else if (ref.className === "platform:User") {
        void navigate(panelAddress(state.value.memberDetailPath, { selected: ref.primaryKey }));
      } else if (ref.className === "platform:Role") {
        void navigate(panelAddress(state.value.detailPath, { selected: ref.primaryKey }));
      }
    }

    // ---- Add / remove policies ----
    const removingPolicyId = ref("");

    function openAddPolicies() {
      if (addPoliciesUnavailableReason.value) return;
      instance.state.setState({ addingPolicies: true, pickedPolicies: [] });
    }

    async function confirmAddPolicies() {
      const policyIds = state.value.pickedPolicies;
      if (!policyIds.length) return;
      const answer = await addPoliciesOp.run({ policyIds });
      if (isWriteSuccess(answer)) {
        instance.state.set("pickedPolicies", []);
        notify({ kind: "success", text: t("roleDetail.policiesAdded") });
      } else if (answer?.decision !== "cancel") {
        notify({ kind: "error", text: writeOutcomeError(answer, t("roleDetail.operationFailed")) });
      }
    }

    async function removeSinglePolicy(row) {
      if (!row?.primaryKey || removingPolicyId.value || removePoliciesUnavailableReason.value) return;
      removingPolicyId.value = row.primaryKey;
      try {
        const answer = await removePoliciesOp.run({ policyIds: [row.primaryKey] });
        if (isWriteSuccess(answer)) {
          notify({ kind: "success", text: t("roleDetail.policyRemoved") });
        } else if (answer?.decision !== "cancel") {
          notify({ kind: "error", text: writeOutcomeError(answer, t("roleDetail.operationFailed")) });
        }
      } finally {
        removingPolicyId.value = "";
      }
    }

    // ---- Add / remove members ----
    const removingMemberId = ref("");

    function openAddMembers() {
      if (addMembersUnavailableReason.value) return;
      instance.state.setState({ addingMembers: true, pickedMembers: [] });
    }

    async function confirmAddMembers() {
      const userIds = state.value.pickedMembers;
      if (!userIds.length) return;
      const answer = await addMembersOp.run({ userIds });
      if (isWriteSuccess(answer)) {
        instance.state.set("pickedMembers", []);
        notify({ kind: "success", text: t("roleDetail.membersAdded") });
      } else if (answer?.decision !== "cancel") {
        notify({ kind: "error", text: writeOutcomeError(answer, t("roleDetail.operationFailed")) });
      }
    }

    async function removeSingleMember(row) {
      if (!row?.primaryKey || removingMemberId.value || removeMembersUnavailableReason.value) return;
      removingMemberId.value = row.primaryKey;
      try {
        const answer = await removeMembersOp.run({ userIds: [row.primaryKey] });
        if (isWriteSuccess(answer)) {
          notify({ kind: "success", text: t("roleDetail.memberRemoved") });
        } else if (answer?.decision !== "cancel") {
          notify({ kind: "error", text: writeOutcomeError(answer, t("roleDetail.operationFailed")) });
        }
      } finally {
        removingMemberId.value = "";
      }
    }

    return {
      t,
      selectedKey,
      activeTab,
      setTab,
      detailStatus,
      detailReady,
      detailErrorText,
      policiesTotal,
      membersTotal,
      workflowStepsTotal,
      summaryTotal,
      accessCategory,
      setAccessCategory,
      categoryOptions,
      canEditMeta,
      canAddPolicies,
      canRemovePolicies,
      canAddMembers,
      canRemoveMembers,
      editMetaUnavailableReason,
      addPoliciesUnavailableReason,
      removePoliciesUnavailableReason,
      addMembersUnavailableReason,
      removeMembersUnavailableReason,
      moreActionsOpen,
      closeMoreActions,
      requestGoBack,
      retry,
      editingMeta,
      editMetaDraft,
      openEditMeta,
      handleEditMetaClose,
      requestCloseEditMeta,
      submitEditMeta,
      onMetaSaved,
      policyDetailPath,
      memberDetailPath,
      canOpenPolicyDetail,
      canOpenMemberDetail,
      openPolicyRow,
      openMemberRow,
      onListNavigate,
      removingPolicyId,
      openAddPolicies,
      confirmAddPolicies,
      removeSinglePolicy,
      removingMemberId,
      openAddMembers,
      confirmAddMembers,
      removeSingleMember,
    };
  },
});
