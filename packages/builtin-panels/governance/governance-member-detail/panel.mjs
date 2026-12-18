import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  provideEntryTargets,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
  usePanelOutput,
} from "@ontomato/sdk/panel";

/*
 * Built-in governance member detail panel: full-width detail entry with unsaved-edit guarded back
 * navigation, header quick operations (password reset, API key lifecycle, domain removal), a profile
 * tab, a roles-and-organization tab, and an effective-permissions tab. That last tab opens with the
 * entry access check of this member and then draws what he holds in the five categories the permission
 * pages share — entries, interfaces, objects, business data, and the work his roles take in workflow
 * steps — one category at a time, each row naming the roles and policies its right comes from.
 */

/** The order the permission pages show the categories in; the page opens on the first one. */
const ACCESS_CATEGORIES = [
  { key: "entry", countOutput: "entryCount" },
  { key: "systemInterface", countOutput: "systemInterfaceCount" },
  { key: "object", countOutput: "objectCount" },
  { key: "businessData", countOutput: "businessDataCount" },
  { key: "workflowStep", countOutput: "workflowStepCount" },
];
const ACCESS_CATEGORY_KEYS = new Set(ACCESS_CATEGORIES.map((item) => item.key));

const RELATIVE_SCOPE_KINDS = new Set([
  "initiated_by_self",
  "assigned_to_self",
  "self_organization",
  "self_subtree",
  "self_descendants",
]);
const DISTRIBUTION_RULES = new Set([
  "entry_entitlement",
  "object_entitlement",
  "unrestricted_standalone_actions",
]);
const DECISION_REASON_CODES = new Set([
  "ENTRY_FORBIDDEN",
  "OBJECT_FORBIDDEN",
  "PRIVATE_DRAFT",
  "CREATE_FORBIDDEN",
  "MANAGEMENT_FORBIDDEN",
  "ACTION_NOT_GRANTED",
  "ACTION_NOT_FOUND",
  "ACTION_SCOPE_UNVERIFIABLE",
  "ACTION_TARGET_OUT_OF_SCOPE",
  "CREDENTIAL_SCOPE",
  "DOMAIN_MISMATCH",
]);

function candidateKey(item) {
  return `${item.kind}:${item.id ?? ""}:${item.verb}`;
}

function unwrapReadJson(result) {
  if (!result || typeof result !== "object") return null;
  if (result.kind === "json" && result.value && typeof result.value === "object") return result.value;
  return result;
}

function isWriteSuccess(answer) {
  return (
    answer?.decision === "confirm" &&
    answer?.response?.kind === "dispatched" &&
    answer?.response?.outcome?.kind === "success"
  );
}

function writeOutcomeError(answer) {
  const outcome = answer?.response?.outcome;
  if (outcome && outcome.kind !== "success" && typeof outcome.message === "string" && outcome.message.trim()) {
    return outcome.message.trim();
  }
  return "";
}

function buildGrantScope(draft) {
  const kind = typeof draft?.kind === "string" ? draft.kind : "all";
  if (kind === "all") return { kind: "all" };
  if (!RELATIVE_SCOPE_KINDS.has(kind)) return null;
  const className = typeof draft?.className === "string" ? draft.className.trim() : "";
  const field = typeof draft?.field === "string" ? draft.field.trim() : "";
  if (!className || !field) return null;
  return { kind, className, field };
}

function errorMessage(error) {
  return error instanceof Error ? error.message : String(error);
}

