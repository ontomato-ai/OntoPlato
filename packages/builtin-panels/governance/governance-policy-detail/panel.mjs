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

function candidateKey(item) {
  return `${item.kind}:${item.id}:${item.verb}`;
}

function unwrapReadJson(result) {
  return result.value;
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
    // Interface policy (system interface permissions): management operations by owner group, view & change columns
    // -------------------------------------------------------------------------
    const managementOpsField = computed(() => findField("/managementOperationIds"));
    const hasManagementOpsField = computed(() => Boolean(managementOpsField.value));
    const managementOpOptions = computed(() => {
      if (!managementOpsField.value) return [];
      return managementOpsField.value.control.options;
    });
    const selectedManagementOpSet = computed(() => new Set(arrayFieldValues(formValues.value, "managementOperationIds")));
    const managementOpAccess = computed(() => formValues.value.managementOpAccess);
    const managementOpPresets = computed(() => {
      if (!managementOpsField.value) return [];
      return managementOpsField.value.control.presets;
    });

    function applyManagementOpPreset(preset) {
      const handle = formHandle.value;
      if (!handle) return;
      handle.set("/managementOperationIds", preset.values);
    }
    const managementOpStats = computed(() => ({
      selected: selectedManagementOpSet.value.size,
      total: managementOpOptions.value.length,
    }));

    const showOnlyGrantedOps = ref(true);
    const collapsedOpGroups = ref(new Set());
    function toggleOpGroupCollapsed(label) {
      const next = new Set(collapsedOpGroups.value);
      if (next.has(label)) next.delete(label);
      else next.add(label);
      collapsedOpGroups.value = next;
    }
    function visibleManagementRows(group) {
      return showOnlyGrantedOps.value ? group.rows.filter((row) => selectedManagementOpSet.value.has(row.value)) : group.rows;
    }

    /** Owners as rows toggles: one row per management operation, one column per access class. */
    const managementOpGroups = computed(() => {
      const byGroup = new Map();
      for (const option of managementOpOptions.value) {
        const groupLabel = option.groupPath[0];
        let group = byGroup.get(groupLabel);
        if (!group) {
          group = { label: groupLabel, values: [], rows: [], badgeCounts: new Map() };
          byGroup.set(groupLabel, group);
        }
        group.values.push(option.value);
        if (option.badge) {
          group.badgeCounts.set(option.badge, (group.badgeCounts.get(option.badge) ?? 0) + 1);
        }
        group.rows.push({
          value: option.value,
          label: option.label,
          read: managementOpAccess.value[option.value] !== "change",
        });
      }
      const selectedSet = selectedManagementOpSet.value;
      return [...byGroup.values()].map((group) => {
        const selectedCount = group.values.filter((val) => selectedSet.has(val)).length;
        return {
          label: group.label,
          values: group.values,
          rows: group.rows,
          selectedCount,
          totalCount: group.values.length,
          allSelected: group.values.length > 0 && selectedCount === group.values.length,
          partialSelected: selectedCount > 0 && selectedCount < group.values.length,
          badges: [...group.badgeCounts.entries()].map(([badge, count]) => ({ badge, count })),
        };
      });
    });

    function toggleManagementOp(value, checked) {
      const handle = formHandle.value;
      if (!handle || typeof value !== "string") return;
      const next = new Set(selectedManagementOpSet.value);
      if (checked) next.add(value);
      else next.delete(value);
      handle.set("/managementOperationIds", [...next]);
    }

    const visibleManagementOpGroups = computed(() =>
      showOnlyGrantedOps.value
        ? managementOpGroups.value.filter((group) => group.selectedCount > 0)
        : managementOpGroups.value,
    );

    // -------------------------------------------------------------------------
    // Entry-and-object policy: entries (through the entry grant only), pending, access inspection
    // -------------------------------------------------------------------------
    const entryField = computed(() => findField("/entryIds"));
    const hasObjectGrants = computed(() => hasGrantVocabulary.value && Boolean(entryField.value));
    const entryOptions = computed(() => {
      if (!entryField.value) return [];
      return entryField.value.control.options;
    });
    const selectedEntrySet = computed(() => new Set(arrayFieldValues(formValues.value, "entryIds")));
    const entryStats = computed(() => ({
      selected: selectedEntrySet.value.size,
      total: entryOptions.value.length,
    }));
    const grantedEntries = computed(() =>
      entryOptions.value.filter((option) => selectedEntrySet.value.has(option.value)),
    );
    const entryAppGroups = computed(() => {
      const byApp = new Map();
      for (const option of entryOptions.value) {
        const appLabel = option.groupPath[0];
        let app = byApp.get(appLabel);
        if (!app) {
          app = { label: appLabel, values: [] };
          byApp.set(appLabel, app);
        }
        app.values.push(option.value);
      }
      const selectedSet = selectedEntrySet.value;
      return [...byApp.values()].map((app) => {
        const selectedCount = app.values.filter((val) => selectedSet.has(val)).length;
        return {
          label: app.label,
          values: app.values,
          selectedCount,
          totalCount: app.values.length,
          allSelected: app.values.length > 0 && selectedCount === app.values.length,
        };
      });
    });

    const visibleEntryGroups = computed(() => entryAppGroups.value.filter((group) => group.selectedCount > 0));
    function entriesInGroup(group) {
      return entryOptions.value.filter((item) => group.values.includes(item.value) && selectedEntrySet.value.has(item.value));
    }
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
      if (!handle || createKindsReadOnly.value) return;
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
      if (!handle) return;
      const current = formValues.value[row.fieldName];
      const next = { ...current };
      if (!tier || tier === "none") delete next[row.objectId];
      else next[row.objectId] = tier;
      handle.set(`/${row.fieldName}`, next);
    }

    function toggleActionExecute(row, checked) {
      const handle = formHandle.value;
      if (!handle) return;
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
      if (!handle) return;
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
      if (!handle) return;
      const current = formValues.value.actionEditGrants ?? {};
      const next = { ...current };
      if (checked) next[row.objectId] = "edit";
      else delete next[row.objectId];
      handle.set("/actionEditGrants", next);
    }

    function removeGrantRow(row) {
      const handle = formHandle.value;
      if (!handle) return;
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

    const revokeOpen = ref(false);
    const revokeEntry = ref(null);
    const revokeImpact = ref({ roleCount: 0, userCount: 0, roles: [] });
    const revokeCandidates = ref([]);
    const revokeChecked = ref([]);
    const revokeSubmitting = ref(false);
    const revokeCheckedSet = computed(() => new Set(revokeChecked.value));

    function revokeCandidateKey(item) {
      return `${item.kind}\0${item.id}\0${item.verb}\0${JSON.stringify(item.scope)}`;
    }

    async function openEntryRevoke(option) {
      const entryId = String(option.value);
      const payload = unwrapReadJson(await previewEntryRevokeOp.run({ entryId }));
      revokeEntry.value = { id: entryId, label: option.label };
      revokeCandidates.value = payload.objects;
      revokeImpact.value = payload.impact;
      revokeChecked.value = payload.objects.map(revokeCandidateKey);
      revokeOpen.value = true;
    }

    function toggleRevokeCandidate(key, checked) {
      const next = new Set(revokeChecked.value);
      if (checked) next.add(key);
      else next.delete(key);
      revokeChecked.value = [...next];
    }

    async function confirmEntryRevoke() {
      if (!revokeEntry.value) return;
      revokeSubmitting.value = true;
      try {
        const acceptedObjects = revokeCandidates.value
          .filter((item) => revokeCheckedSet.value.has(revokeCandidateKey(item)))
          .map(({ kind, id, verb, scope }) => ({ kind, id, verb, ...(scope ? { scope } : {}) }));
        const answer = await revokeEntriesOp.run({ entryIds: [revokeEntry.value.id], acceptedObjects });
        if (isWriteSuccess(answer)) {
          notify({ kind: "success", text: t("detail.entryRevokeSuccess") });
          revokeOpen.value = false;
        }
      } finally {
        revokeSubmitting.value = false;
      }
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
      if (!handle) return;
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
      if (!baselineValues) return false;
      const saved = baselineValues.dataPermissions?.[item.className];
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

    let baselineValues = null;
    watch([detailReady, formValues], ([ready, values]) => {
      if (ready && !baselineValues && values && Object.keys(values).length > 0) {
        baselineValues = JSON.parse(JSON.stringify(values));
      }
    }, { immediate: true });
    watch(selectedKey, () => {
      moreActionsOpen.value = false;
      baselineValues = null;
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
      if (!baselineValues || !formHandle.value?.dirty.value) return empty;
      const total = { ...empty };
      for (const key of Object.keys(formValues.value)) {
        if (["grantVocabulary", "grantRestrictionNotice", "usageRoles", "usageRoleCount", "usageUserCount"].includes(key)) continue;
        const part = diffLeafCounts(baselineValues[key], formValues.value[key]);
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
      baselineValues = null;
      notify({ kind: "success", text: t("detail.saved") });
    }

    // -------------------------------------------------------------------------
    // Entry grant preview: pick entries, preview the objects they bring, then write once
    // -------------------------------------------------------------------------
    const previewEntryGrantOp = usePanelOperation("policyAccess", "previewEntryGrant", { entry: false });
    const grantEntriesOp = usePanelOperation("policyAccess", "grantEntries", { entry: false });
    const previewEntryRevokeOp = usePanelOperation("policyAccess", "previewEntryRevoke", { entry: false });
    const revokeEntriesOp = usePanelOperation("policyAccess", "revokeEntries", { entry: false });
    const listPendingOp = usePanelOperation("policyAccess", "listPending", { entry: false });
    const resolvePendingOp = usePanelOperation("policyAccess", "resolvePending", { entry: false });

    const scopeKindOptions = computed(() => [
      { value: "all", label: t("detail.scopeAll") },
      { value: "initiated_by_self", label: t("detail.scopeInitiatedBySelf") },
      { value: "assigned_to_self", label: t("detail.scopeAssignedToSelf") },
      { value: "self_organization", label: t("detail.scopeSelfOrganization") },
      { value: "self_subtree", label: t("detail.scopeSelfSubtree") },
      { value: "self_descendants", label: t("detail.scopeSelfDescendants") },
    ]);

    function scopeKindLabel(kind) {
      return scopeKindOptions.value.find((opt) => opt.value === kind).label;
    }

    function formatGrantScope(scope) {
      const label = scopeKindLabel(scope.kind);
      if (scope.kind === "all" || !scope.className) return label;
      return `${label} (${scope.className}${scope.field ? `.${scope.field}` : ""})`;
    }

    function isRelativeScope(kind) {
      return RELATIVE_SCOPE_KINDS.has(kind);
    }

    const entryPreviewOpen = ref(false);
    const entryPreviewSelectedIds = ref([]);
    const entryPreviewLoading = ref(false);
    const entryPreviewSubmitting = ref(false);
    const entryPreviewError = ref("");
    const entryPreviewData = ref(null);
    const previewCandidateChecked = ref({});
    const previewCandidateScopes = ref({});

    const entryPreviewSelectedSet = computed(() => new Set(entryPreviewSelectedIds.value));
    const previewRoleNames = computed(() =>
      (entryPreviewData.value?.targetPolicyRoles ?? []).map((role) => role.name),
    );

    function entryTechnicalId(option) {
      return option.description || String(option.value);
    }

    function togglePreviewEntryId(entryId, checked) {
      const next = new Set(entryPreviewSelectedIds.value);
      if (checked) next.add(entryId);
      else next.delete(entryId);
      entryPreviewSelectedIds.value = [...next];
    }

    function togglePreviewAppGroup(appGroup) {
      if (!appGroup?.values?.length) return;
      const next = new Set(entryPreviewSelectedIds.value);
      const allIn = appGroup.values.every((val) => next.has(val));
      for (const val of appGroup.values) {
        if (allIn) next.delete(val);
        else next.add(val);
      }
      entryPreviewSelectedIds.value = [...next];
    }

    function previewAppAllSelected(appGroup) {
      return Boolean(appGroup?.values?.length) && appGroup.values.every((val) => entryPreviewSelectedSet.value.has(val));
    }

    function openEntryGrantPreview() {
      entryPreviewError.value = "";
      entryPreviewData.value = null;
      previewCandidateChecked.value = {};
      previewCandidateScopes.value = {};
      const current = [...selectedEntrySet.value];
      entryPreviewSelectedIds.value = current.length > 0 ? current : entryOptions.value.slice(0, 1).map((o) => String(o.value));
      entryPreviewOpen.value = true;
      if (entryPreviewSelectedIds.value.length > 0) {
        void runEntryGrantPreview();
      }
    }

    function closeEntryPreview(done) {
      if (entryPreviewSubmitting.value) return;
      entryPreviewOpen.value = false;
      if (typeof done === "function") done();
    }

    async function runEntryGrantPreview() {
      if (!entryPreviewSelectedIds.value.length) {
        entryPreviewError.value = t("detail.entryGrantSelectAtLeastOne");
        return;
      }
      entryPreviewLoading.value = true;
      entryPreviewError.value = "";
      try {
        const raw = await previewEntryGrantOp.run({ entryIds: [...entryPreviewSelectedIds.value] });
        const payload = unwrapReadJson(raw);
        entryPreviewData.value = payload;
        const checkedMap = {};
        const scopeMap = {};
        for (const item of payload.candidates) {
          const key = candidateKey(item);
          checkedMap[key] = Boolean(item.defaultSelected);
          if (item.requiresScope) {
            const existingScope = item.existingScopes[0];
            scopeMap[key] = {
              kind: existingScope ? existingScope.kind : item.defaultScope.kind,
              className: existingScope ? existingScope.className : item.targetClass,
              field: existingScope ? existingScope.field : "",
            };
          }
        }
        previewCandidateChecked.value = checkedMap;
        previewCandidateScopes.value = scopeMap;
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        entryPreviewError.value = t("detail.entryGrantFailed", { message });
      } finally {
        entryPreviewLoading.value = false;
      }
    }

    function setPreviewCandidateChecked(item, checked) {
      previewCandidateChecked.value = {
        ...previewCandidateChecked.value,
        [candidateKey(item)]: Boolean(checked),
      };
    }

    function setPreviewCandidateScopeField(item, fieldName, value) {
      const key = candidateKey(item);
      const current = previewCandidateScopes.value[key];
      previewCandidateScopes.value = {
        ...previewCandidateScopes.value,
        [key]: { ...current, [fieldName]: value },
      };
    }

    async function submitEntryGrantPreview() {
      if (!entryPreviewSelectedIds.value.length) {
        entryPreviewError.value = t("detail.entryGrantSelectAtLeastOne");
        return;
      }
      const candidates = entryPreviewData.value.candidates;
      const acceptedObjects = [];
      for (const item of candidates) {
        if (!item.grantable) continue;
        const key = candidateKey(item);
        if (!previewCandidateChecked.value[key]) continue;
        if (item.requiresScope) {
          const scope = buildGrantScope(previewCandidateScopes.value[key]);
          if (!scope) {
            entryPreviewError.value = t("detail.entryGrantScopeRequired");
            return;
          }
          acceptedObjects.push({ kind: item.kind, id: item.id, verb: item.verb, scope });
        } else {
          acceptedObjects.push({ kind: item.kind, id: item.id, verb: item.verb });
        }
      }
      entryPreviewSubmitting.value = true;
      entryPreviewError.value = "";
      try {
        const answer = await grantEntriesOp.run({
          entryIds: [...entryPreviewSelectedIds.value],
          acceptedObjects,
        });
        if (isWriteSuccess(answer)) {
          const data = answer.response.outcome.data;
          notify({
            kind: "success",
            text: t("detail.entryGrantSuccess", {
              entries: data.grantedEntryCount,
              objects: data.grantedObjectCount,
            }),
          });
          entryPreviewOpen.value = false;
          void loadPendingGrants();
        } else {
          const err = writeOutcomeError(answer);
          if (err) entryPreviewError.value = t("detail.entryGrantFailed", { message: err });
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        entryPreviewError.value = t("detail.entryGrantFailed", { message });
      } finally {
        entryPreviewSubmitting.value = false;
      }
    }

    // -------------------------------------------------------------------------
    // Pending grants: the page header carries the entry, its dialog carries the work
    // -------------------------------------------------------------------------
    const pendingOpen = ref(false);
    const pendingLoading = ref(false);
    const pendingResolving = ref(false);
    const pendingError = ref("");
    const pendingData = ref({ canManage: true, targetPolicyRoleIds: [], targetPolicyRoles: [], items: [] });
    const pendingSelectedIds = ref([]);
    const pendingScopes = ref({});

    const pendingItems = computed(() => pendingData.value.items);
    const pendingCanManage = computed(() => pendingData.value.canManage !== false);
    const pendingRoleNames = computed(() =>
      (pendingData.value.targetPolicyRoles ?? []).map((role) => role.name),
    );
    const pendingSelectedSet = computed(() => new Set(pendingSelectedIds.value));

    async function loadPendingGrants() {
      if (!detailReady.value || !hasObjectGrants.value || !selectedKey.value) return;
      pendingLoading.value = true;
      pendingError.value = "";
      try {
        const raw = await listPendingOp.run({});
        const payload = unwrapReadJson(raw);
        pendingData.value = payload;
        pendingSelectedIds.value = [];
        const scopeMap = {};
        for (const item of payload.items) {
          if (item.kind === "ACTION" && item.verb === "EXECUTE") {
            scopeMap[item.id] = {
              kind: item.scope ? item.scope.kind : "all",
              className: item.scope ? item.scope.className : "",
              field: item.scope ? item.scope.field : "",
            };
          }
        }
        pendingScopes.value = scopeMap;
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        pendingError.value = message;
      } finally {
        pendingLoading.value = false;
      }
    }

    watch(
      [detailReady, hasObjectGrants, selectedKey],
      ([ready, isObjectPolicy, key]) => {
        if (ready && isObjectPolicy && key) {
          void loadPendingGrants();
        } else {
          pendingData.value = { canManage: true, targetPolicyRoleIds: [], targetPolicyRoles: [], items: [] };
          pendingSelectedIds.value = [];
          pendingError.value = "";
          pendingOpen.value = false;
        }
      },
      { immediate: true },
    );

    function openPendingDialog() {
      pendingOpen.value = true;
      void loadPendingGrants();
    }

    function closePendingDialog(done) {
      if (pendingResolving.value) return;
      pendingOpen.value = false;
      if (typeof done === "function") done();
    }

    function togglePendingSelection(id, checked) {
      const next = new Set(pendingSelectedIds.value);
      if (checked) next.add(id);
      else next.delete(id);
      pendingSelectedIds.value = [...next];
    }

    function setPendingScopeField(id, fieldName, value) {
      const current = pendingScopes.value[id];
      pendingScopes.value = {
        ...pendingScopes.value,
        [id]: { ...current, [fieldName]: value },
      };
    }

    async function resolvePendingItems(items, confirm) {
      if (!pendingCanManage.value || !items.length) return;
      const resolutions = [];
      for (const item of items) {
        if (confirm && item.kind === "ACTION" && item.verb === "EXECUTE") {
          const scope = buildGrantScope(pendingScopes.value[item.id]);
          if (!scope) {
            pendingError.value = t("detail.entryGrantScopeRequired");
            return;
          }
          resolutions.push({ id: item.id, confirm: true, scope });
        } else {
          resolutions.push({ id: item.id, confirm: Boolean(confirm) });
        }
      }
      pendingResolving.value = true;
      pendingError.value = "";
      try {
        const answer = await resolvePendingOp.run({ resolutions });
        if (isWriteSuccess(answer)) {
          const count = answer.response.outcome.data.resolvedCount;
          notify({ kind: "success", text: t("detail.pendingResolved", { count }) });
          await loadPendingGrants();
        } else {
          const err = writeOutcomeError(answer);
          if (err) pendingError.value = t("detail.pendingResolveFailed", { message: err });
        }
      } catch (error) {
        const message = error instanceof Error ? error.message : String(error);
        pendingError.value = t("detail.pendingResolveFailed", { message });
      } finally {
        pendingResolving.value = false;
      }
    }

    function resolveSelectedPending(confirm) {
      const chosen = pendingItems.value.filter((item) => pendingSelectedSet.value.has(item.id));
      void resolvePendingItems(chosen, confirm);
    }

    return {
      t,
      selectedKey,
      recordStatus,
      detailReady,
      recordErrorText,
      formDraft,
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
      openEntryRevoke,
      revokeOpen,
      revokeEntry,
      revokeImpact,
      revokeCandidates,
      revokeCheckedSet,
      revokeCandidateKey,
      toggleRevokeCandidate,
      confirmEntryRevoke,
      revokeSubmitting,
      hasManagementOpsField,
      managementOpAccess,
      managementOpPresets,
      applyManagementOpPreset,
      selectedManagementOpSet,
      managementOpStats,
      managementOpGroups,
      visibleManagementOpGroups,
      showOnlyGrantedOps,
      collapsedOpGroups,
      toggleOpGroupCollapsed,
      visibleManagementRows,
      toggleManagementOp,
      entryField,
      hasObjectGrants,
      entryOptions,
      entryStats,
      selectedEntrySet,
      grantedEntries,
      entryAppGroups,
      visibleEntryGroups,
      entriesInGroup,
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
      candidateKey,
      scopeKindOptions,
      isRelativeScope,
      formatGrantScope,
      entryPreviewOpen,
      entryPreviewSelectedIds,
      entryPreviewSelectedSet,
      entryPreviewLoading,
      entryPreviewSubmitting,
      entryPreviewError,
      entryPreviewData,
      previewRoleNames,
      entryTechnicalId,
      previewCandidateChecked,
      previewCandidateScopes,
      togglePreviewEntryId,
      togglePreviewAppGroup,
      previewAppAllSelected,
      openEntryGrantPreview,
      closeEntryPreview,
      runEntryGrantPreview,
      setPreviewCandidateChecked,
      setPreviewCandidateScopeField,
      submitEntryGrantPreview,
      pendingOpen,
      pendingLoading,
      pendingResolving,
      pendingError,
      pendingData,
      pendingItems,
      pendingCanManage,
      pendingRoleNames,
      pendingSelectedIds,
      pendingSelectedSet,
      pendingScopes,
      openPendingDialog,
      closePendingDialog,
      loadPendingGrants,
      togglePendingSelection,
      setPendingScopeField,
      resolvePendingItems,
      resolveSelectedPending,
    };
  },
});
