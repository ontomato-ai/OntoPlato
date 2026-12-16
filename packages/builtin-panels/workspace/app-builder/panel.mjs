import { computed, onBeforeUnmount, ref, shallowRef, watch } from "vue";
import {
  appIcon,
  mountPanel,
  usePanelContext,
  usePanelOperation,
  usePanelOutputs,
} from "@ontomato/sdk/panel";

const APPLICATION_TYPE = "platform:Application";
const AGENT_SESSION_TYPE = "platform:AgentSession";

function safeJsonArray(raw) {
  if (typeof raw !== "string" || !raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

await mountPanel({
  setup() {
    const { instance, navigate, notify, t } = usePanelContext();
    const values = instance.state.values;

    const projectsOutputs = usePanelOutputs("projects");
    const projectOutputs = usePanelOutputs("project");
    const chatOutputs = usePanelOutputs("chat");
    const previewEntries = computed(() => safeJsonArray(projectOutputs.value.previewEntriesJson));

    const projectsRef = ref(null);
    const projectRef = ref(null);
    const sourceFilesRef = ref(null);
    const sourceFileRef = ref(null);
    const sourceDiffRef = ref(null);
    const sourceCommitsRef = ref(null);
    const paneElement = ref(null);
    const publishFormRef = ref(null);
    const publishFormReloadKey = ref(0);
    const publishAccessMessage = ref("");
    const releasesRef = ref(null);

    const previewReloadKey = ref(0);
    const previewFlashVisible = ref(false);
    const previewSelection = shallowRef([]);
    let flashTimer = null;

    function showPreviewFlash() {
      previewFlashVisible.value = true;
      if (flashTimer) clearTimeout(flashTimer);
      flashTimer = setTimeout(() => {
        previewFlashVisible.value = false;
        flashTimer = null;
      }, 3000);
    }

    onBeforeUnmount(() => {
      if (flashTimer) clearTimeout(flashTimer);
    });

    // ---- Panel state bindings ----
    const currentAppRef = computed(() => values.value.app ?? null);
    const currentAppId = computed(() => currentAppRef.value?.primaryKey ?? null);
    const lastProjectDisplays = ref(new Map());

    const activeTab = computed(() => (typeof values.value.tab === "string" && values.value.tab ? values.value.tab : "preview"));
    const paneMode = computed(() => {
      const explicit = typeof values.value.pane === "string" && values.value.pane ? values.value.pane : null;
      if (explicit) return explicit;
      const appId = currentAppId.value;
      if (!appId || previewEntries.value.length === 0 || workspaceClosedApps.value.includes(appId)) return "closed";
      return "side";
    });
    const workspaceClosedApps = computed(() => (
      Array.isArray(values.value.workspaceClosedApps)
        ? values.value.workspaceClosedApps.filter((appId) => typeof appId === "string" && appId)
        : []
    ));

    function workspaceClosedNext(appId, closed) {
      if (!appId) return null;
      const current = workspaceClosedApps.value;
      const has = current.includes(appId);
      if (closed === has) return null;
      return closed ? [...current, appId] : current.filter((item) => item !== appId);
    }
    const selectedCommit = computed(() => (typeof values.value.commit === "string" && values.value.commit ? values.value.commit : null));
    const diffMode = computed(() => (typeof values.value.diffMode === "string" && values.value.diffMode ? values.value.diffMode : "latest"));

    const importPackageOpen = ref(false);
    const exportPackageOp = usePanelOperation("project", "exportPackage", {
      available: () => Boolean(currentAppId.value),
      onError: (error) => notify({ kind: "error", text: error.message }),
    });
    async function exportPackage() { await exportPackageOp.run(); }
    function onPackageImported(response) {
      const outcome = response?.kind === "dispatched" ? response.outcome : null;
      if (outcome?.kind !== "success") return;
      importPackageOpen.value = false;
      const appId = outcome.data?.appId ?? outcome.objects?.find(item => item.objectType === APPLICATION_TYPE)?.primaryKey;
      if (appId) instance.state.setState({ app: { className: APPLICATION_TYPE, primaryKey: appId }, session: null, selectedSession: null, tab: "files" });
      projectsRef.value?.refresh?.();
      if (outcome.message) notify({ kind: "success", text: outcome.message });
    }
    function onAssetUploaded(response) {
      const uploadedPath = response.outcome.data.path;
      instance.state.set("file", uploadedPath);
      refreshWorkspaceViews();
      previewReloadKey.value += 1;
    }
    const createDialogOpen = computed({
      get: () => values.value.createDialogOpen === true,
      set: (value) => {
        instance.state.set("createDialogOpen", Boolean(value));
      },
    });

    const editDialogOpen = computed({
      get: () => values.value.editDialogOpen === true,
      set: (value) => {
        instance.state.set("editDialogOpen", Boolean(value));
      },
    });

    const editTargetRef = computed(() => values.value.editTarget ?? null);

    const publishDrawerOpen = computed({
      get: () => values.value.publishDrawerOpen === true,
      set: (value) => {
        const next = Boolean(value);
        if (next) {
          instance.state.set("publishDrawerOpen", true);
        } else {
          instance.state.set("publishDrawerOpen", false);
        }
      },
    });

    const publishFormKey = computed(
      () => `${currentAppId.value ?? ""}:${publishFormReloadKey.value}`,
    );

    watch(
      [publishDrawerOpen, paneMode],
      ([open, mode]) => {
        if (open && mode === "closed") instance.state.set("pane", "side");
      },
      { immediate: true, flush: "sync" },
    );

    const activePreviewEntryId = computed({
      get: () => (typeof values.value.previewEntryId === "string" ? values.value.previewEntryId : ""),
      set: (value) => {
        instance.state.set("previewEntryId", value ? String(value) : null);
      },
    });

    // Keep diffTarget synchronized with commit & diffMode.
    watch(
      [selectedCommit, diffMode],
      ([commit, mode]) => {
        const next = commit || mode || "latest";
        if (values.value.diffTarget !== next) {
          instance.state.set("diffTarget", next);
        }
      },
      { immediate: true },
    );

    // Restore the selected session from the session deep link.
    watch(
      () => values.value.session,
      (sessionId) => {
        if ((values.value.selectedSession?.primaryKey ?? null) !== sessionId) {
          instance.state.set("selectedSession", sessionId ? { className: AGENT_SESSION_TYPE, primaryKey: sessionId } : null);
        }
      },
      { immediate: true },
    );

    // Track expanded applications so the active app opens automatically and expanding another selects it.
    let knownExpandedApps = new Set(
      Array.isArray(values.value.expandedApps) ? values.value.expandedApps : [],
    );

    function ensureAppExpanded(appId) {
      if (!appId) return;
      const current = Array.isArray(values.value.expandedApps) ? values.value.expandedApps : [];
      if (current.includes(appId)) {
        knownExpandedApps = new Set(current);
        return;
      }
      const next = [...current, appId];
      knownExpandedApps = new Set(next);
      instance.state.set("expandedApps", next);
    }

    function onProjectsExpandedChange(nextKeys) {
      if (!Array.isArray(nextKeys)) return;
      const prev = knownExpandedApps;
      knownExpandedApps = new Set(nextKeys);
      const added = nextKeys.find((key) => typeof key === "string" && !prev.has(key));
      if (added && added !== currentAppId.value) {
        instance.state.setState({
          app: { className: APPLICATION_TYPE, primaryKey: added },
          session: null,
          selectedSession: null,
        });
      }
    }

    watch(
      currentAppId,
      (nextAppId) => {
        if (nextAppId) ensureAppExpanded(nextAppId);
      },
      { immediate: true },
    );

    // Read the keys from the app switch itself before another state write replaces them.
    watch(currentAppId, () => {
      previewSelection.value = [];
      const patch = {
        file: null,
        commit: null,
        previewEntryId: null,
        previewPage: null,
      };
      patch.pane = null;
      if (!instance.state.lastPatchedKeys.has("session")) {
        patch.session = null;
        patch.selectedSession = null;
      }
      instance.state.setState(patch);
    }, { flush: "sync" });

    // ---- Project outputs ----
    // Name and icon identify the selected application object itself. A transient project-read failure may
    // temporarily withdraw the read's outputs, but it must not degrade the object's display to its internal id.
    watch(
      () => [projectOutputs.value.appId, projectOutputs.value.name, projectOutputs.value.icon],
      ([appId, name, icon]) => {
        if (typeof appId !== "string" || !appId || typeof name !== "string" || !name) return;
        const next = new Map(lastProjectDisplays.value);
        next.set(appId, { name, icon: typeof icon === "string" && icon ? icon : null });
        lastProjectDisplays.value = next;
      },
      { immediate: true },
    );
    const rememberedProjectDisplay = computed(() =>
      currentAppId.value ? lastProjectDisplays.value.get(currentAppId.value) ?? null : null,
    );
    const currentAppName = computed(() => {
      const name = projectOutputs.value.name;
      if (typeof name === "string" && name) return name;
      const listed = currentAppRef.value?.label;
      return rememberedProjectDisplay.value?.name
        ?? (typeof listed === "string" && listed ? listed : currentAppId.value ?? "");
    });
    const currentAppIcon = computed(() => {
      const icon = projectOutputs.value.icon;
      if (typeof icon === "string" && icon) return icon;
      const listed = currentAppRef.value?.fields?.icon;
      return rememberedProjectDisplay.value?.icon
        ?? (typeof listed === "string" && listed ? listed : "app-window");
    });
    const appIconComponent = computed(() => appIcon(currentAppIcon.value));
    const projectPublished = computed(() => projectOutputs.value.published === true);
    const projectOpenPath = computed(() => {
      const val = projectOutputs.value.openPath;
      return typeof val === "string" && val ? val : null;
    });
    const projectManagePath = computed(() => {
      const val = projectOutputs.value.managePath;
      return typeof val === "string" && val ? val : null;
    });
    const projectHeadCommit = computed(() => {
      const val = projectOutputs.value.headCommit;
      return typeof val === "string" && val ? val : null;
    });
    const chatBusy = computed(() => chatOutputs.value.busy === true);
    // The owner counts the other conversations for the session the project read is bound to.
    const otherSessionBusy = computed(() => projectOutputs.value.otherActiveRunCount > 0);

    const projectHasDrift = computed(() => projectOutputs.value.hasDrift === true);
    const projectDriftCount = computed(() => Number(projectOutputs.value.driftCount ?? 0));
    const driftItems = computed(() => safeJsonArray(projectOutputs.value.driftItemsJson));

    const projectHasConflicts = computed(() => projectOutputs.value.hasConflicts === true);
    const projectConflictCount = computed(() => Number(projectOutputs.value.conflictCount ?? 0));
    const conflictFiles = computed(() => safeJsonArray(projectOutputs.value.conflictFilesJson));

    // Auto-select first preview entry for multi-entry panel apps when none is chosen.
    watch(
      previewEntries,
      (entries) => {
        if (entries.length === 0) {
          if (values.value.previewEntryId !== null) instance.state.set("previewEntryId", null);
          return;
        }
        const current = values.value.previewEntryId;
        if (!current || !entries.some((entry) => entry.id === current)) {
          instance.state.set("previewEntryId", entries[0].id);
        }
      },
      { immediate: true },
    );

    // ---- Member operations (shared by human clicks and agent page_action) ----
    function refreshWorkspaceViews() {
      projectRef.value?.refresh?.();
      sourceFilesRef.value?.refresh?.();
      sourceFileRef.value?.refresh?.();
      sourceDiffRef.value?.refresh?.();
      sourceCommitsRef.value?.refresh?.();
      if (publishDrawerOpen.value) {
        if (!instance.forms.dirty("publishForm")) publishFormReloadKey.value += 1;
        releasesRef.value?.refresh?.();
      }
    }

    const syncOp = usePanelOperation("project", "sync", {
      available: () => Boolean(currentAppId.value && projectHasDrift.value),
      onSettled: () => {
        refreshWorkspaceViews();
        previewReloadKey.value += 1;
      },
      // A refusal, such as another conversation running, is told to the person; it must not replace the page.
      onError: (error) => notify({ kind: "error", text: error.message }),
    });

    // Who else is running is read again when this conversation changes and when its turn starts; the turn's end
    // refreshes in onChatRunComplete. The project read follows the session through its own parameter.
    watch(() => values.value.session, () => {
      projectsRef.value?.refresh?.();
    });
    watch(chatBusy, (busy) => {
      if (!busy) return;
      projectRef.value?.refresh?.();
      projectsRef.value?.refresh?.();
    });

    // ---- AgentChat context & chips ----
    const chatSessionContext = computed(() => (currentAppId.value ? { appId: currentAppId.value } : undefined));
    const chatGreeting = computed(() => t("chat.greeting", { name: currentAppName.value }));

    const carriedPageChip = computed(() => {
      if (activeTab.value === "preview") {
        const page = (typeof values.value.previewPage === "string" && values.value.previewPage) || currentAppName.value;
        return `${t("tab.preview")} · ${page}`;
      }
      if (activeTab.value === "files") {
        const file = typeof values.value.file === "string" ? values.value.file : "";
        return file ? `${t("tab.files")} · ${file}` : t("tab.files");
      }
      if (activeTab.value === "changes") {
        if (selectedCommit.value) return `${t("tab.changes")} · ${shortCommit(selectedCommit.value)}`;
        return `${t("tab.changes")} · ${diffMode.value === "working" ? t("changes.working") : t("changes.latest")}`;
      }
      return t("tab.history");
    });

    const carriedSelectionChip = computed(() => {
      const list = previewSelection.value;
      if (!list.length) return "";
      const first = list[0];
      return first.label || first.primaryKey || "";
    });

    const refreshTooltip = computed(() => {
      const base = t("action.refreshPreview");
      return projectHeadCommit.value ? `${base} (${shortCommit(projectHeadCommit.value)})` : base;
    });

    // ---- Helper functions & actions ----
    function shortCommit(sha) {
      return typeof sha === "string" ? sha.slice(0, 7) : "";
    }

    function setTab(nextTab) {
      instance.state.set("tab", nextTab);
    }

    function closePaneByUser() {
      const patch = { pane: "closed" };
      const closedApps = workspaceClosedNext(currentAppId.value, true);
      if (closedApps) patch.workspaceClosedApps = closedApps;
      instance.state.setState(patch);
    }

    function openPaneByUser() {
      const patch = { pane: "side" };
      const closedApps = workspaceClosedNext(currentAppId.value, false);
      if (closedApps) patch.workspaceClosedApps = closedApps;
      instance.state.setState(patch);
    }

    function toggleFullPane() {
      instance.state.set("pane", paneMode.value === "full" ? "side" : "full");
    }

    function selectDiffMode(mode) {
      instance.state.setState({ commit: null, diffMode: mode });
    }

    function startNewConversation(appRef) {
      const targetAppId = appRef?.primaryKey || currentAppId.value;
      const patch = { session: null, selectedSession: null };
      if (appRef && appRef.primaryKey) {
        patch.app = { className: APPLICATION_TYPE, primaryKey: appRef.primaryKey };
      }
      if (paneMode.value === "full") {
        patch.pane = "side";
      }
      instance.state.setState(patch);
      if (targetAppId) ensureAppExpanded(targetAppId);
    }

    function onChooseSession(appRef, sessionRef) {
      if (!sessionRef || !sessionRef.primaryKey) return;
      const patch = {
        session: sessionRef.primaryKey,
        selectedSession: { className: AGENT_SESSION_TYPE, primaryKey: sessionRef.primaryKey },
      };
      if (appRef && appRef.primaryKey && currentAppId.value !== appRef.primaryKey) {
        patch.app = { className: APPLICATION_TYPE, primaryKey: appRef.primaryKey };
      }
      if (paneMode.value === "full") {
        patch.pane = "side";
      }
      instance.state.setState(patch);
      if (appRef && appRef.primaryKey) ensureAppExpanded(appRef.primaryKey);
    }

    function openCreateDialog() {
      createDialogOpen.value = true;
    }

    function onDraftCreated(saved) {
      const patch = { createDialogOpen: false };
      if (saved && saved.primaryKey) {
        patch.app = { className: APPLICATION_TYPE, primaryKey: saved.primaryKey };
        patch.session = null;
        patch.selectedSession = null;
        patch.tab = "preview";
      }
      instance.state.setState(patch);
      if (saved && saved.primaryKey) ensureAppExpanded(saved.primaryKey);
      projectsRef.value?.refresh?.();
    }

    // One rule for every way the open application stops being valid: the first visit with none chosen, a link to one
    // that no longer exists, and deleting the open one. Another listed application is chosen; with none left, the page
    // shows that there are no applications.
    function selectValidApplication(refs) {
      if (currentAppId.value && refs.some((item) => item?.primaryKey === currentAppId.value)) return;
      const first = refs.find((item) => item?.primaryKey);
      if (!first && !currentAppId.value) return;
      instance.state.setState({
        app: first ? { className: first.className || APPLICATION_TYPE, primaryKey: first.primaryKey } : null,
        session: null,
        selectedSession: null,
        publishDrawerOpen: false,
      });
    }

    watch(() => projectsOutputs.value.listed, (refs) => {
      if (!Array.isArray(refs) || projectsOutputs.value.status === "error") return;
      selectValidApplication(refs);
    });

    function onProjectRowAction({ id, ref: appRef }) {
      if (!appRef || !appRef.primaryKey) return;
      if (id === "newChat") {
        startNewConversation(appRef);
      } else if (id === "editMeta") {
        instance.state.setState({
          editTarget: { className: APPLICATION_TYPE, primaryKey: appRef.primaryKey },
          editDialogOpen: true,
        });
      }
    }

    function onProjectOperationDone(operation, outcome, appRef) {
      if (operation !== "deleteDraft" && operation !== "deletePublished") return;
      if (outcome?.kind !== "success" || !appRef?.primaryKey) return;
      // Decided at once, before the rail is read again, so the deleted application is not read in the meantime.
      const listed = Array.isArray(projectsOutputs.value.listed) ? projectsOutputs.value.listed : [];
      selectValidApplication(listed.filter((item) => item?.primaryKey !== appRef.primaryKey));
    }

    function onMetaSaved() {
      editDialogOpen.value = false;
      projectsRef.value?.refresh?.();
      projectRef.value?.refresh?.();
    }

    function openPublishDrawer() {
      publishAccessMessage.value = "";
      const patch = {
        publishDrawerOpen: true,
      };
      if (paneMode.value === "closed") patch.pane = "side";
      instance.state.setState(patch);
      projectRef.value?.refresh?.();
    }

    function onPublished(_application, saved) {
      publishAccessMessage.value = saved.data?.openingAccess ? saved.message ?? "" : "";
      projectsRef.value?.refresh?.();
      projectRef.value?.refresh?.();
      releasesRef.value?.refresh?.();
      publishFormReloadKey.value += 1;
    }

    function openCommitChanges(commitSha) {
      if (!commitSha) return;
      const patch = { commit: commitSha, tab: "changes" };
      if (paneMode.value === "closed") patch.pane = "side";
      instance.state.setState(patch);
    }

    function onCommitRowAction({ id, ref: commitRef }) {
      if (!commitRef || !commitRef.primaryKey) return;
      if (id === "viewDiff") {
        openCommitChanges(commitRef.primaryKey);
      }
    }

    function refreshPreview() {
      previewReloadKey.value += 1;
      projectRef.value?.refresh?.();
    }

    function onChatRunComplete(payload) {
      refreshWorkspaceViews();
      projectsRef.value?.refresh?.();
      if (payload?.ok) {
        previewReloadKey.value += 1;
        showPreviewFlash();
      }
    }

    function onPreviewContextChange(ctx) {
      instance.state.set("previewPage", ctx?.page ?? null);
      previewSelection.value = Array.isArray(ctx?.selection) ? ctx.selection : [];
    }

    function onPreviewStatusChange() {
      // Status is displayed directly inside AppPreview; no extra panel action required.
    }

    const syncSourceRunning = computed(() => Boolean(syncOp.running.value));
    async function runSyncSource() {
      await syncOp.run();
    }


    function driftStatusLabel(status) {
      if (status === "added") return t("drawer.driftAdded");
      if (status === "removed") return t("drawer.driftRemoved");
      return t("drawer.driftModified");
    }

    function jumpToConflictFile(filePath) {
      const patch = { publishDrawerOpen: false, file: filePath, tab: "files" };
      if (paneMode.value === "closed") patch.pane = "side";
      instance.state.setState(patch);
    }

    function openExternalPath(path) {
      if (path) navigate(path);
    }

    function navigateInternal(path) {
      if (path) {
        instance.state.set("publishDrawerOpen", false);
        navigate(path);
      }
    }

    return {
      t,
      importPackageOpen, exportPackage, onPackageImported, onAssetUploaded,
      projectsRef,
      projectRef,
      sourceFilesRef,
      sourceFileRef,
      sourceDiffRef,
      sourceCommitsRef,
      paneElement,
      publishFormRef,
      publishFormKey,
      publishAccessMessage,
      releasesRef,
      currentAppId,
      currentAppName,
      appIconComponent,
      activeTab,
      paneMode,
      selectedCommit,
      diffMode,
      createDialogOpen,
      editDialogOpen,
      editTargetRef,
      publishDrawerOpen,
      activePreviewEntryId,
      previewReloadKey,
      previewFlashVisible,
      projectPublished,
      projectOpenPath,
      projectManagePath,
      otherSessionBusy,
      projectHasDrift,
      projectDriftCount,
      driftItems,
      projectHasConflicts,
      projectConflictCount,
      conflictFiles,
      previewEntries,
      chatSessionContext,
      chatGreeting,
      carriedPageChip,
      carriedSelectionChip,
      refreshTooltip,
      syncSourceRunning,
      shortCommit,
      setTab,
      closePaneByUser,
      openPaneByUser,
      toggleFullPane,
      selectDiffMode,
      startNewConversation,
      onChooseSession,
      openCreateDialog,
      onDraftCreated,
      onProjectsExpandedChange,
      onProjectRowAction,
      onProjectOperationDone,
      onMetaSaved,
      openPublishDrawer,
      onPublished,
      openCommitChanges,
      onCommitRowAction,
      refreshPreview,
      onChatRunComplete,
      onPreviewContextChange,
      onPreviewStatusChange,
      runSyncSource,
      driftStatusLabel,
      jumpToConflictFile,
      openExternalPath,
      navigateInternal,
    };
  },
});