await mountPanel({
  setup() {
    const { confirmLeaveUnsaved, instance, navigate, navigateBack, notify, t } = usePanelContext();
    const state = instance.state.values;
    provideEntryTargets(() => ({
      "platform:PermissionPolicy": state.value.policyDetailPath,
      "platform:Role": state.value.roleDetailPath,
      "platform:OrgUnit": state.value.organizationPath,
    }));
    const policiesPath = computed(() => state.value.policiesPath);

    const selected = computed(() => state.value.selected ?? null);
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");

    const activeTab = computed(() => {
      const value = state.value.tab;
      return value === "permissions" || value === "roles" ? value : "profile";
    });
    const formTab = computed(() => activeTab.value !== "permissions");

    const headerStatus = usePanelOutput("headerTitle", "status");
    const headerError = usePanelOutput("headerTitle", "errorMessage");
    const detailStatus = computed(() => {
      if (!selectedKey.value) return "empty";
      return headerStatus.value ?? "loading";
    });
    const detailReady = computed(() => detailStatus.value === "ready");
    const detailErrorText = computed(() => {
      const message = typeof headerError.value === "string" ? headerError.value.trim() : "";
      return message || t("panel.loadFailed");
    });

    const editDraft = usePanelFormDraft("editForm", { when: detailReady });
    const moreActionsOpen = ref(false);

    // ---- Check access: one entry, what it brings, and what he still lacks ----
    const inspectPolicy = computed(() => {
      const value = state.value.inspectPolicy;
      return typeof value === "string" ? value.trim() : "";
    });
    const accessContextOp = usePanelOperation("accessInspect", "accessContext", { entry: false });
    const accessInspectOp = usePanelOperation("accessInspect", "inspectAccess", { entry: false });
    const accessGrantOp = usePanelOperation("accessInspect", "grantAccess", { entry: false });
    const accessContext = ref(null);
    const accessEntryId = ref("");
    const accessTargetsOpen = ref(false);
    const accessActionTargets = ref([]);
    const accessLoading = ref(false);
    const accessError = ref("");
    const accessResult = ref(null);
    const accessFilling = ref(false);
    const accessFillPolicyId = ref("");
    const accessFillScopes = ref({});
    const accessRoleLabels = ref({});
    const accessPolicyLabels = ref({});

    const accessEntryOptions = computed(() =>
      (accessContext.value?.entries ?? []).map((entry) => ({ value: entry.entryId, label: entry.label })),
    );
    const accessFillPolicies = computed(() => accessContext.value?.fillPolicies ?? []);
    const accessCanFill = computed(() => accessContext.value?.canManage === true);
    const accessSelectedPolicy = computed(
      () => accessFillPolicies.value.find((policy) => policy.policyId === accessFillPolicyId.value) ?? null,
    );
    const accessPreselectNotice = computed(() => {
      const context = accessContext.value;
      if (!context || !inspectPolicy.value || context.preselectedPolicyId) return "";
      return t("access.preselectRefused", { policy: inspectPolicy.value });
    });
    const accessMissingItems = computed(() => accessResult.value?.missingGrantableItems ?? []);
    const accessHasShortfall = computed(() => {
      const result = accessResult.value;
      if (!result) return false;
      return result.entry.allowed === false || accessMissingItems.value.length > 0;
    });
    const accessFillImpact = computed(() => {
      const policy = accessSelectedPolicy.value;
      if (!policy || policy.roleIds.length === 0) return "";
      return t("access.fillImpactRoles", { roles: policy.roleNames.join(", ") })
        + " · "
        + t("access.fillImpactMembers", { members: policy.memberNames.join(", ") || "—" });
    });

    const scopeKindOptions = computed(() =>
      (accessContext.value?.scopes ?? []).map((scope) => ({ value: scope.id, label: scope.label })),
    );

    function scopeKindLabel(kind) {
      const match = scopeKindOptions.value.find((option) => option.value === kind);
      return match ? match.label : String(kind ?? "");
    }

    function formatGrantScope(scope) {
      const label = scopeKindLabel(scope.kind);
      if (scope.kind === "all" || !scope.className) return label;
      return `${label} (${scope.className}${scope.field ? `.${scope.field}` : ""})`;
    }

    function distributionRuleLabel(rule) {
      return DISTRIBUTION_RULES.has(rule) ? t(`access.distributionRule.${rule}`) : rule ?? "—";
    }

    function formatDecisionReason(decision) {
      if (DECISION_REASON_CODES.has(decision?.code)) return t(`access.reason.${decision.code}`);
      return decision?.reason || decision?.code || "";
    }

    function formatAccessSource(source) {
      if (typeof source?.label === "string" && source.label.trim()) return source.label.trim();
      if (source.type === "policy") {
        const roles = source.roleIds?.length
          ? source.roleIds.map((roleId) => accessRoleLabels.value[roleId] ?? roleId).join(", ")
          : "—";
        const policy = accessPolicyLabels.value[source.policyId ?? ""] ?? source.policyId ?? "—";
        const base = t("access.sourcePolicy", { policy, roles });
        return source.scope ? `${base} · ${formatGrantScope(source.scope)}` : base;
      }
      if (source.type === "ownership") return t("access.sourceOwnership", { owner: source.ownerId ?? "—" });
      if (source.type === "distribution") return t("access.sourceDistribution", { rule: distributionRuleLabel(source.rule) });
      if (source.type === "workflow_step") {
        return t("access.sourceWorkflowStep", {
          workflow: source.workflowName || source.workflowId || "—",
          version: source.version ?? "—",
          step: source.stepNo ?? "—",
        });
      }
      return String(source.type ?? "");
    }

    function isRelativeScope(kind) {
      return RELATIVE_SCOPE_KINDS.has(kind);
    }

    let accessContextRequest = null;

    /** One request at a time: the tab watcher fires again while the first answer is still on its way. */
    function loadAccessContext() {
      if (accessContextRequest) return accessContextRequest;
      accessContextRequest = requestAccessContext().finally(() => {
        accessContextRequest = null;
      });
      return accessContextRequest;
    }

    async function requestAccessContext() {
      accessError.value = "";
      try {
        const payload = unwrapReadJson(
          await accessContextOp.run({ ...(inspectPolicy.value ? { inspectingPolicyId: inspectPolicy.value } : {}) }),
        );
        accessContext.value = payload;
        accessRoleLabels.value = payload.roleLabels ?? {};
        accessPolicyLabels.value = payload.policyLabels ?? {};
        if (!accessEntryId.value && payload.entries.length > 0) accessEntryId.value = payload.entries[0].entryId;
        accessFillPolicyId.value = payload.preselectedPolicyId ?? "";
      } catch (error) {
        accessError.value = t("access.failed", { message: errorMessage(error) });
      }
    }

    function addAccessActionTarget() {
      accessTargetsOpen.value = true;
      accessActionTargets.value = [
        ...accessActionTargets.value,
        { actionId: "", className: "", objectId: "", fieldsText: "" },
      ];
    }

    function removeAccessActionTarget(index) {
      accessActionTargets.value = accessActionTargets.value.filter((_, idx) => idx !== index);
    }

    async function runAccessInspect() {
      if (!accessEntryId.value) {
        accessError.value = t("access.requireInputs");
        return;
      }
      const actionTargets = [];
      for (const row of accessActionTargets.value) {
        const actionId = row.actionId.trim();
        const className = row.className.trim();
        const objectId = row.objectId.trim();
        if (!actionId && !className && !objectId) continue;
        if (!actionId || !className || !objectId) {
          accessError.value = t("access.failed", { message: "actionId, className and objectId are required" });
          return;
        }
        let fields;
        const rawFields = row.fieldsText.trim();
        if (rawFields) {
          try {
            const parsed = JSON.parse(rawFields);
            if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
              throw new Error("fields must be a JSON object");
            }
            fields = parsed;
          } catch (error) {
            accessError.value = t("access.failed", { message: errorMessage(error) });
            return;
          }
        }
        actionTargets.push({ actionId, className, objectId, ...(fields ? { fields } : {}) });
      }
      accessLoading.value = true;
      accessError.value = "";
      try {
        accessResult.value = unwrapReadJson(
          await accessInspectOp.run({
            entryId: accessEntryId.value,
            ...(actionTargets.length > 0 ? { actionTargets } : {}),
          }),
        );
        const scopeMap = {};
        for (const item of accessMissingItems.value) {
          if (item.requiresScope) {
            scopeMap[candidateKey(item)] = { kind: "all", className: item.targetClass ?? "", field: "" };
          }
        }
        accessFillScopes.value = scopeMap;
      } catch (error) {
        accessError.value = t("access.failed", { message: errorMessage(error) });
      } finally {
        accessLoading.value = false;
      }
    }

    function setAccessFillScopeField(item, fieldName, value) {
      const key = candidateKey(item);
      const current = accessFillScopes.value[key] ?? { kind: "all", className: item.targetClass ?? "", field: "" };
      accessFillScopes.value = { ...accessFillScopes.value, [key]: { ...current, [fieldName]: value } };
    }

    async function runAccessFill() {
      const result = accessResult.value;
      if (!accessFillPolicyId.value) {
        accessError.value = t("access.fillNoPolicy");
        return;
      }
      const entryIds = result.entry.allowed ? [] : [result.entryId];
      const acceptedObjects = [];
      for (const item of accessMissingItems.value) {
        if (item.requiresScope) {
          const scope = buildGrantScope(accessFillScopes.value[candidateKey(item)]);
          if (!scope) {
            accessError.value = t("access.scopeRequired");
            return;
          }
          acceptedObjects.push({ kind: item.kind, id: item.id, verb: item.verb, scope });
        } else {
          acceptedObjects.push({ kind: item.kind, id: item.id, verb: item.verb });
        }
      }
      accessFilling.value = true;
      accessError.value = "";
      try {
        const answer = await accessGrantOp.run({ policyId: accessFillPolicyId.value, entryIds, acceptedObjects });
        if (isWriteSuccess(answer)) {
          notify({ kind: "success", text: t("access.fillSuccess") });
          await runAccessInspect();
        } else {
          const message = writeOutcomeError(answer);
          if (message) accessError.value = t("access.fillFailed", { message });
        }
      } catch (error) {
        accessError.value = t("access.fillFailed", { message: errorMessage(error) });
      } finally {
        accessFilling.value = false;
      }
    }

    // ---- Effective access: owner-filtered ObjectList + owner-published category counts ----
    const accessCategory = computed(() => {
      const value = state.value.accessCategory;
      return typeof value === "string" && ACCESS_CATEGORY_KEYS.has(value) ? value : ACCESS_CATEGORIES[0].key;
    });
    function setAccessCategory(nextCategory) {
      if (!ACCESS_CATEGORY_KEYS.has(nextCategory) || accessCategory.value === nextCategory) return;
      instance.state.set("accessCategory", nextCategory);
    }

    const allManagementOperations = usePanelOutput("effectiveAccessCounts", "allManagementOperations");
    const wildcardObjectGrantCount = usePanelOutput("effectiveAccessCounts", "wildcardObjectGrantCount");
    const categoryCountOutputs = Object.fromEntries(
      ACCESS_CATEGORIES.map(({ key, countOutput }) => [key, usePanelOutput("effectiveAccessCounts", countOutput)]),
    );

    function wildcardSourceItems(raw) {
      const list = raw && typeof raw === "object" && raw.kind === "json" ? raw.value : raw;
      if (!Array.isArray(list)) return [];
      return list
        .filter((item) => item && typeof item === "object" && typeof item.targetKey === "string")
        .map((item, idx) => ({
          key: `${item.policyId ?? ""}:${item.targetKey}:${idx}`,
          label: typeof item.label === "string" && item.label.trim() ? item.label.trim() : item.targetKey,
          targetKey: item.targetKey,
        }));
    }
    const categoryOptions = computed(() =>
      ACCESS_CATEGORIES.map(({ key }) => {
        const count = categoryCountOutputs[key].value;
        const label = t(`permissions.category.${key}`);
        return {
          value: key,
          label: typeof count === "number" ? t("permissions.categoryOption", { category: label, count }) : label,
        };
      }),
    );

    function onAccessNavigate(ref) {
      if (!ref?.primaryKey) return;
      if (ref.className === "platform:PermissionPolicy") {
        void navigate(panelAddress(state.value.policyDetailPath, { selected: ref.primaryKey }));
      } else if (ref.className === "platform:Role") {
        void navigate(panelAddress(state.value.roleDetailPath, { selected: ref.primaryKey }));
      } else if (ref.className === "platform:OrgUnit") {
        void navigate(panelAddress(state.value.organizationPath, { selectedOrg: ref.primaryKey, tab: "grants" }));
      }
    }

    watch(
      selectedKey,
      (nextKey, prevKey) => {
        if (nextKey !== prevKey) {
          moreActionsOpen.value = false;
          accessContext.value = null;
          accessEntryId.value = "";
          accessTargetsOpen.value = false;
          accessActionTargets.value = [];
          accessResult.value = null;
          accessFillPolicyId.value = "";
          accessFillScopes.value = {};
          if (prevKey) instance.state.set("accessCategory", ACCESS_CATEGORIES[0].key);
        }
      },
      { flush: "sync" },
    );

    // The access check needs the operation descriptor before it can fill the entry picker, so it waits for it.
    watch(
      [detailReady, activeTab, () => accessContextOp.state.value.status],
      ([ready, tab, operationStatus]) => {
        if (ready && tab === "permissions" && operationStatus !== "loading" && !accessContext.value) {
          void loadAccessContext();
        }
      },
      { immediate: true, flush: "sync" },
    );

    function requestGoBack() {
      void navigateBack(state.value.catalogPath);
    }

    function setTab(nextTab) {
      if (nextTab !== "profile" && nextTab !== "roles" && nextTab !== "permissions") return;
      instance.state.set("tab", nextTab);
    }

    function onEditSaved() {}

    async function goToPolicies() {
      if (editDraft.value?.dirty && confirmLeaveUnsaved && !(await confirmLeaveUnsaved())) return;
      void navigate(state.value.policiesPath);
    }

    function closeMoreActions() {
      moreActionsOpen.value = false;
    }

    function retry() {
      instance.refreshObjects();
    }

    return {
      t,
      selectedKey,
      activeTab,
      formTab,
      detailStatus,
      detailReady,
      detailErrorText,
      editDraft,
      moreActionsOpen,
      accessCategory,
      setAccessCategory,
      categoryOptions,
      allManagementOperations,
      wildcardObjectGrantCount,
      wildcardSourceItems,
      onAccessNavigate,
      requestGoBack,
      setTab,
      onEditSaved,
      goToPolicies,
      policiesPath,
      closeMoreActions,
      retry,
      inspectPolicy,
      accessEntryId,
      accessEntryOptions,
      accessTargetsOpen,
      accessActionTargets,
      accessLoading,
      accessError,
      accessResult,
      accessMissingItems,
      accessHasShortfall,
      accessCanFill,
      accessFillPolicies,
      accessFillPolicyId,
      accessFillImpact,
      accessFilling,
      accessFillScopes,
      accessPreselectNotice,
      scopeKindOptions,
      isRelativeScope,
      formatGrantScope,
      candidateKey,
      formatAccessSource,
      formatDecisionReason,
      addAccessActionTarget,
      removeAccessActionTarget,
      runAccessInspect,
      setAccessFillScopeField,
      runAccessFill,
    };
  },
});
