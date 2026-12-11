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

function objectItemKey(item) {
  return `${item.kind}:${item.id}:${item.verb}`;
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

function escapePointer(segment) {
  return String(segment).replaceAll("~", "~0").replaceAll("/", "~1");
}

function unescapePointer(segment) {
  return String(segment).replaceAll("~1", "/").replaceAll("~0", "~");
}

function countGrantedMatrixRows(map) {
  return Object.values(map).filter((tier) => tier !== "none").length;
}

function arrayFieldValues(values, fieldName) {
  return values[fieldName];
}

function fieldNameOf(pointer) {
  return pointer.replace(/^\//u, "");
}

await mountPanel({
  setup() {
    const ctx = usePanelContext();
    const { instance, navigateBack, notify } = ctx;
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
    const savePolicyUnavailableReason = computed(() => {
      if (savePolicyOp.state.value.status !== "ready") return "";
      const reason = savePolicyOp.state.value.value?.save?.unavailable?.reason;
      return typeof reason === "string" ? reason.trim() : "";
    });
    const formHandle = computed(() => (detailReady.value ? instance.forms.handle("policyForm") ?? null : null));
    const formFields = computed(() => formHandle.value?.fields.value ?? []);
    const formValues = computed(() => formHandle.value?.values.value ?? {});

    function findField(path) {
      return formFields.value.find((field) => field.path === path) ?? null;
    }

    function fieldHasError(path) {
      const errors = formHandle.value?.errors.value;
      if (!errors) return false;
      return Object.keys(errors).some((key) => key === path || key.startsWith(`${path}/`));
    }

    // -------------------------------------------------------------------------
    // Tabs: the owner hands over "kind × grantable verb × tab", the page draws no list of its own
    // -------------------------------------------------------------------------
    const grantVocabulary = computed(() =>
      formValues.value.postType === 3 ? formValues.value.grantVocabulary : [],
    );
    const hasGrantVocabulary = computed(() => grantVocabulary.value.length > 0);
    const grantRestrictionNotice = computed(() =>
      typeof formValues.value.grantRestrictionNotice === "string"
        ? formValues.value.grantRestrictionNotice.trim()
        : "",
    );

    const tabDefs = computed(() =>
      grantVocabulary.value.map((tab) => ({
        key: tab.key,
        label: tab.label,
        hint: tab.hint,
        kinds: tab.kinds.map((kind) => ({
          kind: kind.kind,
          label: kind.label,
          field: kind.field,
          fieldName: fieldNameOf(kind.field),
          verbs: kind.verbs,
          levels: kind.levels,
          supportsExecute: kind.supportsExecute,
          creationField: kind.creationField,
        })),
      })),
    );

    watch(
      tabDefs,
      (tabs) => {
        if (!tabs.length) return;
        const current = typeof state.values.value.tab === "string" ? state.values.value.tab : "";
        if (!current || !tabs.some((tab) => tab.key === current)) {
          state.set("tab", tabs[0].key);
        }
      },
      { immediate: true },
    );

    const activeTab = computed(() => {
      const current = typeof state.values.value.tab === "string" ? state.values.value.tab : "";
      if (current && tabDefs.value.some((tab) => tab.key === current)) return current;
      return tabDefs.value[0]?.key ?? "";
    });
    const tabOptions = computed(() =>
      tabDefs.value.map((tab) => ({
        value: tab.key,
        label: tab.label,
        grantedCount: tabGrantedCount(tab),
      })),
    );
    const activeTabDef = computed(() => tabDefs.value.find((tab) => tab.key === activeTab.value) ?? null);

    function setTab(nextTab) {
      if (typeof nextTab !== "string" || !nextTab) return;
      state.set("tab", nextTab);
    }

    /** What one field carries now: a granted tier per target, or the entries / kinds on a list field. */
    function grantedCountOfField(fieldName) {
      const value = formValues.value[fieldName];
      if (Array.isArray(value)) return value.length;
      return countGrantedMatrixRows(value);
    }

    function grantedCountOf(kind) {
      return grantedCountOfField(kind.fieldName);
    }

    /** A tab's badge: its kinds' own fields, plus each creation field once. */
    function tabGrantedCount(tab) {
      if (tab.key === "entry") {
        return tab.kinds.reduce((sum, kind) => sum + grantedCountOf(kind), 0);
      }
      const createCount = grantedCountOfField("createKinds");
      return allObjectGrantRows.value.length + createCount;
    }

    // -------------------------------------------------------------------------
    // Interface policy: function group table (group, op count with expandable names, view, change)
    // -------------------------------------------------------------------------
    const managementGroupsField = computed(() => findField("/managementGroups"));
    const hasManagementGroupsField = computed(() => Boolean(managementGroupsField.value));
    const managementGroupCatalog = computed(() => {
      const raw = formValues.value.managementGroupCatalog;
      return Array.isArray(raw) ? raw : [];
    });
    const managementGroupValues = computed(() => {
      const raw = formValues.value.managementGroups;
      return raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    });

    const expandedOpGroups = ref(new Set());
    function toggleOpGroupExpanded(groupId) {
      const next = new Set(expandedOpGroups.value);
      if (next.has(groupId)) next.delete(groupId);
      else next.add(groupId);
      expandedOpGroups.value = next;
    }

    const managementGroupRows = computed(() => {
      const granted = managementGroupValues.value;
      return managementGroupCatalog.value.map((group) => {
        const levels = Array.isArray(group.levels) ? group.levels : [];
        const supportsRead = levels.includes("READ");
        const supportsChange = levels.includes("CHANGE");
        const access = granted[group.groupId] ?? null;
        return {
          groupId: group.groupId,
          name: group.name,
          description: typeof group.description === "string" && group.description.trim() ? group.description.trim() : "",
          operationCount: group.operationCount,
          operations: Array.isArray(group.operations) ? group.operations : [],
          supportsRead,
          supportsChange,
          readChecked: access === "READ" || (access === "CHANGE" && supportsRead),
          changeChecked: access === "CHANGE",
        };
      });
    });

    const managementGroupStats = computed(() => ({
      selected: managementGroupRows.value.filter((row) => row.readChecked || row.changeChecked).length,
      total: managementGroupRows.value.length,
    }));

    function toggleManagementGroup(group, level, checked) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const next = { ...managementGroupValues.value };
      if (level === "CHANGE") {
        if (checked) {
          next[group.groupId] = "CHANGE";
        } else if (group.supportsRead) {
          next[group.groupId] = "READ";
        } else {
          delete next[group.groupId];
        }
      } else {
        if (checked) {
          next[group.groupId] = "READ";
        } else {
          delete next[group.groupId];
        }
      }
      handle.set("/managementGroups", next);
    }

    function applyManagementReadOnly() {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const next = {};
      for (const group of managementGroupRows.value) {
        if (group.supportsRead) {
          next[group.groupId] = "READ";
        }
      }
      handle.set("/managementGroups", next);
    }

    function clearManagementGroups() {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      handle.set("/managementGroups", {});
    }

    // -------------------------------------------------------------------------
    // Entry-and-object policy: 4.x menu tree, live gaps, companion objects, revoke & undo
    // -------------------------------------------------------------------------
    const entryField = computed(() => findField("/entryIds"));
    const hasObjectGrants = computed(() => hasGrantVocabulary.value && Boolean(entryField.value));
    const entryOptions = computed(() => (entryField.value ? entryField.value.control.options : []));
    const selectedEntrySet = computed(() => new Set(arrayFieldValues(formValues.value, "entryIds") ?? []));
    const entryStats = computed(() => ({
      selected: selectedEntrySet.value.size,
      total: entryOptions.value.length,
    }));
    const entryAppGroups = computed(() => {
      const byApp = new Map();
      for (const option of entryOptions.value) {
        const access = entryAccessById.value.get(option.value);
        const rawValue = String(option.value);
        const appId = access?.appId ?? (rawValue.includes("/") ? rawValue.slice(0, rawValue.indexOf("/")) : rawValue);
        const appLabel = option.groupPath[0];
        let app = byApp.get(appId);
        if (!app) {
          app = { appId, label: appLabel, values: [], options: [] };
          byApp.set(appId, app);
        }
        app.values.push(option.value);
        app.options.push(option);
      }
      const selectedSet = selectedEntrySet.value;
      return [...byApp.values()].map((app) => {
        const selectedCount = app.values.filter((val) => selectedSet.has(val)).length;
        return {
          appId: app.appId,
          label: app.label,
          values: app.values,
          options: app.options,
          selectedCount,
          totalCount: app.values.length,
          allSelected: app.values.length > 0 && selectedCount === app.values.length,
          partialSelected: selectedCount > 0 && selectedCount < app.values.length,
        };
      });
    });

    function entryTechnicalId(option) {
      return option.description || String(option.value);
    }

    const kindMetaByKind = computed(() => {
      const map = new Map();
      for (const tab of tabDefs.value) {
        for (const kind of tab.kinds) {
          map.set(kind.kind, kind);
        }
      }
      return map;
    });

    const entryAccess = computed(() => formValues.value.entryAccess ?? null);
    const entryAccessById = computed(() => {
      const entries = entryAccess.value?.entries ?? [];
      return new Map(entries.map((item) => [item.entryId, item]));
    });
    const entryAccessCanManage = computed(() => Boolean(entryAccess.value?.canManage));

    function editableTierOptions(row) {
      return row.tierOptions.filter((option) => option.value !== "none");
    }

    const inspectHref = computed(() =>
      selectedKey.value
        ? `#${panelAddress(state.values.value.membersPath, { inspectPolicy: selectedKey.value })}`
        : `#${state.values.value.membersPath}`,
    );

    // Derived user attributes are defined on their own page; only who may define them is sent there.
    const userAttributeSaveOp = usePanelOperation("userAttributeAccess", "save", { entry: false });
    const userAttributesHref = computed(() => {
      const path = state.values.value.userAttributesPath;
      const descriptor = userAttributeSaveOp.state.value.status === "ready" ? userAttributeSaveOp.state.value.value?.save : null;
      return path && descriptor && !descriptor.unavailable ? `#${path}` : "";
    });

    function roleDetailHref(roleId) {
      return `#${panelAddress(state.values.value.roleDetailPath, { selected: roleId })}`;
    }

    // -------------------------------------------------------------------------
    // Entry-and-object policy: granted-only tables, object picker, entry usage and removal
    // -------------------------------------------------------------------------
    const grantSearch = ref("");
    const grantSearchDraft = ref("");
    const grantSearchComposing = ref(false);
    const grantKindFilter = ref("all");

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
    const entryUsageMap = computed(() => {
      const usage = {};
      for (const item of formValues.value.entryUsage) {
        usage[objectUsageKey(item.kind, item.id)] = item.entries;
      }
      return usage;
    });

    function objectUsageKey(kind, id) {
      return `${kind}\0${id}`;
    }

    function matrixMeta(kind) {
      const field = findField(kind.field);
      const control = field?.control;
      return {
        rows: control.rows,
        options: control.options,
      };
    }

    function tierLabel(options, value) {
      return options.find((option) => option.value === value)?.label ?? value;
    }

    function entryLabelsFor(kind, id) {
      const entries = entryUsageMap.value[objectUsageKey(kind, id)];
      return entries === undefined ? [] : entries;
    }

    function matrixGrantRows(kind) {
      const value = formValues.value[kind.fieldName];
      const meta = matrixMeta(kind);
      const rowMetaByKey = new Map(meta.rows.map((row) => [row.key, row]));
      return Object.entries(value)
        .filter(([, tier]) => tier !== "none")
        .map(([id, tier]) => {
          const rowMeta = rowMetaByKey.get(id);
          return {
            rowType: "matrix", kind: kind.kind, kindLabel: kind.label, fieldName: kind.fieldName,
            objectId: id, label: rowMeta.label, badge: rowMeta.badge ?? "", description: rowMeta.description ?? "",
            tier, tierOptions: meta.options, index: null,
            tierLabel: tierLabel(meta.options, tier), usage: entryLabelsFor(kind.kind, id),
          };
        });
    }

    function actionOptions() {
      const field = findField("/actionGrants");
      const itemFields = field.control.itemFields;
      const actionField = itemFields.find((item) => item.path === "/actionId");
      return actionField.control.options;
    }

    function actionGrantRows(kind) {
      const execRows = Array.isArray(formValues.value.actionGrants) ? formValues.value.actionGrants : [];
      const editMap = formValues.value.actionEditGrants && typeof formValues.value.actionEditGrants === "object"
        ? formValues.value.actionEditGrants
        : {};
      const optByValue = new Map(actionOptions().map((option) => [option.value, option]));
      const editMeta = matrixMeta({ field: "/actionEditGrants" });
      const editMetaByKey = new Map(editMeta.rows.map((row) => [row.key, row]));
      const execIndexById = new Map();
      execRows.forEach((row, index) => {
        if (row?.actionId && !execIndexById.has(row.actionId)) execIndexById.set(row.actionId, index);
      });
      const orderedIds = new Set([...execIndexById.keys()]);
      for (const [id, tier] of Object.entries(editMap)) {
        if (tier !== "none") orderedIds.add(id);
      }
      const canExecute = kind.verbs.includes("EXECUTE") && !findField("/actionGrants")?.readOnly;
      const canEdit = kind.verbs.includes("EDIT") && !findField("/actionEditGrants")?.readOnly;
      return [...orderedIds].map((actionId) => {
        const execIndex = execIndexById.has(actionId) ? execIndexById.get(actionId) : -1;
        const execRow = execIndex >= 0 ? execRows[execIndex] : null;
        const editGranted = editMap[actionId] && editMap[actionId] !== "none";
        const opt = optByValue.get(actionId);
        const editRow = editMetaByKey.get(actionId);
        const label = opt?.label ?? editRow?.label ?? actionId;
        const badge = opt?.badge ?? editRow?.badge ?? "";
        const description = opt?.description ?? editRow?.description ?? "";
        return {
          rowType: "action",
          kind: kind.kind,
          kindLabel: kind.label,
          fieldName: "actionGrants",
          objectId: actionId,
          label,
          badge,
          description,
          execute: execRow !== null,
          edit: Boolean(editGranted),
          canExecute,
          canEdit,
          scopeKind: execRow?.scopeKind ?? "all",
          className: execRow?.className ?? "",
          field: execRow?.field ?? "",
          index: execIndex,
          tier: execRow !== null ? "execute" : "edit",
          tierLabel: execRow !== null ? t("detail.permissionExecute") : t("detail.actionEdit"),
          tierOptions: [],
          scopeSummary: execRow ? formatGrantScope({ kind: execRow.scopeKind, className: execRow.className, field: execRow.field }) : "",
          usage: entryLabelsFor(kind.kind, actionId),
        };
      });
    }

    const createKindsField = computed(() => findField("/createKinds"));
    const createKindOptions = computed(() => createKindsField.value?.control?.options ?? []);
    const selectedCreateKindSet = computed(() => new Set(arrayFieldValues(formValues.value, "createKinds") ?? []));
    const createKindsReadOnly = computed(() => Boolean(createKindsField.value?.readOnly));

    function toggleCreateKind(kindCode, checked) {
      const handle = formHandle.value;
      if (!handle || createKindsReadOnly.value || savePolicyUnavailableReason.value) return;
      const next = new Set(selectedCreateKindSet.value);
      if (checked) next.add(kindCode);
      else next.delete(kindCode);
      handle.set("/createKinds", [...next]);
    }

    const allObjectGrantRows = computed(() => {
      const rows = [];
      for (const tab of tabDefs.value.filter((item) => item.key !== "entry")) {
        for (const kind of tab.kinds) {
          if (kind.fieldName === "actionGrants") rows.push(...actionGrantRows(kind));
          else rows.push(...matrixGrantRows(kind));
        }
      }
      return rows;
    });

    const objectGrantRows = computed(() => {
      const tab = activeTabDef.value;
      if (!tab || tab.key === "entry") return [];
      return allObjectGrantRows.value;
    });

    const grantKindOptions = computed(() => {
      const counts = new Map();
      for (const row of objectGrantRows.value) counts.set(row.kindLabel, (counts.get(row.kindLabel) ?? 0) + 1);
      return [
        { value: "all", label: t("detail.allKindsWithCount", { count: objectGrantRows.value.length }) },
        ...[...counts.entries()].map(([label, count]) => ({ value: label, label: `${label} (${count})` })),
      ];
    });

    const filteredGrantRows = computed(() => {
      const keyword = grantSearch.value.trim().toLowerCase();
      return objectGrantRows.value.filter((row) => {
        if (grantKindFilter.value !== "all" && row.kindLabel !== grantKindFilter.value) return false;
        if (!keyword) return true;
        return row.label.toLowerCase().includes(keyword) || row.objectId.toLowerCase().includes(keyword);
      });
    });

    function setMatrixTier(row, tier) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const current = formValues.value[row.fieldName];
      const next = { ...current };
      if (!tier || tier === "none") delete next[row.objectId];
      else next[row.objectId] = tier;
      handle.set(`/${row.fieldName}`, next);
    }

    function toggleActionExecute(row, checked) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const rows = [...(formValues.value.actionGrants ?? [])];
      if (checked) {
        if (rows.some((item) => item.actionId === row.objectId)) return;
        rows.push({ actionId: row.objectId, scopeKind: "all", className: "", field: "" });
        handle.set("/actionGrants", rows);
      } else {
        const next = rows.filter((item) => item.actionId !== row.objectId);
        handle.set("/actionGrants", next);
      }
    }

    function updateActionScope(row, patch) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const rows = [...(formValues.value.actionGrants ?? [])];
      const idx = rows.findIndex((item) => item.actionId === row.objectId);
      if (idx < 0) return;
      const current = rows[idx];
      const nextKind = patch.scopeKind ?? current.scopeKind ?? "all";
      const nextClassName = nextKind === "all" ? "" : (patch.className ?? current.className ?? "");
      const nextField = nextKind === "all" ? "" : (patch.field ?? current.field ?? "");
      rows[idx] = { ...current, scopeKind: nextKind, className: nextClassName, field: nextField };
      handle.set("/actionGrants", rows);
    }

    function toggleActionEdit(row, checked) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      const current = formValues.value.actionEditGrants ?? {};
      const next = { ...current };
      if (checked) next[row.objectId] = "edit";
      else delete next[row.objectId];
      handle.set("/actionEditGrants", next);
    }

    function removeGrantRow(row) {
      const handle = formHandle.value;
      if (!handle || savePolicyUnavailableReason.value) return;
      if (row.rowType === "matrix") {
        setMatrixTier(row, "none");
      } else if (row.rowType === "action") {
        const nextExec = (formValues.value.actionGrants ?? []).filter((item) => item.actionId !== row.objectId);
        handle.set("/actionGrants", nextExec);
        const currentEdit = formValues.value.actionEditGrants ?? {};
        if (row.objectId in currentEdit) {
          const nextEdit = { ...currentEdit };
          delete nextEdit[row.objectId];
          handle.set("/actionEditGrants", nextEdit);
        }
      }
    }

    const pickerKind = computed({
      get: () => {
        const value = state.values.value.objectPickerField;
        return typeof value === "string" ? value : "";
      },
      set: (value) => instance.state.set("objectPickerField", value),
    });
    const pickerTier = ref("");

    function kindSupportsPicker(kind) {
      if (kind.fieldName === "actionGrants") {
        return (kind.verbs.includes("EXECUTE") && !findField("/actionGrants")?.readOnly)
          || (kind.verbs.includes("EDIT") && !findField("/actionEditGrants")?.readOnly);
      }
      return kind.verbs.some((verb) => verb !== "CREATE")
        && matrixMeta(kind).options.some((option) => option.value !== "none");
    }

    const pickerKindOptions = computed(() => {
      const tab = activeTabDef.value;
      if (!tab || tab.key === "entry") return [];
      const kindEntries = tab.kinds
        .filter((kind) => kindSupportsPicker(kind))
        .map((kind) => ({ value: kind.fieldName, label: kind.label, kind }));
      if (!kindEntries.length) return [];
      return [
        { value: "all", label: t("detail.allKinds"), all: true },
        ...kindEntries,
      ];
    });

    const pickerKindDef = computed(() => pickerKindOptions.value.find((option) => option.value === pickerKind.value) ?? null);

    const pickerTierOptions = computed(() => {
      const def = pickerKindDef.value;
      if (!def || def.all || def.kind?.fieldName === "actionGrants") return [];
      return matrixMeta(def.kind).options.filter((option) => option.value !== "none");
    });

    watch(pickerKind, () => {
      instance.state.set("pickedObjects", []);
      pickerTier.value = pickerTierOptions.value[0]?.value ?? "";
    });

    watch(pickerTierOptions, (options) => {
      if (!options.some((option) => option.value === pickerTier.value)) {
        pickerTier.value = options[0]?.value ?? "";
      }
    });

    function openGrantPicker() {
      if (savePolicyUnavailableReason.value) return;
      const first = pickerKindOptions.value[0];
      instance.state.setState({
        objectPickerField: first?.value ?? "all",
        pickedObjects: [],
        addingObjects: true,
      });
      pickerTier.value = pickerTierOptions.value[0]?.value ?? "";
    }

    function addObjectByDefaultTier(handle, id) {
      const tab = activeTabDef.value;
      if (!tab) return;
      for (const kind of tab.kinds) {
        if (!kindSupportsPicker(kind)) continue;
        if (kind.fieldName === "actionGrants") {
          const hasAction = actionOptions().some((opt) => opt.value === id)
            || matrixMeta({ field: "/actionEditGrants" }).rows.some((r) => r.key === id);
          if (hasAction) {
            if (kind.verbs.includes("EXECUTE") && !findField("/actionGrants")?.readOnly) {
              const rows = [...(formValues.value.actionGrants ?? [])];
              if (!rows.some((item) => item.actionId === id)) {
                rows.push({ actionId: id, scopeKind: "all", className: "", field: "" });
                handle.set("/actionGrants", rows);
              }
            } else {
              const current = formValues.value.actionEditGrants ?? {};
              handle.set("/actionEditGrants", { ...current, [id]: "edit" });
            }
            return;
          }
          continue;
        }
        const meta = matrixMeta(kind);
        if (meta.rows.some((r) => r.key === id)) {
          const defaultTier = meta.options.find((opt) => opt.value !== "none")?.value;
          if (defaultTier) {
            const current = formValues.value[kind.fieldName] ?? {};
            handle.set(`/${kind.fieldName}`, { ...current, [id]: defaultTier });
          }
          return;
        }
      }
    }

    function confirmGrantPicker(keys) {
      const handle = formHandle.value;
      const def = pickerKindDef.value;
      if (!handle || !def || !keys.length) return;
      if (def.all) {
        for (const id of keys) addObjectByDefaultTier(handle, id);
      } else if (def.kind.fieldName === "actionGrants") {
        if (def.kind.verbs.includes("EXECUTE") && !findField("/actionGrants")?.readOnly) {
          const rows = [...(formValues.value.actionGrants ?? [])];
          for (const id of keys) {
            if (!rows.some((item) => item.actionId === id)) {
              rows.push({ actionId: id, scopeKind: "all", className: "", field: "" });
            }
          }
          handle.set("/actionGrants", rows);
        } else {
          const next = { ...(formValues.value.actionEditGrants ?? {}) };
          for (const id of keys) next[id] = "edit";
          handle.set("/actionEditGrants", next);
        }
      } else {
        if (!pickerTier.value) return;
        const current = formValues.value[def.kind.fieldName] ?? {};
        const next = { ...current };
        for (const id of keys) next[id] = pickerTier.value;
        handle.set(`/${def.kind.fieldName}`, next);
      }
      instance.state.set("pickedObjects", []);
    }

    // -------------------------------------------------------------------------
    // Business data policy: data permissions per class
    // -------------------------------------------------------------------------
    const dataPermissionsField = computed(() => findField("/dataPermissions"));
    const hasDataPermissions = computed(() => Boolean(dataPermissionsField.value));

    const dataClasses = computed(() => {
      const field = dataPermissionsField.value;
      if (!field) return [];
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

    const classSearch = ref("");
    const filteredClasses = computed(() => {
      const keyword = classSearch.value.trim().toLowerCase();
      if (!keyword) return dataClasses.value;
      return dataClasses.value.filter(
        (item) => item.label.toLowerCase().includes(keyword) || item.className.toLowerCase().includes(keyword),
      );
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
      if (savePolicyUnavailableReason.value) return;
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

    const basicEditOpen = ref(false);
    const usageOpen = ref(false);
    const usageRoles = computed(() => formValues.value.usageRoles);
    const usageCounts = computed(() => ({
      roles: formValues.value.usageRoleCount,
      users: formValues.value.usageUserCount,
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
      broughtExpanded.value = false;
    });
    watch(() => Boolean(formHandle.value?.dirty.value), (dirty) => {
      if (!dirty) {
        broughtExpanded.value = false;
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
        if ([
          "grantVocabulary",
          "grantRestrictionNotice",
          "managementGroupCatalog",
          "usageRoles",
          "usageRoleCount",
          "usageUserCount",
          "entryUsage",
          "entryAccess",
        ].includes(key)) continue;
        const part = diffLeafCounts(baselineValues.value[key], formValues.value[key]);
        total.added += part.added;
        total.modified += part.modified;
        total.removed += part.removed;
      }
      return total;
    });

    // -------------------------------------------------------------------------
    // Navigation, saves, deletes
    // -------------------------------------------------------------------------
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
      broughtExpanded.value = false;
      notify({ kind: "success", text: t("detail.saved") });
    }

    // -------------------------------------------------------------------------
    // Direct entry selection, live gaps, fill-gaps, companion choices, revoke & undo
    // -------------------------------------------------------------------------
    const fillEntryGapsOp = usePanelOperation("policyAccess", "fillEntryGaps", { entry: false });
    const fillingEntryId = ref("");
    const broughtExpanded = ref(false);

    const scopeKindOptions = computed(() => {
      const itemFields = findField("/actionGrants")?.control?.itemFields ?? [];
      const scopeField = itemFields.find((item) => item.path === "/scopeKind");
      return scopeField?.control?.options ?? [];
    });

    function scopeKindLabel(kind) {
      return scopeKindOptions.value.find((opt) => opt.value === kind)?.label ?? String(kind ?? "");
    }

    function formatGrantScope(scope) {
      const label = scopeKindLabel(scope.kind);
      if (scope.kind === "all" || !scope.className) return label;
      return `${label} (${scope.className}${scope.field ? `.${scope.field}` : ""})`;
    }

    function isRelativeScope(kind) {
      return RELATIVE_SCOPE_KINDS.has(kind);
    }

    const savedEntrySet = computed(() => new Set(baselineValues.value?.entryIds ?? formValues.value.entryIds ?? []));
    const newlyCheckedEntryIds = computed(() =>
      [...selectedEntrySet.value].filter((entryId) => !savedEntrySet.value.has(entryId)),
    );
    const removedEntryIds = computed(() =>
      [...savedEntrySet.value].filter((entryId) => !selectedEntrySet.value.has(entryId)),
    );

    const companionChoices = computed(() => {
      const raw = formValues.value.entryCompanionChoices;
      if (!raw || typeof raw !== "object") return { excluded: [], actionScopes: {} };
      return {
        excluded: Array.isArray(raw.excluded) ? raw.excluded : [],
        actionScopes: raw.actionScopes && typeof raw.actionScopes === "object" ? raw.actionScopes : {},
      };
    });

    const excludedCompanionKeySet = computed(() =>
      new Set(companionChoices.value.excluded.map((item) => objectItemKey(item))),
    );

    function setCompanionChoices(handle, next) {
      const cleanExcluded = next.excluded ?? [];
      const cleanScopes = next.actionScopes ?? {};
      handle.set("/entryCompanionChoices", {
        excluded: cleanExcluded,
        actionScopes: cleanScopes,
      });
    }

    function fieldNameForObjectKind(kind) {
      return kindMetaByKind.value.get(kind)?.fieldName ?? null;
    }

    function isObjectGrantedInValues(values, obj) {
      if (!values) return false;
      if (obj.kind === "ACTION" && obj.verb === "EXECUTE") {
        return Array.isArray(values.actionGrants) && values.actionGrants.some((row) => row.actionId === obj.id);
      }
      const fieldName = fieldNameForObjectKind(obj.kind);
      if (!fieldName) return false;
      const tier = values[fieldName]?.[obj.id];
      return Boolean(tier && tier !== "none");
    }

    function isObjectGrantedInDraft(obj) {
      return isObjectGrantedInValues(formValues.value, obj);
    }

    function objectKeysUsedByEntries(entryIds) {
      const keys = new Set();
      for (const entryId of entryIds) {
        const access = entryAccessById.value.get(entryId);
        for (const obj of access?.objects ?? []) {
          if (obj.grantable) keys.add(objectItemKey(obj));
        }
      }
      return keys;
    }

    function pruneCompanionChoicesForEntries(handle, orderedNext) {
      const nextNewlyChecked = orderedNext.filter((entryId) => !savedEntrySet.value.has(entryId));
      const candidateKeys = new Set();
      const candidateActionIds = new Set();
      for (const entryId of nextNewlyChecked) {
        const access = entryAccessById.value.get(entryId);
        for (const obj of access?.objects ?? []) {
          if (!obj.grantable || obj.alreadyGranted) continue;
          candidateKeys.add(objectItemKey(obj));
          if (obj.kind === "ACTION" && obj.verb === "EXECUTE") candidateActionIds.add(obj.id);
        }
      }
      const current = companionChoices.value;
      const nextExcluded = current.excluded.filter((item) => candidateKeys.has(objectItemKey(item)));
      const nextScopes = Object.fromEntries(
        Object.entries(current.actionScopes).filter(([actionId]) => candidateActionIds.has(actionId)),
      );
      if (
        nextExcluded.length !== current.excluded.length
        || Object.keys(nextScopes).length !== Object.keys(current.actionScopes).length
      ) {
        setCompanionChoices(handle, { excluded: nextExcluded, actionScopes: nextScopes });
      }
    }

    function applyEntrySelection(targetIds, checked) {
      const handle = formHandle.value;
      if (!handle || !targetIds.length || savePolicyUnavailableReason.value) return;
      const nextSet = new Set(selectedEntrySet.value);
      for (const id of targetIds) {
        if (checked) nextSet.add(id);
        else nextSet.delete(id);
      }
      const orderedNext = entryOptions.value.map((opt) => opt.value).filter((id) => nextSet.has(id));
      for (const id of nextSet) {
        if (!orderedNext.includes(id)) orderedNext.push(id);
      }
      handle.set("/entryIds", orderedNext);
      pruneCompanionChoicesForEntries(handle, orderedNext);
    }

    function toggleEntry(entryId, checked) {
      applyEntrySelection([entryId], checked);
    }

    function toggleEntryAppGroup(appGroup, checked) {
      applyEntrySelection(appGroup.values, checked);
    }

    function selectAllEntries() {
      applyEntrySelection(entryOptions.value.map((opt) => opt.value), true);
    }

    function clearAllEntries() {
      applyEntrySelection([...selectedEntrySet.value], false);
    }

    function undoEntryRevoke() {
      const handle = formHandle.value;
      if (!handle || !removedEntryIds.value.length) return;
      const nextSet = new Set(selectedEntrySet.value);
      for (const id of removedEntryIds.value) nextSet.add(id);
      const orderedNext = entryOptions.value.map((opt) => opt.value).filter((id) => nextSet.has(id));
      for (const id of nextSet) {
        if (!orderedNext.includes(id)) orderedNext.push(id);
      }
      handle.set("/entryIds", orderedNext);
    }

    const broughtCompanionObjects = computed(() => {
      if (!newlyCheckedEntryIds.value.length) return [];
      const byKey = new Map();
      const excluded = excludedCompanionKeySet.value;
      const scopes = companionChoices.value.actionScopes;
      for (const entryId of newlyCheckedEntryIds.value) {
        const access = entryAccessById.value.get(entryId);
        for (const obj of access?.objects ?? []) {
          const key = objectItemKey(obj);
          if (byKey.has(key)) continue;
          const kindMeta = kindMetaByKind.value.get(obj.kind);
          const isNewGrant = Boolean(obj.grantable && !obj.alreadyGranted);
          const customScope = scopes[obj.id];
          byKey.set(key, {
            ...obj,
            key,
            kindLabel: kindMeta?.label ?? obj.kind,
            isNewGrant,
            checked: isNewGrant && !excluded.has(key),
            actionScope: {
              scopeKind: customScope?.kind ?? "all",
              className: customScope?.className ?? obj.targetClass ?? "",
              field: customScope?.field ?? "",
            },
          });
        }
      }
      return [...byKey.values()];
    });

    const broughtGrantedCount = computed(() =>
      broughtCompanionObjects.value.filter((item) => item.isNewGrant && item.checked).length,
    );

    const draftRevokedItems = computed(() => {
      if (!removedEntryIds.value.length) return [];
      const remainingKeys = objectKeysUsedByEntries([...selectedEntrySet.value]);
      const byKey = new Map();
      for (const entryId of removedEntryIds.value) {
        const access = entryAccessById.value.get(entryId);
        for (const obj of access?.objects ?? []) {
          if (!obj.grantable || !obj.alreadyGranted) continue;
          const key = objectItemKey(obj);
          if (remainingKeys.has(key) || byKey.has(key)) continue;
          byKey.set(key, {
            key,
            kind: obj.kind,
            id: obj.id,
            verb: obj.verb,
            label: obj.label,
            existingScopes: obj.existingScopes ?? [],
          });
        }
      }
      return [...byKey.values()];
    });

    function toggleBroughtObject(item, checked) {
      const handle = formHandle.value;
      if (!handle || !item.isNewGrant) return;
      const current = companionChoices.value;
      const key = item.key;
      const nextExcluded = checked
        ? current.excluded.filter((entry) => objectItemKey(entry) !== key)
        : current.excluded.some((entry) => objectItemKey(entry) === key)
          ? current.excluded
          : [...current.excluded, { kind: item.kind, id: item.id, verb: item.verb }];
      setCompanionChoices(handle, { excluded: nextExcluded, actionScopes: current.actionScopes });
    }

    function updateBroughtActionScope(actionId, patch) {
      const handle = formHandle.value;
      if (!handle) return;
      const current = companionChoices.value;
      const existing = current.actionScopes[actionId];
      const nextKind = patch.scopeKind ?? existing?.kind ?? "all";
      const nextScope = nextKind === "all"
        ? { kind: "all" }
        : {
            kind: nextKind,
            className: patch.className ?? existing?.className ?? "",
            field: patch.field ?? existing?.field ?? "",
          };
      setCompanionChoices(handle, {
        excluded: current.excluded,
        actionScopes: { ...current.actionScopes, [actionId]: nextScope },
      });
    }

    function entryGapInfo(entryId) {
      const access = entryAccessById.value.get(entryId);
      if (!access || access.usedCount <= 0) return null;
      const isSaved = savedEntrySet.value.has(entryId);
      const excluded = excludedCompanionKeySet.value;
      const missingObjects = access.objects.filter((obj) => {
        if (!obj.grantable) return false;
        if (isSaved) return !obj.alreadyGranted && !isObjectGrantedInDraft(obj);
        return !obj.alreadyGranted && excluded.has(objectItemKey(obj));
      });
      const names = missingObjects.map((obj) => obj.label);
      const shortNames = names.length > 3 ? `${names.slice(0, 3).join("、")}…` : names.join("、");
      const canFill = isSaved && entryAccessCanManage.value && access.missingCount > 0;
      return {
        usedCount: access.usedCount,
        missingCount: missingObjects.length,
        shortMissingNames: shortNames,
        fullMissingNames: names.join("、"),
        canFill,
      };
    }

    async function fillEntryGap(entryId) {
      if (fillingEntryId.value) return;
      fillingEntryId.value = entryId;
      try {
        const answer = await fillEntryGapsOp.run({ entryId });
        if (isWriteSuccess(answer)) {
          const count = answer.response.outcome.data?.grantedObjectCount ?? 0;
          instance.refreshObjects();
          notify({ kind: "success", text: t("detail.entryFillSuccess", { count }) });
        } else {
          const err = writeOutcomeError(answer);
          if (err) notify({ kind: "error", text: t("detail.entryFillFailed", { message: err }) });
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        notify({ kind: "error", text: t("detail.entryFillFailed", { message }) });
      } finally {
        fillingEntryId.value = "";
      }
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
      grantVocabulary,
      hasGrantVocabulary,
      grantRestrictionNotice,
      tabOptions,
      activeTab,
      activeTabDef,
      setTab,
      grantedCountOf,
      tabGrantedCount,
      grantSearch,
      grantSearchDraft,
      onGrantSearchInput,
      onGrantSearchCompositionStart,
      onGrantSearchCompositionEnd,
      onGrantSearchClear,
      grantKindFilter,
      grantKindOptions,
      filteredGrantRows,
      setMatrixTier,
      toggleActionExecute,
      updateActionScope,
      toggleActionEdit,
      removeGrantRow,
      createKindOptions,
      selectedCreateKindSet,
      createKindsReadOnly,
      toggleCreateKind,
      pickerKind,
      pickerKindOptions,
      pickerTier,
      pickerTierOptions,
      openGrantPicker,
      confirmGrantPicker,
      hasManagementGroupsField,
      managementGroupRows,
      managementGroupStats,
      expandedOpGroups,
      toggleOpGroupExpanded,
      toggleManagementGroup,
      applyManagementReadOnly,
      clearManagementGroups,
      entryField,
      hasObjectGrants,
      entryOptions,
      entryStats,
      selectedEntrySet,
      entryAppGroups,
      entryTechnicalId,
      toggleEntry,
      toggleEntryAppGroup,
      selectAllEntries,
      clearAllEntries,
      newlyCheckedEntryIds,
      removedEntryIds,
      broughtExpanded,
      broughtCompanionObjects,
      broughtGrantedCount,
      toggleBroughtObject,
      updateBroughtActionScope,
      draftRevokedItems,
      undoEntryRevoke,
      entryGapInfo,
      fillingEntryId,
      fillEntryGap,
      editableTierOptions,
      inspectHref,
      userAttributesHref,
      hasDataPermissions,
      dataClasses,
      classSearch,
      filteredClasses,
      activeClass,
      activeClassMeta,
      activeClassParent,
      selectClass,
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
      roleDetailHref,
      retry,
      onSaved,
      scopeKindOptions,
      isRelativeScope,
      formatGrantScope,
    };
  },
});
