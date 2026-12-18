import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelContext,
  usePanelFormDraft,
  usePanelOperation,
  usePanelOutput,
} from "@ontomato/sdk/panel";

const RELATIVE_SCOPE_KINDS = new Set([
  "initiated_by_self",
  "assigned_to_self",
  "self_organization",
  "self_subtree",
  "self_descendants",
]);

const TIER_RANK = {
  none: 0,
  use: 1,
  view: 2,
  edit: 3,
};

const LAYER_ORDER = ["PRODUCT", "CAPABILITY"];
const VIRTUAL_OBJECT_DETAIL_APP_ID = "object-detail";
const VIRTUAL_OBJECT_DETAIL_PREFIX = "object-detail:";

function isVirtualEntryApp(appId) {
  return appId === VIRTUAL_OBJECT_DETAIL_APP_ID;
}

function isVirtualEntryId(entryId) {
  return typeof entryId === "string" && entryId.startsWith(VIRTUAL_OBJECT_DETAIL_PREFIX);
}

const READ_ONLY_VALUE_KEYS = new Set([
  "managementOperationCatalog",
  "objectCatalog",
  "entryTree",
  "grantRestrictionNotice",
  "usageRoles",
  "usageRoleCount",
  "usageUserCount",
  "entryUsage",
  "dataClassSummaries",
  "wildcardObjectGrants",
]);

function escapePointer(segment) {
  return String(segment).replaceAll("~", "~0").replaceAll("/", "~1");
}

