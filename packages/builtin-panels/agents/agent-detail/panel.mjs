import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from "vue";
import {
  agentAvatar,
  avatarIconOptions,
  darkAvatarColorOptions,
  jsonValuesEqual,
  lightAvatarColorOptions,
  mountPanel,
  panelAddress,
  storedAgentAvatar,
  usePanelContext,
  usePanelFormDraft,
  usePanelOutput,
  valueAt,
} from "@ontomato/sdk/panel";

const DEFAULT_CATALOG_PATH = "/ontology/agents";
const DEFAULT_CHAT_PATH = "/agents/chat";

function resolvePanelPath(configured, fallback) {
  return typeof configured === "string" && configured.startsWith("/") ? configured : fallback;
}

const SECTION_KEYS = ["basics", "model", "prompt", "capabilities", "data", "sharing"];
const OWNER_SECTION_BY_KEY = {
  basics: "basics",
  model: "model",
  prompt: "prompt",
  capabilities: "capabilities",
  data: "data",
  sharing: "execution",
};

function runtimeSkillKey(skill) {
  if (!skill || typeof skill !== "object" || !skill.namespace || typeof skill.name !== "string") return "";
  const ns = skill.namespace;
  return JSON.stringify([ns.kind, ns.kind === "provider" ? ns.provider : ns.domainId, skill.name]);
}

function runtimeSkillFromKey(key) {
  if (typeof key !== "string") return null;
  try {
    const parsed = JSON.parse(key);
    if (!Array.isArray(parsed) || parsed.length !== 3) return null;
    const [kind, source, name] = parsed;
    if (typeof source !== "string" || typeof name !== "string") return null;
    if (kind === "provider") return { namespace: { kind, provider: source }, name };
    if (kind === "domain") return { namespace: { kind, domainId: source }, name };
  } catch {
    return null;
  }
  return null;
}

/*
 * Agent detail panel: full-width edit-on-open view for one platform:AgentDefinition.
 * - Opens via ?selected=<id> from either /ontology/agents/detail or /agents/settings/detail.
 * - Shows the owner's form as six left-navigated screens, keeps the header avatar and title synced
 *   with the live draft, and delegates Save/Discard to the page header's draft controls.
 * - The prompt editor grows with its content up to 420px and its preview replaces it in place;
 *   skills and external tools use selected tables plus the shared PickerDialog backed by owner reads.
 * - Readers with `view` only see read-only fields. Editors with grant access manage audience,
 *   policy access, and the unattended execution identity on the sharing screen.
 */