function fieldNameOf(pointer) {
  return pointer.replace(/^\//u, "");
}

function objectDependencyKey(obj) {
  return `${obj.kind}:${obj.id}:${obj.requiredVerb}`;
}

function effectiveLevels(obj) {
  return obj.builtin
    ? obj.levels.filter((level) => level.id === "none" || level.id === "use")
    : obj.levels;
}

function requiredTierFor(obj) {
  const levels = effectiveLevels(obj);
  const preferred = obj.requiredVerb.toLowerCase();
  if (levels.some((level) => level.id === preferred)) return preferred;
  return levels.find((level) => level.id !== "none")?.id ?? "use";
}

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance, navigateBack } = ctx;
    const { state } = instance;
    const t = ctx.t ?? ((key) => key);

    const selected = computed(() => state.values.value.selected ?? null);
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");

    const headerStatus = usePanelOutput("header", "status");
    const headerError = usePanelOutput("header", "errorMessage");

    const recordStatus = computed(() => {
      if (!selectedKey.value) return "empty";
      return headerStatus.value ?? "loading";
    });
    const detailReady = computed(() => Boolean(selectedKey.value) && recordStatus.value === "ready");
    const recordErrorText = computed(() => {
      const message = typeof headerError.value === "string" ? headerError.value.trim() : "";
      return message || t("detail.loadError");
    });

    const formDraft = usePanelFormDraft("policyForm", { when: detailReady });
    const savePolicyOp = usePanelOperation("policyForm", "save", { entry: false });
    const savePolicyUnavailableReason = savePolicyOp.unavailableReason;
    const formHandle = computed(() => (detailReady.value ? instance.forms.handle("policyForm") ?? null : null));
    const formFields = computed(() => formHandle.value?.fields.value ?? []);
    const formValues = computed(() => formHandle.value?.values.value ?? {});

    function findField(path) {
      return formFields.value.find((field) => field.path === path) ?? null;
    }

    function isFieldReadOnly(path) {
      return Boolean(findField(path)?.readOnly);
    }

    function canEditField(path) {
      return Boolean(path) && !savePolicyUnavailableReason.value && !isFieldReadOnly(path);
    }

    function fieldHasError(path) {
      const errors = formHandle.value?.errors.value;
      if (!errors) return false;
      return Object.keys(errors).some((key) => key === path || key.startsWith(`${path}/`));
    }

    // -------------------------------------------------------------------------
    // Interface policy (postType === 1): group-rooted per-operation tree
    // -------------------------------------------------------------------------
    const hasAllManagementSwitch = computed(() => Boolean(findField("/allManagementOperations")));
    const hasManagementOperationsField = computed(
      () => Boolean(findField("/managementOperations")) || hasAllManagementSwitch.value,
    );
    const isAllManagementOperations = computed(() => formValues.value.allManagementOperations === true);
    const managementOperationGroups = computed(() => formValues.value.managementOperationCatalog?.groups ?? []);
    const selectedManagementOpSet = computed(() => new Set(formValues.value.managementOperations ?? []));

    function toggleAllManagementOperations(enabled) {
      const handle = formHandle.value;
      if (!handle || !canEditField("/allManagementOperations")) return;
      const next = Boolean(enabled);
      handle.set("/allManagementOperations", next);
      if (next) {
        handle.set("/managementOperations", []);
      } else {
        handle.set("/managementOperations", [...(formValues.value.managementOperations ?? [])]);
      }
    }

    const expandedOpGroups = ref(new Set());
    function toggleOpGroupExpanded(groupId) {
      const next = new Set(expandedOpGroups.value);
      if (next.has(groupId)) next.delete(groupId);
      else next.add(groupId);
      expandedOpGroups.value = next;
    }

    const managementGroupRows = computed(() => {
      const selectedSet = selectedManagementOpSet.value;
      return managementOperationGroups.value.map((group) => {
        const opIds = group.operations.map((op) => op.id);
        const selectedCount = opIds.filter((id) => selectedSet.has(id)).length;
        return {
          id: group.id,
          label: group.label,
          description: group.description?.trim() ?? "",
          operations: group.operations,
          opIds,
          selectedCount,
          totalCount: opIds.length,
          allSelected: opIds.length > 0 && selectedCount === opIds.length,
          partialSelected: selectedCount > 0 && selectedCount < opIds.length,
        };
      });
    });

    const orderedManagementOpIds = computed(() =>
      managementOperationGroups.value.flatMap((group) => group.operations.map((op) => op.id)),
    );

    const managementOperationStats = computed(() => ({
      selected: selectedManagementOpSet.value.size,
      total: orderedManagementOpIds.value.length,
    }));

    function commitManagementOperations(nextSet) {
      const handle = formHandle.value;
      if (!handle || !canEditField("/managementOperations")) return;
      const ordered = orderedManagementOpIds.value.filter((id) => nextSet.has(id));
      for (const id of nextSet) {
        if (!ordered.includes(id)) ordered.push(id);
      }
      handle.set("/managementOperations", ordered);
    }

    function toggleManagementGroup(group, checked) {
      const next = new Set(selectedManagementOpSet.value);
      for (const id of group.opIds) {
        if (checked) next.add(id);
        else next.delete(id);
      }
      commitManagementOperations(next);
    }

    function toggleManagementOperation(opId, checked) {
      const next = new Set(selectedManagementOpSet.value);
      if (checked) next.add(opId);
      else next.delete(opId);
      commitManagementOperations(next);
    }

    function applyManagementReadOnly() {
      const next = new Set();
      for (const group of managementOperationGroups.value) {
        for (const op of group.operations) {
          if (op.access === "READ") next.add(op.id);
        }
      }
      commitManagementOperations(next);
    }

    function clearManagementOperations() {
      commitManagementOperations(new Set());
    }

    // -------------------------------------------------------------------------
    // Entry-and-object policy (postType === 3): shared draft across Entry & Object tabs
    // -------------------------------------------------------------------------
    const entryField = computed(() => findField("/entryIds"));
    const entryTree = computed(() => formValues.value.entryTree ?? null);
    const objectCatalog = computed(() => formValues.value.objectCatalog ?? []);
    const hasObjectGrants = computed(
      () => formValues.value.postType === 3 && Boolean(entryField.value),
    );
    const grantRestrictionNotice = computed(() => {
      const text = formValues.value.grantRestrictionNotice;
      return typeof text === "string" ? text.trim() : "";
    });

    const activeTab = computed(() => {
      const current = state.values.value.tab;
      return current === "object" ? "object" : "entry";
    });

    function setTab(nextTab) {
      if (nextTab !== "entry" && nextTab !== "object") return;
      state.set("tab", nextTab);
    }

    const scopeKindOptions = computed(() => {
      const itemFields = findField("/actionGrants")?.control?.itemFields ?? [];
      const scopeField = itemFields.find((item) => item.path === "/scopeKind");
      return scopeField?.control?.options ?? [];
    });

    function isRelativeScope(kind) {
      return RELATIVE_SCOPE_KINDS.has(kind);
    }

    function draftObjectTier(obj) {
      if (!obj.field) return "none";
      const fieldMap = formValues.value[fieldNameOf(obj.field)];
      return fieldMap?.[obj.id] ?? "none";
    }

    function draftActionExecRow(obj) {
      if (!obj.field) return null;
      const rows = formValues.value[fieldNameOf(obj.field)] ?? [];
      return rows.find((item) => item.actionId === obj.id) ?? null;
    }

    function draftActionEdit(obj) {
      if (!obj.editField) return false;
      const tier = formValues.value[fieldNameOf(obj.editField)]?.[obj.id];
      return Boolean(tier && tier !== "none");
    }

    function isObjectGrantedInDraft(obj) {
      if (obj.kind === "ACTION") {
        return Boolean(draftActionExecRow(obj)) || draftActionEdit(obj);
      }
      return draftObjectTier(obj) !== "none";
    }

    function isObjectSatisfiedInDraft(obj) {
      if (obj.kind === "ACTION") {
        const wildcardObj = { ...obj, id: "*" };
        const hasExec = Boolean(draftActionExecRow(obj)) || Boolean(draftActionExecRow(wildcardObj));
        const hasEdit = draftActionEdit(obj) || draftActionEdit(wildcardObj);
        if (obj.requiredVerb === "EXECUTE") return hasExec;
        if (obj.requiredVerb === "EDIT") return hasEdit;
        return hasExec || hasEdit;
      }
      const exactRank = TIER_RANK[draftObjectTier(obj)] ?? 0;
      const wildcardTier = draftObjectTier({ ...obj, id: "*" });
      const wildcardRank = (obj.builtin && wildcardTier === "edit" ? TIER_RANK.use : TIER_RANK[wildcardTier]) ?? 0;
      const requiredRank = TIER_RANK[obj.requiredVerb.toLowerCase()] ?? 1;
      return Math.max(exactRank, wildcardRank) >= requiredRank;
    }

    function canActionExecute(obj) {
      return Boolean(obj.field) && !isFieldReadOnly(obj.field);
    }

    function canActionEdit(obj) {
      return Boolean(obj.editField) && !obj.builtin && !isFieldReadOnly(obj.editField);
    }

    function putMatrixTier(map, objectId, tier) {
      if (!tier || tier === "none") delete map[objectId];
      else map[objectId] = tier;
    }

    function addActionExecuteRow(rows, actionId) {
      if (rows.some((item) => item.actionId === actionId)) return false;
      rows.push({ actionId, scopeKind: "all", className: "", field: "" });
      return true;
    }

    function setObjectTier(obj, tier) {
      const handle = formHandle.value;
      if (!handle || !canEditField(obj.field)) return;
      const fieldName = fieldNameOf(obj.field);
      const next = { ...(formValues.value[fieldName] ?? {}) };
      putMatrixTier(next, obj.id, tier);
      handle.set(obj.field, next);
    }

    function toggleActionExecute(obj, checked) {
      const handle = formHandle.value;
      if (!handle || !canEditField(obj.field)) return;
      const fieldName = fieldNameOf(obj.field);
      const rows = [...(formValues.value[fieldName] ?? [])];
      if (checked) {
        if (!addActionExecuteRow(rows, obj.id)) return;
        handle.set(obj.field, rows);
      } else {
        handle.set(obj.field, rows.filter((item) => item.actionId !== obj.id));
      }
    }

    function updateActionScope(obj, patch) {
      const handle = formHandle.value;
      if (!handle || !canEditField(obj.field)) return;
      const fieldName = fieldNameOf(obj.field);
      const rows = [...(formValues.value[fieldName] ?? [])];
      const idx = rows.findIndex((item) => item.actionId === obj.id);
      if (idx < 0) return;
      const current = rows[idx];
      const nextKind = patch.scopeKind ?? current.scopeKind ?? "all";
      const nextClassName = nextKind === "all" ? "" : (patch.className ?? (current.className || obj.targetClass || ""));
      const nextField = nextKind === "all" ? "" : (patch.field ?? (current.field || obj.targetKeyField || ""));
      rows[idx] = { ...current, scopeKind: nextKind, className: nextClassName, field: nextField };
      handle.set(obj.field, rows);
    }

    function toggleActionEdit(obj, checked) {
      const handle = formHandle.value;
      if (!handle || !obj.editField || obj.builtin || !canEditField(obj.editField)) return;
      const fieldName = fieldNameOf(obj.editField);
      const next = { ...(formValues.value[fieldName] ?? {}) };
      putMatrixTier(next, obj.id, checked ? "edit" : "none");
      handle.set(obj.editField, next);
    }

    function fillObjectGap(obj) {
      if (!obj.grantable) return;
      if (obj.kind === "ACTION") {
        if (obj.requiredVerb === "EDIT") toggleActionEdit(obj, true);
        else toggleActionExecute(obj, true);
        return;
      }
      setObjectTier(obj, requiredTierFor(obj));
    }

    // -------------------------------------------------------------------------
    // Entry tab: Application -> Entry -> Objects file tree
    // -------------------------------------------------------------------------
    const selectedEntrySet = computed(() => new Set(formValues.value.entryIds ?? []));
    const isGlobalEntryWildcard = computed(() => selectedEntrySet.value.has("*"));
    const collapsedEntryApps = ref(new Set());
    const expandedEntries = ref(new Set());
    const lastEntryRevoke = ref(null);

    function isAppEntryWildcard(appId) {
      return !isVirtualEntryApp(appId) && selectedEntrySet.value.has(`${appId}/*`);
    }

    function isEntryCoveredByWildcard(entry, appId) {
      if (isVirtualEntryId(entry.id)) return false;
      const resolvedAppId = appId ?? entry.appId ?? entry.id.split("/")[0];
      if (!resolvedAppId || isVirtualEntryApp(resolvedAppId)) return false;
      return isGlobalEntryWildcard.value || isAppEntryWildcard(resolvedAppId);
    }

    function isEntryEffectivelyGranted(entry, appId) {
      return isEntryCoveredByWildcard(entry, appId) || selectedEntrySet.value.has(entry.id);
    }

    function toggleEntryAppExpanded(appId) {
      const next = new Set(collapsedEntryApps.value);
      if (next.has(appId)) next.delete(appId);
      else next.add(appId);
      collapsedEntryApps.value = next;
    }

    function isEntryAppExpanded(appId) {
      return !collapsedEntryApps.value.has(appId);
    }

    function toggleEntryExpanded(entryId) {
      const next = new Set(expandedEntries.value);
      if (next.has(entryId)) next.delete(entryId);
      else next.add(entryId);
      expandedEntries.value = next;
    }

    function isEntryObjectGap(entry, obj, appId) {
      return isEntryEffectivelyGranted(entry, appId)
        && !isObjectSatisfiedInDraft(obj)
        && (obj.grantable || obj.gap);
    }

    function entryGapCount(entry, appId) {
      if (!isEntryEffectivelyGranted(entry, appId)) return 0;
      return entry.objects.filter((obj) => isEntryObjectGap(entry, obj, appId)).length;
    }

    const entryApplications = computed(() => {
      const apps = entryTree.value?.applications ?? [];
      return apps.map((app) => {
        const entryIds = app.entries.map((entry) => entry.id);
        const supportsWildcard = !isVirtualEntryApp(app.id);
        const appWildcard = supportsWildcard && isAppEntryWildcard(app.id);
        const selectedCount = app.entries.filter((entry) => isEntryEffectivelyGranted(entry, app.id)).length;
        const gapCount = app.entries.reduce((sum, entry) => sum + entryGapCount(entry, app.id), 0);
        return {
          id: app.id,
          label: app.label,
          entries: app.entries,
          entryIds,
          supportsWildcard,
          wildcardSelected: appWildcard,
          coveredByGlobalWildcard: supportsWildcard && isGlobalEntryWildcard.value,
          selectedCount,
          totalCount: entryIds.length,
          allSelected: entryIds.length > 0 && selectedCount === entryIds.length,
          partialSelected: selectedCount > 0 && selectedCount < entryIds.length,
          gapCount,
        };
      });
    });

    const entryById = computed(() => {
      const map = new Map();
      for (const app of entryTree.value?.applications ?? []) {
        for (const entry of app.entries) {
          map.set(entry.id, { ...entry, appId: app.id });
        }
      }
      return map;
    });

    const allOrderedEntryIds = computed(() => [...entryById.value.keys()]);

    const entryStats = computed(() => {
      let selected = 0;
      for (const entry of entryById.value.values()) {
        if (isEntryEffectivelyGranted(entry, entry.appId)) selected += 1;
      }
      return {
        selected,
        total: allOrderedEntryIds.value.length,
      };
    });

    function commitEntrySet(nextSet) {
      const handle = formHandle.value;
      if (!handle || !canEditField("/entryIds")) return;
      const orderedNext = allOrderedEntryIds.value.filter((id) => nextSet.has(id));
      for (const id of nextSet) {
        if (!orderedNext.includes(id)) orderedNext.push(id);
      }
      handle.set("/entryIds", orderedNext);
    }

    function toggleGlobalEntryWildcard(checked) {
      if (!canEditField("/entryIds")) return;
      const nextSet = new Set(selectedEntrySet.value);
      if (checked) nextSet.add("*");
      else nextSet.delete("*");
      commitEntrySet(nextSet);
    }

    function toggleAppEntryWildcard(appId, checked) {
      if (!canEditField("/entryIds") || isVirtualEntryApp(appId)) return;
      const key = `${appId}/*`;
      const nextSet = new Set(selectedEntrySet.value);
      if (checked) nextSet.add(key);
      else nextSet.delete(key);
      commitEntrySet(nextSet);
    }

    function applyEntrySelection(targetIds, checked) {
      const handle = formHandle.value;
      if (!handle || !targetIds.length || !canEditField("/entryIds")) return;
      const currentSet = selectedEntrySet.value;
      const nextSet = new Set(currentSet);
      const addedIds = [];
      const removedIds = [];
      for (const id of targetIds) {
        if (checked) {
          if (!currentSet.has(id)) addedIds.push(id);
          nextSet.add(id);
        } else {
          if (currentSet.has(id)) removedIds.push(id);
          nextSet.delete(id);
        }
      }
      const orderedNext = allOrderedEntryIds.value.filter((id) => nextSet.has(id));
      for (const id of nextSet) {
        if (!orderedNext.includes(id)) orderedNext.push(id);
      }
      handle.set("/entryIds", orderedNext);

      if (addedIds.length > 0) {
        lastEntryRevoke.value = null;
        const pendingMaps = new Map();
        let nextActionRows = null;

        for (const entryId of addedIds) {
          const entry = entryById.value.get(entryId);
          if (!entry) continue;
          for (const obj of entry.objects) {
            if (!obj.grantable) continue;
            if (obj.kind === "ACTION") {
              if (obj.requiredVerb === "EXECUTE" && canEditField(obj.field)) {
                if (!nextActionRows) nextActionRows = [...(formValues.value[fieldNameOf(obj.field)] ?? [])];
                if (!nextActionRows.some((item) => item.actionId === obj.id)) {
                  nextActionRows.push({ actionId: obj.id, scopeKind: "all", className: "", field: "" });
                }
              } else if (obj.requiredVerb === "EDIT" && obj.editField && canActionEdit(obj)) {
                const pointer = obj.editField;
                if (!pendingMaps.has(pointer)) {
                  pendingMaps.set(pointer, { ...(formValues.value[fieldNameOf(pointer)] ?? {}) });
                }
                pendingMaps.get(pointer)[obj.id] = "edit";
              }
            } else if (canEditField(obj.field)) {
              const pointer = obj.field;
              if (!pendingMaps.has(pointer)) {
                pendingMaps.set(pointer, { ...(formValues.value[fieldNameOf(pointer)] ?? {}) });
              }
              const map = pendingMaps.get(pointer);
              const targetTier = requiredTierFor(obj);
              const currentRank = TIER_RANK[map[obj.id] ?? "none"] ?? 0;
              if (currentRank < (TIER_RANK[targetTier] ?? 1)) {
                map[obj.id] = targetTier;
              }
            }
          }
        }
        for (const [pointer, map] of pendingMaps) {
          handle.set(pointer, map);
        }
        if (nextActionRows) {
          handle.set("/actionGrants", nextActionRows);
        }
      }

      if (removedIds.length > 0) {
        const remainingKeys = new Set();
        for (const entryId of orderedNext) {
          const entry = entryById.value.get(entryId);
          for (const obj of entry?.objects ?? []) {
            if (obj.grantable) remainingKeys.add(objectDependencyKey(obj));
          }
        }
        const pendingMaps = new Map();
        let nextActionRows = null;
        let actionFieldPointer = null;
        const revokedObjects = [];
        const seenRevoked = new Set();

        for (const entryId of removedIds) {
          const entry = entryById.value.get(entryId);
          for (const obj of entry?.objects ?? []) {
            if (!obj.grantable) continue;
            const depKey = objectDependencyKey(obj);
            if (remainingKeys.has(depKey) || seenRevoked.has(depKey)) continue;
            if (obj.kind === "ACTION") {
              if (obj.requiredVerb === "EXECUTE" && canEditField(obj.field)) {
                const rows = nextActionRows ?? [...(formValues.value[fieldNameOf(obj.field)] ?? [])];
                const existing = rows.find((item) => item.actionId === obj.id);
                if (existing) {
                  actionFieldPointer = obj.field;
                  nextActionRows = rows.filter((item) => item.actionId !== obj.id);
                  seenRevoked.add(depKey);
                  revokedObjects.push({
                    kind: obj.kind,
                    id: obj.id,
                    label: obj.label,
                    field: obj.field,
                    prevExecRow: { ...existing },
                  });
                }
              }
            } else if (canEditField(obj.field)) {
              const pointer = obj.field;
              const map = pendingMaps.get(pointer) ?? { ...(formValues.value[fieldNameOf(pointer)] ?? {}) };
              const currentTier = map[obj.id] ?? "none";
              if (currentTier === requiredTierFor(obj)) {
                delete map[obj.id];
                pendingMaps.set(pointer, map);
                seenRevoked.add(depKey);
                revokedObjects.push({
                  kind: obj.kind,
                  id: obj.id,
                  label: obj.label,
                  field: pointer,
                  prevTier: currentTier,
                });
              }
            }
          }
        }
        for (const [pointer, map] of pendingMaps) {
          handle.set(pointer, map);
        }
        if (actionFieldPointer && nextActionRows) {
          handle.set(actionFieldPointer, nextActionRows);
        }
        lastEntryRevoke.value = { entryIds: removedIds, revokedObjects };
      }
    }

    function toggleEntry(entryId, checked) {
      applyEntrySelection([entryId], checked);
    }

    function toggleEntryAppGroup(appGroup, checked) {
      applyEntrySelection(appGroup.entryIds, checked);
    }

    function selectAllEntries() {
      applyEntrySelection(allOrderedEntryIds.value, true);
    }

    function clearAllEntries() {
      applyEntrySelection([...selectedEntrySet.value], false);
    }

    function undoEntryRevoke() {
      const handle = formHandle.value;
      const snapshot = lastEntryRevoke.value;
      if (!handle || !snapshot) return;
      const nextSet = new Set(selectedEntrySet.value);
      for (const id of snapshot.entryIds) nextSet.add(id);
      const orderedNext = allOrderedEntryIds.value.filter((id) => nextSet.has(id));
      for (const id of nextSet) {
        if (!orderedNext.includes(id)) orderedNext.push(id);
      }
      handle.set("/entryIds", orderedNext);

      const pendingMaps = new Map();
      let nextActionRows = null;
      let actionFieldPointer = null;
      for (const item of snapshot.revokedObjects) {
        if (item.prevExecRow) {
          actionFieldPointer = item.field;
          const rows = nextActionRows ?? [...(formValues.value[fieldNameOf(item.field)] ?? [])];
          if (!rows.some((row) => row.actionId === item.id)) {
            rows.push(item.prevExecRow);
          }
          nextActionRows = rows;
        } else if (item.prevTier) {
          const map = pendingMaps.get(item.field) ?? { ...(formValues.value[fieldNameOf(item.field)] ?? {}) };
          map[item.id] = item.prevTier;
          pendingMaps.set(item.field, map);
        }
      }
      for (const [pointer, map] of pendingMaps) {
        handle.set(pointer, map);
      }
      if (actionFieldPointer && nextActionRows) {
        handle.set(actionFieldPointer, nextActionRows);
      }
      lastEntryRevoke.value = null;
    }

    // -------------------------------------------------------------------------
    // Object tab: full domain catalog grouped by Layer -> Kind, IME search, Granted-only
    // -------------------------------------------------------------------------
    const grantSearch = ref("");
    const grantSearchDraft = ref("");
    const grantSearchComposing = ref(false);
    const onlyGranted = ref(false);
    const expandedObjectKinds = ref(new Set());

    function onGrantSearchInput(value) {
      grantSearchDraft.value = typeof value === "string" ? value : "";
      if (!grantSearchComposing.value) {
        grantSearch.value = grantSearchDraft.value;
      }
    }

    function onGrantSearchCompositionStart() {
      grantSearchComposing.value = true;
    }

    function onGrantSearchCompositionEnd(event) {
      grantSearchComposing.value = false;
      const value = event?.target && typeof event.target.value === "string"
        ? event.target.value
        : grantSearchDraft.value;
      grantSearchDraft.value = value;
      grantSearch.value = value;
    }

    function onGrantSearchClear() {
      grantSearchComposing.value = false;
      grantSearchDraft.value = "";
      grantSearch.value = "";
    }

    function toggleObjectKindExpanded(kind) {
      const next = new Set(expandedObjectKinds.value);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      expandedObjectKinds.value = next;
    }

    function isObjectKindExpanded(kind) {
      return grantSearch.value.trim().length > 0 || expandedObjectKinds.value.has(kind);
    }

    const concreteObjectCatalog = computed(() => objectCatalog.value.filter((obj) => obj.id !== "*"));
    const wildcardObjectByKind = computed(
      () => new Map(objectCatalog.value.filter((obj) => obj.id === "*").map((obj) => [obj.kind, obj])),
    );

    function isObjectEffectivelyGrantedInDraft(obj) {
      if (isObjectGrantedInDraft(obj)) return true;
      const wildcardObj = wildcardObjectByKind.value.get(obj.kind);
      if (!wildcardObj) return false;
      if (obj.kind === "ACTION") {
        return Boolean(draftActionExecRow(wildcardObj)) || draftActionEdit(wildcardObj);
      }
      return draftObjectTier(wildcardObj) !== "none";
    }

    function isObjectCoveredByKindWildcard(obj) {
      const wildcardObj = wildcardObjectByKind.value.get(obj.kind);
      if (!wildcardObj) return false;
      return isObjectGrantedInDraft(wildcardObj);
    }

    const grantedObjectCount = computed(() =>
      concreteObjectCatalog.value.filter((obj) => isObjectEffectivelyGrantedInDraft(obj)).length,
    );

    const grantedWildcardKindCount = computed(() =>
      [...wildcardObjectByKind.value.values()].filter((obj) => isObjectGrantedInDraft(obj)).length,
    );

    const objectCatalogStats = computed(() => ({
      granted: grantedObjectCount.value,
      total: concreteObjectCatalog.value.length,
    }));

    const objectLayerGroups = computed(() => {
      const keyword = grantSearch.value.trim().toLowerCase();
      const filterGranted = onlyGranted.value;
      const byLayer = new Map(LAYER_ORDER.map((layer) => [layer, new Map()]));

      function ensureKindGroup(obj) {
        const kindMap = byLayer.get(obj.layer);
        if (!kindMap) return null;
        let group = kindMap.get(obj.kind);
        if (!group) {
          const wildcardObj = wildcardObjectByKind.value.get(obj.kind) ?? null;
          group = {
            kind: obj.kind,
            kindLabel: obj.kindLabel,
            wildcardObj,
            wildcardGranted: Boolean(wildcardObj && isObjectGrantedInDraft(wildcardObj)),
            items: [],
            grantedCount: 0,
            totalCount: 0,
          };
          kindMap.set(obj.kind, group);
        }
        return group;
      }

      for (const wildcardObj of wildcardObjectByKind.value.values()) {
        const granted = isObjectGrantedInDraft(wildcardObj);
        if (filterGranted && !granted) continue;
        if (
          keyword
          && !wildcardObj.label.toLowerCase().includes(keyword)
          && !wildcardObj.kindLabel.toLowerCase().includes(keyword)
        ) {
          continue;
        }
        ensureKindGroup(wildcardObj);
      }

      for (const obj of concreteObjectCatalog.value) {
        const granted = isObjectEffectivelyGrantedInDraft(obj);
        if (filterGranted && !granted) continue;
        if (
          keyword
          && !obj.label.toLowerCase().includes(keyword)
          && !obj.id.toLowerCase().includes(keyword)
          && !obj.kindLabel.toLowerCase().includes(keyword)
        ) {
          continue;
        }
        const group = ensureKindGroup(obj);
        if (!group) continue;
        group.items.push(obj);
        group.totalCount += 1;
        if (granted) group.grantedCount += 1;
      }

      const layers = [];
      for (const layer of LAYER_ORDER) {
        const kinds = [...byLayer.get(layer).values()];
        if (kinds.length > 0) {
          layers.push({
            layer,
            label: layer === "PRODUCT" ? t("detail.layerProduct") : t("detail.layerCapability"),
            kinds,
          });
        }
      }
      return layers;
    });

    function objectBulkLevelsFor(obj) {
      if (obj.kind === "ACTION") {
        const levels = [];
        if (canActionExecute(obj)) levels.push({ id: "execute", label: t("detail.permissionExecute") });
        if (canActionEdit(obj)) levels.push({ id: "edit", label: t("detail.actionEdit") });
        return levels;
      }
      if (!obj.field || isFieldReadOnly(obj.field)) return [];
      return effectiveLevels(obj).filter((level) => level.id !== "none");
    }

    function objectKindBulkLevels(kindGroup) {
      const levels = [];
      const seen = new Set();
      for (const obj of kindGroup.items) {
        for (const level of objectBulkLevelsFor(obj)) {
          if (seen.has(level.id)) continue;
          seen.add(level.id);
          levels.push(level);
        }
      }
      return levels;
    }

    function objectSupportsBulkTier(obj, tier) {
      return objectBulkLevelsFor(obj).some((level) => level.id === tier);
    }

    function canSetObjectKind(kindGroup) {
      return !savePolicyUnavailableReason.value && objectKindBulkLevels(kindGroup).length > 0;
    }

    function canClearObjectKind(kindGroup) {
      if (savePolicyUnavailableReason.value) return false;
      return kindGroup.items.some((obj) => {
        if (obj.kind === "ACTION") {
          return (Boolean(draftActionExecRow(obj)) && canEditField(obj.field))
            || (draftActionEdit(obj) && Boolean(obj.editField) && canEditField(obj.editField));
        }
        return draftObjectTier(obj) !== "none" && canEditField(obj.field);
      });
    }

    function setActionTierForAll(handle, kindGroup, tier) {
      if (tier === "execute") {
        const rowsByPointer = new Map();
        for (const obj of kindGroup.items) {
          if (!objectSupportsBulkTier(obj, "execute")) continue;
          if (!rowsByPointer.has(obj.field)) {
            rowsByPointer.set(obj.field, {
              rows: [...(formValues.value[fieldNameOf(obj.field)] ?? [])],
              changed: false,
            });
          }
          const pending = rowsByPointer.get(obj.field);
          if (addActionExecuteRow(pending.rows, obj.id)) pending.changed = true;
        }
        for (const [pointer, pending] of rowsByPointer) {
          if (pending.changed) handle.set(pointer, pending.rows);
        }
        return;
      }
      const pendingMaps = new Map();
      const changedPointers = new Set();
      for (const obj of kindGroup.items) {
        if (!objectSupportsBulkTier(obj, "edit")) continue;
        const pointer = obj.editField;
        if (!pendingMaps.has(pointer)) {
          pendingMaps.set(pointer, { ...(formValues.value[fieldNameOf(pointer)] ?? {}) });
        }
        if (pendingMaps.get(pointer)[obj.id] !== "edit") changedPointers.add(pointer);
        putMatrixTier(pendingMaps.get(pointer), obj.id, "edit");
      }
      for (const [pointer, map] of pendingMaps) {
        if (changedPointers.has(pointer)) handle.set(pointer, map);
      }
    }

    function applyObjectKindTier(kindGroup, tier) {
      const handle = formHandle.value;
      if (!handle || !canSetObjectKind(kindGroup)) return;
      if (!objectKindBulkLevels(kindGroup).some((level) => level.id === tier)) return;
      if (kindGroup.kind === "ACTION") {
        setActionTierForAll(handle, kindGroup, tier);
        return;
      }
      const pendingMaps = new Map();
      const changedPointers = new Set();
      for (const obj of kindGroup.items) {
        if (!objectSupportsBulkTier(obj, tier)) continue;
        const pointer = obj.field;
        if (!pendingMaps.has(pointer)) {
          pendingMaps.set(pointer, { ...(formValues.value[fieldNameOf(pointer)] ?? {}) });
        }
        if (pendingMaps.get(pointer)[obj.id] !== tier) changedPointers.add(pointer);
        putMatrixTier(pendingMaps.get(pointer), obj.id, tier);
      }
      for (const [pointer, map] of pendingMaps) {
        if (changedPointers.has(pointer)) handle.set(pointer, map);
      }
    }

    function clearObjectKind(kindGroup) {
      const handle = formHandle.value;
      if (!handle || !canClearObjectKind(kindGroup)) return;
      const ids = new Set(kindGroup.items.map((obj) => obj.id));
      if (kindGroup.kind === "ACTION") {
        const executePointers = [...new Set(kindGroup.items.map((obj) => obj.field).filter(Boolean))];
        for (const pointer of executePointers) {
          if (!canEditField(pointer)) continue;
          const rows = formValues.value[fieldNameOf(pointer)] ?? [];
          const nextRows = rows.filter((row) => !ids.has(row.actionId));
          if (nextRows.length !== rows.length) handle.set(pointer, nextRows);
        }
        const editPointers = [...new Set(kindGroup.items.map((obj) => obj.editField).filter(Boolean))];
        for (const pointer of editPointers) {
          if (!canEditField(pointer)) continue;
          const current = formValues.value[fieldNameOf(pointer)] ?? {};
          const next = { ...current };
          let changed = false;
          for (const id of ids) {
            if (id in next) {
              delete next[id];
              changed = true;
            }
          }
          if (changed) handle.set(pointer, next);
        }
        return;
      }
      const pointers = [...new Set(kindGroup.items.map((obj) => obj.field).filter(Boolean))];
      for (const pointer of pointers) {
        if (!canEditField(pointer)) continue;
        const current = formValues.value[fieldNameOf(pointer)] ?? {};
        const next = { ...current };
        let changed = false;
        for (const id of ids) {
          if (id in next) {
            delete next[id];
            changed = true;
          }
        }
        if (changed) handle.set(pointer, next);
      }
    }

    const tabOptions = computed(() => [
      { value: "entry", label: t("detail.tabEntries"), grantedCount: entryStats.value.selected },
      { value: "object", label: t("detail.tabObjects"), grantedCount: grantedObjectCount.value },
    ]);

    // -------------------------------------------------------------------------
    // Business data policy (postType === 2): data permissions per class
    // -------------------------------------------------------------------------
    const dataPermissionsField = computed(() => findField("/dataPermissions"));
    const hasFullDataSwitch = computed(() => Boolean(findField("/fullData")));
    const hasDataPermissions = computed(() => hasFullDataSwitch.value || Boolean(dataPermissionsField.value));
    const isFullDataPolicy = computed(() => formValues.value.fullData === true);

    function toggleFullData(enabled) {
      const handle = formHandle.value;
      if (!handle || !canEditField("/fullData")) return;
      const next = Boolean(enabled);
      handle.set("/fullData", next);
      if (next) {
        dataDrawerOpen.value = false;
        selectedDataClass.value = "";
      }
    }

    const dataClasses = computed(() => {
      const field = dataPermissionsField.value;
      if (!field || field.control?.kind !== "object") return [];
      return field.control.fields.map((classField) => {
        const className = classField.help;
        const matrixField = classField.control.fields.find((sub) => sub.path === "/fieldPermissions");
        return {
          className,
          pointer: `/dataPermissions/${escapePointer(className)}`,
          label: classField.label,
          rowCount: matrixField.control.rows.length,
          matrixRows: matrixField.control.rows,
        };
      });
    });

    const dataClassSummaryMap = computed(() => {
      const summaries = formValues.value.postType === 2 ? formValues.value.dataClassSummaries : [];
      return new Map(summaries.map((item) => [item.className, item]));
    });

    const selectedDataClass = ref("");
    const activeClass = computed(() => {
      if (selectedDataClass.value && dataClasses.value.some((item) => item.className === selectedDataClass.value)) {
        return selectedDataClass.value;
      }
      return "";
    });
    const activeClassMeta = computed(
      () => dataClasses.value.find((item) => item.className === activeClass.value) ?? null,
    );
    const activeClassParent = computed(() =>
      activeClass.value ? `/dataPermissions/${escapePointer(activeClass.value)}` : "",
    );

    function selectClass(className) {
      selectedDataClass.value = className || "";
    }

    function classDraftEntry(className) {
      return formValues.value.dataPermissions?.[className] ?? null;
    }

    function primaryKeyOf(className) {
      const meta = dataClasses.value.find((item) => item.className === className);
      return meta?.matrixRows.find((row) => row.disabled)?.key ?? null;
    }

    function hasColumnConfig(className) {
      const entry = classDraftEntry(className);
      if (!entry?.fieldPermissions) return false;
      const pkKey = primaryKeyOf(className);
      return Object.entries(entry.fieldPermissions).some(([key, value]) => key !== pkKey && value !== 0);
    }

    function hasRowConfig(className) {
      const entry = classDraftEntry(className);
      return typeof entry?.rowPermission === "string" && entry.rowPermission.trim().length > 0;
    }

    function classHasError(className) {
      return fieldHasError(`/dataPermissions/${escapePointer(className)}`);
    }

    const dataPermissionsError = computed(() => formHandle.value?.errors.value?.["/dataPermissions"] ?? "");

    function initialClassDraftEntry(className) {
      const existing = classDraftEntry(className);
      if (existing) return JSON.parse(JSON.stringify(existing));
      const meta = dataClasses.value.find((item) => item.className === className);
      const fieldPermissions = Object.fromEntries((meta?.matrixRows ?? []).map((row) => [row.key, 0]));
      return { fieldPermissions, rowPermission: "" };
    }

    const configuredDataClasses = computed(() =>
      dataClasses.value.filter((item) => Boolean(classDraftEntry(item.className))),
    );
    const dataDrawerOpen = ref(false);

    function openDataClassPicker() {
      if (savePolicyUnavailableReason.value || isFullDataPolicy.value) return;
      instance.state.setState({ pickedDataClasses: [], addingDataClasses: true });
    }

    function confirmDataClassPicker(keys) {
      const handle = formHandle.value;
      if (!handle || !keys.length) return;
      for (const className of keys) {
        handle.set(`/dataPermissions/${escapePointer(className)}`, initialClassDraftEntry(className));
      }
      selectClass(keys[0]);
      dataDrawerOpen.value = true;
      instance.state.set("pickedDataClasses", []);
    }

    function openDataClassDrawer(className) {
      if (savePolicyUnavailableReason.value) return;
      selectClass(className);
      dataDrawerOpen.value = true;
    }

    function isSavedDataClass(className) {
      return dataClassSummaryMap.value.has(className);
    }

    function isUnconfiguredDataClass(item) {
      return !isSavedDataClass(item.className) && !hasColumnConfig(item.className) && !hasRowConfig(item.className);
    }

    function canRemoveDataClass(item) {
      return !isSavedDataClass(item.className);
    }

    function removeAddedDataClass(className) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const current = formValues.value.dataPermissions ?? {};
      const next = { ...current };
      delete next[className];
      handle.set("/dataPermissions", next);
      if (selectedDataClass.value === className) {
        selectedDataClass.value = "";
        dataDrawerOpen.value = false;
      }
    }

    function dataClassHasUnsavedChanges(item) {
      if (!baselineValues.value) return false;
      const saved = baselineValues.value.dataPermissions?.[item.className];
      if (!saved) return true;
      return JSON.stringify(saved) !== JSON.stringify(classDraftEntry(item.className));
    }

    function visibleFieldCount(item) {
      return dataClassSummaryMap.value.get(item.className)?.visibleFieldCount ?? 0;
    }

    function rowRuleSummary(item) {
      const row = classDraftEntry(item.className)?.rowPermission?.trim() ?? "";
      return row || "—";
    }

    // Keep the read-only primary key row synced with whether any editable field is granted in the drawer.
    watch(
      () => {
        const className = activeClass.value;
        if (!className) return null;
        const matrix = formValues.value.dataPermissions?.[className]?.fieldPermissions;
        return matrix ? { className, matrix } : null;
      },
      (current) => {
        if (!current || !formHandle.value) return;
        const pkKey = primaryKeyOf(current.className);
        if (!pkKey || !(pkKey in current.matrix)) return;
        const hasNonPk = Object.entries(current.matrix).some(([key, value]) => key !== pkKey && value !== 0);
        const expected = hasNonPk ? 1 : 0;
        if (current.matrix[pkKey] !== expected) {
          formHandle.value.set(`/dataPermissions/${escapePointer(current.className)}/fieldPermissions`, {
            ...current.matrix,
            [pkKey]: expected,
          });
        }
      },
      { deep: true },
    );

    // -------------------------------------------------------------------------
    // Header metadata, impact diff, navigation
    // -------------------------------------------------------------------------
    const inspectAddress = computed(() =>
      selectedKey.value
        ? panelAddress(state.values.value.membersPath, { inspectPolicy: selectedKey.value })
        : state.values.value.membersPath,
    );

    // Derived user attributes are defined on their own page; only who may define them is sent there.
    const userAttributeSaveOp = usePanelOperation("userAttributeAccess", "save", { entry: false });
    const userAttributesAddress = computed(() => {
      const path = state.values.value.userAttributesPath;
      const descriptor = userAttributeSaveOp.state.value.status === "ready" ? userAttributeSaveOp.state.value.value?.save : null;
      return path && descriptor && !descriptor.unavailable ? path : "";
    });

    function roleDetailAddress(roleId) {
      return panelAddress(state.values.value.roleDetailPath, { selected: roleId });
    }

    const basicEditOpen = ref(false);
    const usageOpen = ref(false);
    const usageRoles = computed(() => formValues.value.usageRoles ?? []);
    const usageCounts = computed(() => ({
      roles: formValues.value.usageRoleCount ?? 0,
      users: formValues.value.usageUserCount ?? 0,
    }));

    const baselineValues = ref(null);
    watch(
      [detailReady, formValues, () => Boolean(formHandle.value?.dirty.value)],
      ([ready, values, dirty]) => {
        if (ready && !dirty && values && Object.keys(values).length > 0) {
          baselineValues.value = JSON.parse(JSON.stringify(values));
        }
      },
      { immediate: true },
    );
    watch(selectedKey, () => {
      moreActionsOpen.value = false;
      baselineValues.value = null;
      expandedOpGroups.value = new Set();
      collapsedEntryApps.value = new Set();
      expandedEntries.value = new Set();
      expandedObjectKinds.value = new Set();
      lastEntryRevoke.value = null;
      grantSearchComposing.value = false;
      grantSearchDraft.value = "";
      grantSearch.value = "";
      onlyGranted.value = false;
    });
    watch(() => Boolean(formHandle.value?.dirty.value), (dirty) => {
      if (!dirty) {
        lastEntryRevoke.value = null;
      }
    });

    function diffLeafCounts(base, current) {
      const counts = { added: 0, modified: 0, removed: 0 };
      if (JSON.stringify(base) === JSON.stringify(current)) return counts;
      if (Array.isArray(base) || Array.isArray(current)) {
        const left = Array.isArray(base) ? base.map((item) => JSON.stringify(item)) : [];
        const right = Array.isArray(current) ? current.map((item) => JSON.stringify(item)) : [];
        const remaining = [...right];
        for (const item of left) {
          const index = remaining.indexOf(item);
          if (index >= 0) remaining.splice(index, 1);
          else counts.removed += 1;
        }
        counts.added += remaining.length;
        return counts;
      }
      if (base && current && typeof base === "object" && typeof current === "object") {
        for (const key of new Set([...Object.keys(base), ...Object.keys(current)])) {
          if (!(key in current)) counts.removed += 1;
          else if (!(key in base)) counts.added += 1;
          else {
            const nested = diffLeafCounts(base[key], current[key]);
            counts.added += nested.added;
            counts.modified += nested.modified;
            counts.removed += nested.removed;
          }
        }
        return counts;
      }
      counts.modified = 1;
      return counts;
    }

    const draftDiff = computed(() => {
      const empty = { added: 0, modified: 0, removed: 0, roles: usageCounts.value.roles, users: usageCounts.value.users };
      if (!baselineValues.value || !formHandle.value?.dirty.value) return empty;
      const total = { ...empty };
      for (const key of Object.keys(formValues.value)) {
        if (READ_ONLY_VALUE_KEYS.has(key)) continue;
        const part = diffLeafCounts(baselineValues.value[key], formValues.value[key]);
        total.added += part.added;
        total.modified += part.modified;
        total.removed += part.removed;
      }
      return total;
    });

    const moreActionsOpen = ref(false);

    function openBasicEdit() {
      if (savePolicyUnavailableReason.value) return;
      moreActionsOpen.value = false;
      basicEditOpen.value = true;
    }

    function closeMoreActions() {
      moreActionsOpen.value = false;
    }

    function goBack() {
      void navigateBack(state.values.value.catalogPath);
    }

    function retry() {
      instance.refreshObjects();
    }

    function onSaved() {
      lastEntryRevoke.value = null;
    }

    return {
      t,
      selectedKey,
      recordStatus,
      detailReady,
      recordErrorText,
      formDraft,
      savePolicyUnavailableReason,
      formValues,
      basicEditOpen,
      moreActionsOpen,
      openBasicEdit,
      closeMoreActions,
      usageOpen,
      usageRoles,
      usageCounts,
      draftDiff,
      hasAllManagementSwitch,
      hasManagementOperationsField,
      isAllManagementOperations,
      toggleAllManagementOperations,
      managementGroupRows,
      managementOperationStats,
      selectedManagementOpSet,
      expandedOpGroups,
      toggleOpGroupExpanded,
      toggleManagementGroup,
      toggleManagementOperation,
      applyManagementReadOnly,
      clearManagementOperations,
      hasObjectGrants,
      grantRestrictionNotice,
      tabOptions,
      activeTab,
      setTab,
      entryApplications,
      entryStats,
      selectedEntrySet,
      isGlobalEntryWildcard,
      isAppEntryWildcard,
      isEntryCoveredByWildcard,
      isEntryEffectivelyGranted,
      toggleGlobalEntryWildcard,
      toggleAppEntryWildcard,
      isEntryAppExpanded,
      toggleEntryAppExpanded,
      expandedEntries,
      toggleEntryExpanded,
      isEntryObjectGap,
      entryGapCount,
      toggleEntry,
      toggleEntryAppGroup,
      selectAllEntries,
      clearAllEntries,
      lastEntryRevoke,
      undoEntryRevoke,
      effectiveLevels,
      draftObjectTier,
      draftActionExecRow,
      draftActionEdit,
      isObjectCoveredByKindWildcard,
      canEditField,
      canActionExecute,
      canActionEdit,
      setObjectTier,
      toggleActionExecute,
      updateActionScope,
      toggleActionEdit,
      fillObjectGap,
      scopeKindOptions,
      isRelativeScope,
      grantSearchDraft,
      onGrantSearchInput,
      onGrantSearchCompositionStart,
      onGrantSearchCompositionEnd,
      onGrantSearchClear,
      onlyGranted,
      objectCatalogStats,
      grantedWildcardKindCount,
      objectLayerGroups,
      objectKindBulkLevels,
      canSetObjectKind,
      canClearObjectKind,
      applyObjectKindTier,
      clearObjectKind,
      isObjectKindExpanded,
      toggleObjectKindExpanded,
      inspectAddress,
      userAttributesAddress,
      hasFullDataSwitch,
      hasDataPermissions,
      isFullDataPolicy,
      toggleFullData,
      dataClasses,
      activeClassMeta,
      activeClassParent,
      hasColumnConfig,
      hasRowConfig,
      classHasError,
      dataPermissionsError,
      configuredDataClasses,
      openDataClassPicker,
      confirmDataClassPicker,
      dataDrawerOpen,
      openDataClassDrawer,
      isUnconfiguredDataClass,
      canRemoveDataClass,
      removeAddedDataClass,
      dataClassHasUnsavedChanges,
      visibleFieldCount,
      rowRuleSummary,
      goBack,
      roleDetailAddress,
      retry,
      onSaved,
    };
  },
});