await mountPanel({
  setup() {
    const panel = usePanelContext();
    const { instance, navigate, navigateBack, notify, t } = panel;
    const state = instance.state;
    const values = state.values;

    const catalogPath = computed(() => resolvePanelPath(values.value.catalogPath, DEFAULT_CATALOG_PATH));
    const chatPath = computed(() => resolvePanelPath(values.value.chatPath, DEFAULT_CHAT_PATH));

    const selected = computed(() => values.value.selected ?? null);
    const creating = computed(() => values.value.creating === true && !selected.value);
    const formSlot = computed(() => creating.value ? "createForm" : "form");
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");
    // The skill catalogue reads name the agent being edited, or `draft` while a new one is created.
    watch(selectedKey, (key) => state.set("skillTarget", key || "draft"), { immediate: true });

    const activeSection = computed({
      get: () => {
        const raw = values.value.tab;
        if (SECTION_KEYS.includes(raw) && (!creating.value || raw !== "sharing")) return raw;
        return "basics";
      },
      set: (next) => state.set("tab", SECTION_KEYS.includes(next) ? next : "basics"),
    });
    const screenRef = ref(null);
    watch(activeSection, async () => {
      await nextTick();
      if (screenRef.value) screenRef.value.scrollTop = 0;
    });
    const sections = computed(() => SECTION_KEYS.filter(key => !creating.value || key !== "sharing").map((key) => ({
      key,
      label: t(`section.${key}`),
    })));
    const activeSectionLabel = computed(() => t(`section.${activeSection.value}`));
    const activeSectionHint = computed(() => t(`sectionHint.${activeSection.value}`));
    const enabledStatusOptions = computed(() => [
      { value: "enabled", label: t("form.statusEnabled") },
      { value: "disabled", label: t("form.statusDisabled") },
    ]);

    const isDark = ref(
      typeof document !== "undefined" && document.documentElement.classList.contains("dark"),
    );
    let themeObserver = null;
    onMounted(() => {
      if (typeof document === "undefined" || typeof MutationObserver === "undefined") return;
      const sync = () => {
        isDark.value = document.documentElement.classList.contains("dark");
      };
      sync();
      themeObserver = new MutationObserver(sync);
      themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ["class"] });
    });
    onBeforeUnmount(() => {
      themeObserver?.disconnect();
      themeObserver = null;
    });

    // Read-only projection outputs published by the selected agent header and form.
    const headerStatus = usePanelOutput("header", "status");
    const headerError = usePanelOutput("header", "errorMessage");
    const agentCategory = usePanelOutput("header", "category");
    const canEditOutput = usePanelOutput("header", "canEdit");
    const canViewPermissionsOutput = usePanelOutput("header", "canViewPermissions");
    const editFormDraftOutput = usePanelOutput("form", "draft");
    const createFormDraftOutput = usePanelOutput("createForm", "draft");
    const formDraftOutput = computed(() => creating.value ? createFormDraftOutput.value : editFormDraftOutput.value);

    const recordStatus = computed(() => {
      if (!selectedKey.value) return "empty";
      return headerStatus.value ?? "loading";
    });
    const detailReady = computed(() => creating.value || (Boolean(selectedKey.value) && recordStatus.value === "ready"));
    const canEdit = computed(() => creating.value || canEditOutput.value === true);
    const canViewPermissions = computed(() => canViewPermissionsOutput.value === true);

    const recordErrorText = computed(() => {
      const message = typeof headerError.value === "string" ? headerError.value.trim() : "";
      return message || t("detail.loadError");
    });

    const detailDraft = usePanelFormDraft(formSlot, {
      when: () => detailReady.value && canEdit.value,
    });

    const formHandle = computed(() => instance.forms.handle(formSlot.value) ?? null);
    const dirtyItems = computed(() => {
      const handle = formHandle.value;
      if (!handle) return [];
      return [...handle.dirtyFields.value].map((path) => {
        const field = handle.fields.value.find((item) => item.path === path || path.startsWith(`${item.path}/`));
        const ownerSection = field?.section;
        const section = Object.entries(OWNER_SECTION_BY_KEY).find(([, owner]) => owner === ownerSection)?.[0] ?? "basics";
        return { path, section, label: field?.label ?? path.replace(/^\//, "") };
      });
    });
    const dirtySectionKeys = computed(() => [...new Set(dirtyItems.value.map((item) => item.section))]);

    const activeSectionFields = computed(() => {
      const handle = formHandle.value;
      if (!handle) return [];
      const ownerSection = OWNER_SECTION_BY_KEY[activeSection.value];
      return handle.fields.value.filter((field) => field.section === ownerSection);
    });
    const activeSectionDefaultFields = computed(() =>
      activeSectionFields.value.filter((field) => field.defaultValue !== undefined && !field.readOnly),
    );
    const activeSectionHasDefaults = computed(() => activeSectionDefaultFields.value.length > 0);
    const activeSectionAtDefaults = computed(() => {
      const values = formHandle.value?.values.value ?? null;
      return activeSectionDefaultFields.value.length > 0
        && activeSectionDefaultFields.value.every((field) => jsonValuesEqual(valueAt(values, field.path), field.defaultValue));
    });

    function resetActiveSectionDefaults() {
      const handle = formHandle.value;
      if (!handle) return;
      for (const field of activeSectionDefaultFields.value) {
        handle.set(field.path, JSON.parse(JSON.stringify(field.defaultValue)));
      }
    }

    const hasMemberContext = typeof instance.memberContext === "function";
    const headerRecordRef = shallowRef(null);
    const skillsMemberRef = shallowRef(null);
    const skillOptionsRef = shallowRef(null);
    const resolvedHeldSkills = shallowRef([]);
    const toolsMemberRef = shallowRef(null);
    const toolOptionsRef = shallowRef(null);
    const resolvedHeldTools = shallowRef([]);
    const delegationOptionsRef = shallowRef(null);
    const delegationPickerOptionsRef = shallowRef(null);

    if (hasMemberContext) {
      let active = true;
      onBeforeUnmount(() => {
        active = false;
      });
      void instance.memberContext("header").then((member) => {
        if (!active) return;
        headerRecordRef.value = member.data.use("record");
      }).catch(() => undefined);
      void instance.memberContext("skills").then((member) => {
        if (!active) return;
        skillsMemberRef.value = member;
        skillOptionsRef.value = member.data.use("options");
      }).catch(() => undefined);
      void instance.memberContext("tools").then((member) => {
        if (!active) return;
        toolsMemberRef.value = member;
        toolOptionsRef.value = member.data.use("options");
      }).catch(() => undefined);
      void instance.memberContext("delegationTargets").then((member) => {
        if (!active) return;
        delegationOptionsRef.value = member.data.use("rows");
      }).catch(() => undefined);
      void instance.memberContext("delegationPicker").then((member) => {
        if (!active) return;
        delegationPickerOptionsRef.value = member.data.use("rows");
      }).catch(() => undefined);
    }

    const liveDraftValues = computed(() => {
      const handle = instance.forms.handle(formSlot.value);
      const current = handle?.values.value ?? formDraftOutput.value;
      return current && typeof current === "object" && !Array.isArray(current) ? current : null;
    });

    const savedHeaderIcon = computed(() => {
      const current = headerRecordRef.value?.value;
      if (current?.status !== "ready") return null;
      const icon = current.value?.fields?.icon;
      return typeof icon === "string" && icon.trim() ? icon : null;
    });

    const liveIcon = computed(() => {
      const draft = liveDraftValues.value;
      if (draft && Object.hasOwn(draft, "icon")) {
        return typeof draft.icon === "string" ? draft.icon : null;
      }
      return savedHeaderIcon.value;
    });

    const liveTitle = computed(() => {
      if (!detailReady.value) return undefined;
      const draftName = typeof liveDraftValues.value?.name === "string" ? liveDraftValues.value.name.trim() : "";
      return draftName || undefined;
    });

    // Data scope mode and its ObjectList synchronization. The form remains the only owner of `/classNames`.
    const classScopeMode = ref("graph");
    const classScopeModeOptions = computed(() => [
      { value: "graph", label: t("scope.modeGraph") },
      { value: "list", label: t("scope.modeList") },
    ]);

    // Prompt preview toggle (resets when switching agents).
    const promptPreview = ref(false);
    watch(selectedKey, () => {
      promptPreview.value = false;
      classScopeMode.value = "graph";
    });

    // The swatches the /icon field offers follow the theme; a stored colour is the swatch's light value.
    const avatarSwatches = computed(() => (isDark.value ? darkAvatarColorOptions : lightAvatarColorOptions));

    function avatarKeyOf(icon) {
      return agentAvatar(icon ?? null).key;
    }

    function avatarSwatchIndexOf(icon) {
      const { color } = agentAvatar(icon ?? null);
      return Math.max(0, lightAvatarColorOptions.indexOf(color), darkAvatarColorOptions.indexOf(color));
    }

    function selectAvatarKey(currentIcon, key, set) {
      set(storedAgentAvatar({ key, color: lightAvatarColorOptions[avatarSwatchIndexOf(currentIcon)] }));
    }

    function selectAvatarColor(currentIcon, swatchIndex, set) {
      set(storedAgentAvatar({ key: avatarKeyOf(currentIcon), color: lightAvatarColorOptions[swatchIndex] }));
    }

    function selectedClassNames(value) {
      return Array.isArray(value) ? value.filter((name) => typeof name === "string") : [];
    }

    function removeClassName(value, name, set) {
      set(selectedClassNames(value).filter((item) => item !== name));
    }

    function clearClassNames(set) {
      set([]);
    }

    function classRefsFromNames(names) {
      return names.map((name) => ({ className: "platform:ObjectType", primaryKey: name }));
    }

    function classNamesOfRefs(refs) {
      return Array.isArray(refs)
        ? refs.flatMap((ref) => (ref && typeof ref.primaryKey === "string" ? [ref.primaryKey] : []))
        : [];
    }

    function sameStringList(left, right) {
      return left.length === right.length && left.every((item, index) => item === right[index]);
    }

    watch(
      () => JSON.stringify(selectedClassNames(liveDraftValues.value?.classNames)),
      () => {
        const names = selectedClassNames(liveDraftValues.value?.classNames);
        if (!sameStringList(names, classNamesOfRefs(values.value.classChecked))) {
          state.set("classChecked", classRefsFromNames(names));
        }
      },
      { immediate: true },
    );

    watch(
      () => values.value.classChecked,
      (refs) => {
        const handle = instance.forms.handle(formSlot.value);
        if (!handle) return;
        const names = classNamesOfRefs(refs);
        const current = selectedClassNames(handle.values.value.classNames);
        if (sameStringList(names, current)) return;
        const classField = handle.fields.value.find((field) => field.path === "/classNames");
        if (!canEdit.value || classField?.readOnly) {
          state.set("classChecked", classRefsFromNames(current));
          return;
        }
        handle.set("/classNames", names);
      },
    );

    // Capability tables and shared picker dialogs. The owner form remains the only writer of both fields.
    const heldSkillRefs = computed(() => {
      const raw = liveDraftValues.value?.skills;
      return Array.isArray(raw) ? raw : [];
    });

    let skillResolveSeq = 0;
    watch(
      [skillsMemberRef, selectedKey, () => JSON.stringify(heldSkillRefs.value)],
      ([member]) => {
        const seq = ++skillResolveSeq;
        const held = heldSkillRefs.value;
        if (!member || held.length === 0) {
          resolvedHeldSkills.value = [];
          return;
        }
        void member.data.read("selected", { values: [...held] }).then((result) => {
          if (seq !== skillResolveSeq) return;
          if (result.status === "ready" && Array.isArray(result.value?.options)) {
            resolvedHeldSkills.value = result.value.options;
          }
        }).catch(() => undefined);
      },
      { immediate: true },
    );

    const skillOptionsState = computed(() => skillOptionsRef.value?.value ?? null);
    const skillsLoading = computed(() => !skillOptionsState.value || skillOptionsState.value.status === "loading");
    const skillsError = computed(() => {
      const current = skillOptionsState.value;
      if (!current || (current.status !== "error" && current.status !== "forbidden")) return "";
      const raw = current.status === "error" ? current.error?.message : current.reason;
      const message = typeof raw === "string" ? raw.trim() : "";
      return message || t("skills.loadError");
    });
    const skillCatalogOptions = computed(() => {
      const current = skillOptionsState.value;
      return current?.status === "ready" && Array.isArray(current.value?.options)
        ? current.value.options
        : [];
    });
    const skillDiagnostics = computed(() => {
      const current = skillOptionsState.value;
      return current?.status === "ready" && Array.isArray(current.value?.diagnostics)
        ? current.value.diagnostics
        : [];
    });
    const skillOptionsByKey = computed(() => {
      const byKey = new Map();
      for (const option of skillCatalogOptions.value) byKey.set(option.primaryKey, option);
      for (const option of resolvedHeldSkills.value) byKey.set(option.primaryKey, option);
      return byKey;
    });

    function selectedSkillKeys(currentValue) {
      return (Array.isArray(currentValue) ? currentValue : [])
        .map((skill) => runtimeSkillKey(skill))
        .filter(Boolean);
    }

    function selectedSkillRows(currentValue) {
      return (Array.isArray(currentValue) ? currentValue : []).flatMap((skill) => {
        const key = runtimeSkillKey(skill);
        if (!key) return [];
        const option = skillOptionsByKey.value.get(key);
        return [{
          key,
          label: option?.label || skill.name || key,
          description: option?.description || "",
          unavailable: option?.unavailable ?? null,
          locked: option?.locked ?? null,
          preload: skill.preload === true,
        }];
      });
    }

    function removeSkill(currentValue, key, set) {
      if (skillOptionsByKey.value.get(key)?.locked) return;
      set((Array.isArray(currentValue) ? currentValue : []).filter((skill) => runtimeSkillKey(skill) !== key));
    }

    function setSkillPreload(currentValue, key, preload, set) {
      if (skillOptionsByKey.value.get(key)?.locked) return;
      set((Array.isArray(currentValue) ? currentValue : []).map((skill) => {
        if (runtimeSkillKey(skill) !== key) return skill;
        const next = { ...skill };
        if (preload) next.preload = true;
        else delete next.preload;
        return next;
      }));
    }

    function openSkillPicker(currentValue) {
      state.setState({
        skillPickerSelected: selectedSkillKeys(currentValue),
        skillPickerOpen: true,
      });
    }

    function onSkillPickerConfirm(keys) {
      const handle = formHandle.value;
      if (!handle) return;
      const byKey = skillOptionsByKey.value;
      const existingByKey = new Map(
        (Array.isArray(handle.values.value?.skills) ? handle.values.value.skills : [])
          .flatMap((skill) => {
            const key = runtimeSkillKey(skill);
            return key ? [[key, skill]] : [];
          }),
      );
      const next = [];
      const seen = new Set();
      for (const [key, skill] of existingByKey.entries()) {
        if (!byKey.get(key)?.locked) continue;
        seen.add(key);
        next.push(skill);
      }
      for (const key of Array.isArray(keys) ? keys : []) {
        if (seen.has(key)) continue;
        seen.add(key);
        const existing = existingByKey.get(key);
        const option = byKey.get(key);
        const value = existing ?? option?.value ?? runtimeSkillFromKey(key);
        if (value) next.push(value);
      }
      handle.set("/skills", next);
    }

    const heldToolIds = computed(() => {
      const raw = liveDraftValues.value?.enabledMcpServiceIds;
      return Array.isArray(raw) ? raw.filter((id) => typeof id === "string") : [];
    });

    let toolResolveSeq = 0;
    watch(
      [toolsMemberRef, selectedKey, () => JSON.stringify(heldToolIds.value)],
      ([member]) => {
        const seq = ++toolResolveSeq;
        const held = heldToolIds.value;
        if (!member || held.length === 0) {
          resolvedHeldTools.value = [];
          return;
        }
        void member.data.read("selected", { values: [...held] }).then((result) => {
          if (seq !== toolResolveSeq) return;
          if (result.status === "ready" && Array.isArray(result.value?.options)) {
            resolvedHeldTools.value = result.value.options;
          }
        }).catch(() => undefined);
      },
      { immediate: true },
    );

    const toolOptionsState = computed(() => toolOptionsRef.value?.value ?? null);
    const toolsLoading = computed(() => !toolOptionsState.value || toolOptionsState.value.status === "loading");
    const toolsError = computed(() => {
      const current = toolOptionsState.value;
      if (!current || (current.status !== "error" && current.status !== "forbidden")) return "";
      const raw = current.status === "error" ? current.error?.message : current.reason;
      const message = typeof raw === "string" ? raw.trim() : "";
      return message || t("tools.loadError");
    });
    const toolOptionsByKey = computed(() => {
      const byKey = new Map();
      const catalog = toolOptionsState.value;
      if (catalog?.status === "ready" && Array.isArray(catalog.value?.options)) {
        for (const option of catalog.value.options) byKey.set(option.primaryKey, option);
      }
      for (const option of resolvedHeldTools.value) byKey.set(option.primaryKey, option);
      return byKey;
    });

    function selectedToolIds(currentValue) {
      return Array.isArray(currentValue) ? currentValue.filter((id) => typeof id === "string") : [];
    }

    function selectedToolRows(currentValue) {
      return selectedToolIds(currentValue).map((id) => {
        const option = toolOptionsByKey.value.get(id);
        return {
          key: id,
          label: option?.label || id,
          description: option?.description || "",
          unavailable: option?.unavailable ?? null,
        };
      });
    }

    function removeTool(currentValue, key, set) {
      set(selectedToolIds(currentValue).filter((id) => id !== key));
    }

    function openToolPicker(currentValue) {
      state.setState({
        toolPickerSelected: selectedToolIds(currentValue),
        toolPickerOpen: true,
      });
    }

    function onToolPickerConfirm(keys) {
      const handle = formHandle.value;
      if (!handle) return;
      handle.set("/enabledMcpServiceIds", (Array.isArray(keys) ? keys : []).filter((key) => typeof key === "string"));
    }


    // Delegation targets use owner-projected provider references on the management catalogue rows.
    const delegationKey = (ref) => ref && typeof ref.providerId === "string" && typeof ref.agentId === "string"
      ? JSON.stringify({ providerId: ref.providerId, agentId: ref.agentId })
      : "";
    const delegationRefs = (value) => (Array.isArray(value) ? value : []).flatMap((ref) => {
      const key = delegationKey(ref);
      return key ? [{ providerId: ref.providerId, agentId: ref.agentId }] : [];
    });
    const delegationOptionsState = computed(() => delegationOptionsRef.value?.value ?? null);
    const delegationPickerOptionsState = computed(() => delegationPickerOptionsRef.value?.value ?? null);
    const readRowsFromState = (current) => {
      if (current?.status !== "ready") return [];
      if (Array.isArray(current.value)) return current.value;
      return Array.isArray(current.value?.rows) ? current.value.rows : [];
    };
    const delegationRows = computed(() => {
      const merged = new Map();
      for (const row of [...readRowsFromState(delegationOptionsState.value), ...readRowsFromState(delegationPickerOptionsState.value)]) {
        if (row && typeof row.primaryKey === "string" && !merged.has(row.primaryKey)) merged.set(row.primaryKey, row);
      }
      return [...merged.values()];
    });
    const delegationLoading = computed(() => !delegationOptionsState.value || delegationOptionsState.value.status === "loading");
    const delegationError = computed(() => {
      const current = delegationOptionsState.value;
      if (!current || (current.status !== "error" && current.status !== "forbidden")) return "";
      const raw = current.status === "error" ? current.error?.message : current.reason;
      const message = typeof raw === "string" ? raw.trim() : "";
      return message || t("delegation.loadError");
    });
    const delegationRefFromRow = (row) => {
      const fields = row?.fields ?? {};
      return typeof fields.delegationProviderId === "string" && typeof fields.delegationAgentId === "string"
        ? { providerId: fields.delegationProviderId, agentId: fields.delegationAgentId }
        : null;
    };
    const delegationRowsByKey = computed(() => {
      const byKey = new Map();
      for (const row of delegationRows.value) {
        const ref = delegationRefFromRow(row);
        if (ref) byKey.set(delegationKey(ref), row);
      }
      return byKey;
    });
    const delegationCatalogReady = computed(() => delegationOptionsState.value?.status === "ready");
    const delegationRowsByPrimaryKey = computed(() => new Map(delegationRows.value.map((row) => [row.primaryKey, row])));
    const delegationModeOptions = computed(() => [
      { value: "unlimited", label: t("delegation.modeUnlimited") },
      { value: "restricted", label: t("delegation.modeRestricted") },
    ]);
    const delegationModeValue = (value) => value === null || value === undefined ? "unlimited" : "restricted";
    function setDelegationMode(currentValue, mode, set) {
      if (mode === "unlimited") set(null);
      else if (!Array.isArray(currentValue)) set([]);
    }
    function selectedDelegationRows(currentValue) {
      return delegationRefs(currentValue).map((ref) => {
        const key = delegationKey(ref);
        const row = delegationRowsByKey.value.get(key);
        const fields = row?.fields ?? {};
        return {
          key,
          label: row?.label || ref.agentId,
          provider: ref.providerId,
          description: [fields.applicationName, fields.description].filter((part) => typeof part === "string" && part.length > 0).join(" · "),
          missing: !row && delegationCatalogReady.value,
          disabled: fields.enabledValue === false,
        };
      });
    }
    function removeDelegationTarget(currentValue, key, set) {
      set(delegationRefs(currentValue).filter((ref) => delegationKey(ref) !== key));
    }
    function openDelegationPicker(currentValue) {
      state.setState({
        delegationPickerSelected: delegationRefs(currentValue).map((ref) =>
          delegationRowsByKey.value.get(delegationKey(ref))?.primaryKey ?? ref.agentId),
        delegationPickerOpen: true,
      });
    }
    function onDelegationPickerConfirm(keys) {
      const handle = formHandle.value;
      if (!handle) return;
      const heldByAgentId = new Map(delegationRefs(handle.values.value?.delegationTargets).map((ref) => [ref.agentId, ref]));
      handle.set("/delegationTargets", (Array.isArray(keys) ? keys : []).flatMap((key) => {
        const row = delegationRowsByPrimaryKey.value.get(key);
        const ref = row ? delegationRefFromRow(row) : undefined;
        if (ref) return [ref];
        const held = heldByAgentId.get(key);
        return held ? [held] : [];
      }));
    }

    async function openChat() {
      if (!selectedKey.value) return;
      if (detailDraft.value?.dirty) {
        notify({ kind: "warning", text: t("action.saveBeforeChat") });
        return;
      }
      await navigate(panelAddress(chatPath.value, { agentId: selectedKey.value })).catch(() => undefined);
    }

    function goBack() {
      void navigateBack(catalogPath.value);
    }

    function retry() {
      instance.refreshObjects();
    }

    function onSaved(saved) {
      if (creating.value && saved?.primaryKey) {
        void navigate(panelAddress(resolvePanelPath(values.value.catalogPath, DEFAULT_CATALOG_PATH) + "/detail", {
          selected: saved.primaryKey,
        })).catch(() => undefined);
      }
    }

    return {
      t,
      selectedKey,
      creating,
      formSlot,
      agentCategory,
      canEdit,
      canViewPermissions,
      recordStatus,
      detailReady,
      recordErrorText,
      detailDraft,
      screenRef,
      sections,
      activeSection,
      activeSectionLabel,
      activeSectionHint,
      enabledStatusOptions,
      dirtySectionKeys,
      activeSectionHasDefaults,
      activeSectionAtDefaults,
      resetActiveSectionDefaults,
      liveIcon,
      liveTitle,
      promptPreview,
      classScopeMode,
      classScopeModeOptions,
      selectedClassNames,
      removeClassName,
      clearClassNames,
      avatarIconOptions,
      avatarSwatches,
      avatarKeyOf,
      avatarSwatchIndexOf,
      selectAvatarKey,
      selectAvatarColor,
      skillsLoading,
      skillsError,
      skillDiagnostics,
      selectedSkillRows,
      removeSkill,
      setSkillPreload,
      openSkillPicker,
      onSkillPickerConfirm,
      toolsLoading,
      toolsError,
      selectedToolRows,
      removeTool,
      openToolPicker,
      onToolPickerConfirm,
      delegationLoading,
      delegationError,
      delegationModeOptions,
      delegationModeValue,
      setDelegationMode,
      selectedDelegationRows,
      removeDelegationTarget,
      openDelegationPicker,
      onDelegationPickerConfirm,
      goBack,
      openChat,
      retry,
      onSaved,
    };
  },
});
