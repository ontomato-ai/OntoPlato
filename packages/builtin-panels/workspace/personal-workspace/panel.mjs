import { computed, ref, watch } from "vue";
import {
  mountPanel,
  panelAddress,
  useCanOpenEntry,
  usePanelContext,
  usePanelOperation,
  usePanelOutput,
} from "@ontomato/sdk/panel";

/*
 * Built-in personal workspace panel (`/home`): the reader's personal boards. A greeting sits above a tab bar of the
 * reader's personal board tabs. The first tab, Overview, says how boards are made (create, attach an existing panel, pin
 * from a conversation) above a draggable, resizable, hideable 12-column GroupedGrid of the reader's scheduled tasks and
 * pinned objects, with slide-over inspection drawers. Every other tab is one personal board: a product panel placed by
 * `activeBoard` from the deep-linked `board` state (`/home?board=<panelId>`), titled by the panel's own name. Chatting and
 * recent conversations live in the workbench, not here.
 *
 * Boards are created, attached, renamed, detached (the tab only; the panel stays), deleted (own personal boards only) and
 * promoted to an application through the registered `personalBoards.*` operations. "Edit with an agent" on one of the
 * reader's own personal board tabs opens the workbench conversation with that board explicitly bound
 * (`/agents/chat?editBoard=<panelId>`); the host checks the board, hands the agent its source with the reader's next
 * message only, and the reader confirms any save.
 */

const PRODUCT_PANEL = "platform:ProductPanel";
const PERSONAL_BOARD = "platform:PersonalBoard";
const PROMOTION_BLOCKED = "PERSONAL_DEPENDENCIES_BLOCK_PROMOTION";

/** The workbench conversation an explicit "Edit with an agent" request opens. */
const CONVERSATION_PATH = "/agents/chat";

const BLOCK_ITEMS = [
  { id: "tasks", titleKey: "block.tasks" },
  { id: "objects", titleKey: "block.objects" },
];

const BLOCK_HEADER_LINKS = {
  tasks: [{ path: "/schedules", labelKey: "link.allTasks" }],
};

const LAYOUT_PRESETS = {
  balanced: {
    groups: [
      {
        id: "workspace",
        items: [
          { id: "tasks", colSpan: 6, rowSpan: 3 },
          { id: "objects", colSpan: 6, rowSpan: 3 },
        ],
      },
    ],
  },
  tasks: {
    groups: [
      {
        id: "workspace",
        items: [
          { id: "tasks", colSpan: 12, rowSpan: 4 },
          { id: "objects", colSpan: 12, rowSpan: 3 },
        ],
      },
    ],
  },
  data: {
    groups: [
      {
        id: "workspace",
        items: [
          { id: "objects", colSpan: 12, rowSpan: 4 },
          { id: "tasks", colSpan: 12, rowSpan: 3 },
        ],
      },
    ],
  },
};

const PRESET_LIST = [
  { id: "balanced", labelKey: "prefs.preset.balanced" },
  { id: "tasks", labelKey: "prefs.preset.tasks" },
  { id: "data", labelKey: "prefs.preset.data" },
];

function cloneLayout(source) {
  return {
    groups: (source?.groups ?? []).map((group) => ({
      id: group.id,
      ...(group.title ? { title: group.title } : {}),
      items: (group.items ?? []).map((item) => ({
        id: item.id,
        colSpan: item.colSpan,
        rowSpan: item.rowSpan,
        ...(item.hidden ? { hidden: true } : {}),
      })),
    })),
  };
}

function layoutSignature(layout) {
  const groups = Array.isArray(layout?.groups) ? layout.groups : [];
  return groups
    .flatMap((group) => (Array.isArray(group?.items) ? group.items : []))
    .map((item) => `${item?.id ?? ""}:${item?.colSpan ?? ""}:${item?.rowSpan ?? ""}:${item?.hidden ? "1" : "0"}`)
    .join("|");
}

function greetingPeriodForHour(hour) {
  if (hour >= 5 && hour < 12) return "morning";
  if (hour >= 12 && hour < 18) return "afternoon";
  return "evening";
}

function objectPathFromRef(ref) {
  if (!ref?.className || !ref?.primaryKey) return "";
  return panelAddress("/home/object-detail", {
    selected: { className: ref.className, primaryKey: ref.primaryKey },
  });
}

function taskPathFromPrimaryKey(primaryKey) {
  if (!primaryKey) return "/schedules";
  return `/schedules?selectedTask=${encodeURIComponent(primaryKey)}`;
}

function outcomeOf(receipt) {
  if (!receipt || typeof receipt !== "object") return { kind: "unknown" };
  if (receipt.decision === "cancel") return { kind: "cancel" };
  const response = receipt.response ?? receipt;
  if (response?.kind === "not-dispatched") return { kind: "refusal", message: response.message };
  return response?.outcome ?? receipt.outcome ?? { kind: "unknown" };
}

await mountPanel({
  setup() {
    const sampleGuideOpen = ref(false);
    const { instance, navigate, notify, t, currentUser } = usePanelContext();
    const values = instance.state.values;

    const greetingText = computed(() => {
      const period = greetingPeriodForHour(new Date().getHours());
      const displayName = currentUser?.value?.displayName?.trim();
      if (displayName) {
        return t(`hero.greetingNamed.${period}`, { name: displayName });
      }
      return t(`hero.greeting.${period}`);
    });
    const preferencesOpen = ref(false);
    const refreshingAll = ref(false);
    const projectionRefs = new Map();

    const gridHiddenCount = usePanelOutput("workspaceGrid", "hiddenCount");

    const currentLayout = computed(() => {
      const value = values.value.overviewLayout;
      return value && typeof value === "object" && Array.isArray(value.groups)
        ? value
        : LAYOUT_PRESETS.balanced;
    });

    const activePresetId = computed(() => {
      const current = layoutSignature(currentLayout.value);
      for (const preset of PRESET_LIST) {
        if (layoutSignature(LAYOUT_PRESETS[preset.id]) === current) return preset.id;
      }
      return null;
    });

    const hiddenItems = computed(() => {
      const hiddenIds = new Set();
      for (const group of currentLayout.value.groups ?? []) {
        for (const item of group.items ?? []) {
          if (item?.hidden && typeof item.id === "string") hiddenIds.add(item.id);
        }
      }
      return BLOCK_ITEMS.filter((entry) => hiddenIds.has(entry.id));
    });

    const hiddenCount = computed(() => {
      const output = gridHiddenCount.value;
      return typeof output === "number" ? output : hiddenItems.value.length;
    });

    const openModeObjects = computed(() =>
      values.value.openModeObjects === "page" ? "page" : "drawer",
    );
    const openModeTasks = computed(() =>
      values.value.openModeTasks === "page" ? "page" : "drawer",
    );

    const selectedObject = computed(() => values.value.selectedObject ?? null);
    const hasSelectedObject = computed(() =>
      Boolean(selectedObject.value?.className && selectedObject.value?.primaryKey),
    );
    const selectedObjectPath = computed(() => objectPathFromRef(selectedObject.value));
    const objectDrawerOpen = computed({
      get: () => hasSelectedObject.value,
      set: (open) => {
        if (!open && hasSelectedObject.value) instance.state.set("selectedObject", null);
      },
    });

    const selectedTaskLabel = ref("");
    const selectedTaskOpenPath = ref("");
    const selectedTask = computed(() => values.value.selectedTask ?? null);
    const hasSelectedTask = computed(() => Boolean(selectedTask.value?.primaryKey));
    const selectedTaskTarget = computed(() => {
      const current = selectedTask.value;
      if (!current?.className || !current?.primaryKey) return null;
      return selectedTaskLabel.value
        ? { className: current.className, primaryKey: current.primaryKey, label: selectedTaskLabel.value }
        : { className: current.className, primaryKey: current.primaryKey };
    });
    const selectedTaskPath = computed(() => {
      if (selectedTaskOpenPath.value) return selectedTaskOpenPath.value;
      return selectedTask.value?.primaryKey ? taskPathFromPrimaryKey(selectedTask.value.primaryKey) : "";
    });
    const taskDrawerOpen = computed({
      get: () => hasSelectedTask.value,
      set: (open) => {
        if (!open && hasSelectedTask.value) {
          selectedTaskLabel.value = "";
          selectedTaskOpenPath.value = "";
          instance.state.set("selectedTask", null);
        }
      },
    });

    function bindProjection(slotName) {
      return (el) => {
        if (el && typeof el.refresh === "function") {
          projectionRefs.set(slotName, el);
        } else {
          projectionRefs.delete(slotName);
        }
      };
    }

    function refreshAll() {
      if (refreshingAll.value) return;
      refreshingAll.value = true;
      try {
        for (const projection of projectionRefs.values()) {
          projection.refresh?.();
        }
      } finally {
        setTimeout(() => {
          refreshingAll.value = false;
        }, 350);
      }
    }

    const canOpenEntry = useCanOpenEntry();

    function openPath(path) {
      if (!path) return;
      void navigate(path);
    }

    function blockHeaderLinks(itemId) {
      return (BLOCK_HEADER_LINKS[itemId] ?? []).filter((link) => canOpenEntry(link.path));
    }

    function setOpenMode(field, mode) {
      instance.state.set(field, mode === "page" ? "page" : "drawer");
    }

    function applyPreset(presetId) {
      const preset = LAYOUT_PRESETS[presetId] ?? LAYOUT_PRESETS.balanced;
      instance.state.set("overviewLayout", cloneLayout(preset));
      notify({ kind: "success", text: t("notice.presetApplied") });
    }

    function resetDefaultLayout() {
      instance.state.set("overviewLayout", cloneLayout(LAYOUT_PRESETS.balanced));
      notify({ kind: "success", text: t("notice.layoutReset") });
    }

    function restoreBlock(itemId) {
      const next = cloneLayout(currentLayout.value);
      for (const group of next.groups) {
        for (const item of group.items) {
          if (item.id === itemId) delete item.hidden;
        }
      }
      instance.state.set("overviewLayout", next);
    }

    function restoreAllHidden() {
      const next = cloneLayout(currentLayout.value);
      for (const group of next.groups) {
        for (const item of group.items) {
          delete item.hidden;
        }
      }
      instance.state.set("overviewLayout", next);
    }

    function onChooseObject(ref) {
      if (!ref?.className || !ref?.primaryKey) return;
      if (openModeObjects.value === "page") {
        openPath(objectPathFromRef(ref));
        return;
      }
      instance.state.set("selectedObject", { className: ref.className, primaryKey: ref.primaryKey });
    }

    function onSelectTask(task) {
      const ref = task?.ref ?? (task?.id ? { className: "platform:Trigger", primaryKey: task.id } : null);
      if (!ref?.className || !ref?.primaryKey) return;
      const targetPath = task?.row?.outputs?.openPath || taskPathFromPrimaryKey(ref.primaryKey);
      if (openModeTasks.value === "page") {
        openPath(targetPath);
        return;
      }
      selectedTaskLabel.value = typeof task?.title === "string" ? task.title : "";
      selectedTaskOpenPath.value = targetPath;
      instance.state.set("selectedTask", { className: ref.className, primaryKey: ref.primaryKey });
    }

    function onResolveTask(task) {
      const taskId = task?.id ?? task?.ref?.primaryKey;
      if (!taskId) return;
      openPath(taskPathFromPrimaryKey(taskId));
    }


    // ---------- Personal boards ----------
    // `board` is the open tab's panel ID, the page's deep link (`/home?board=<panelId>`). `selectedBoard` places that panel
    // in `activeBoard`, and `boardTab` is the tab strip's own selection of the same board as a personal board row. The
    // other two follow `board`; no board is Overview.
    const boardId = computed(() => (typeof values.value.board === "string" && values.value.board ? values.value.board : null));
    const hasBoard = computed(() => Boolean(boardId.value));
    const boardListStatus = usePanelOutput("boardTabs", "status");
    const listedBoards = usePanelOutput("boardTabs", "listed");
    const boardLabel = usePanelOutput("boardTabs", "selectedLabel");

    function boardState(panelId) {
      return {
        board: panelId,
        selectedBoard: panelId ? { className: PRODUCT_PANEL, primaryKey: panelId } : null,
        boardTab: panelId ? { className: PERSONAL_BOARD, primaryKey: panelId } : null,
      };
    }

    watch(() => values.value.boardTab?.primaryKey ?? null, (tabId) => {
      if (tabId && tabId !== boardId.value) instance.state.setState(boardState(tabId));
    });
    watch(boardId, (id) => {
      const placed = values.value.selectedBoard?.primaryKey ?? null;
      const tab = values.value.boardTab?.primaryKey ?? null;
      if (placed !== id || tab !== id) instance.state.setState(boardState(id));
    }, { immediate: true });

    function showOverview() {
      if (boardId.value || values.value.selectedBoard || values.value.boardTab) instance.state.setState(boardState(null));
    }

    function openBoard(panelId) {
      if (panelId) instance.state.setState(boardState(panelId));
    }

    function refreshBoards() {
      projectionRefs.get("boardTabs")?.refresh?.();
    }

    // A board the list showed and no longer shows was detached or deleted: return to Overview. A board the list has not
    // shown yet (a pin that just created it) is left open while the list catches up.
    let seenBoards = new Set();
    watch([boardListStatus, listedBoards], ([status, list]) => {
      if (status !== "ready" && status !== "empty") return;
      const current = new Set((Array.isArray(list) ? list : []).map((item) => item?.primaryKey).filter(Boolean));
      if (boardId.value && seenBoards.has(boardId.value) && !current.has(boardId.value)) showOverview();
      seenBoards = current;
    });

    function notifyOutcomeFailure(outcome) {
      if (outcome.kind === "cancel") return;
      notify({ kind: "error", text: t("notice.actionFailed", { reason: outcome.message || outcome.code || "" }) });
    }

    function notifyError(error) {
      notify({ kind: "error", text: t("notice.actionFailed", { reason: error?.message ?? String(error) }) });
    }

    // New board
    const createOpen = ref(false);
    const createName = ref("");
    const opCreate = usePanelOperation("boardActions", "create", {
      onSettled(receipt) {
        const outcome = outcomeOf(receipt);
        if (outcome.kind !== "success") return notifyOutcomeFailure(outcome);
        createOpen.value = false;
        notify({ kind: "success", text: t("board.created", { name: createName.value.trim() }) });
        refreshBoards();
        openBoard(outcome.data?.panelId);
      },
      onError: notifyError,
    });
    function openCreate() {
      createName.value = "";
      createOpen.value = true;
    }
    async function confirmCreate() {
      const name = createName.value.trim();
      if (!name || opCreate.running.value) return;
      await opCreate.run({ name });
    }

    // Attach an existing panel: nothing is copied, and detaching it later never deletes it.
    const attachOpen = ref(false);
    const attachTargetId = computed(() => values.value.attachTarget?.primaryKey ?? null);
    const opAttach = usePanelOperation("boardActions", "attach", {
      onSettled(receipt) {
        const outcome = outcomeOf(receipt);
        if (outcome.kind !== "success") return notifyOutcomeFailure(outcome);
        attachOpen.value = false;
        instance.state.set("attachTarget", null);
        notify({ kind: "success", text: t("board.attached") });
        refreshBoards();
        openBoard(outcome.data?.panelId);
      },
      onError: notifyError,
    });
    function openAttach() {
      instance.state.set("attachTarget", null);
      attachOpen.value = true;
    }
    async function confirmAttach() {
      if (!attachTargetId.value || opAttach.running.value) return;
      await opAttach.run({ panelId: attachTargetId.value });
    }

    // Promote to an application; a refusal names the personal dependencies that block it.
    const promoteOpen = ref(false);
    const promotePanelId = ref("");
    const promoteName = ref("");
    const promoteBlockers = ref([]);
    const opPromote = usePanelOperation("boardActions", "promoteToApp", {
      onSettled(receipt) {
        const outcome = outcomeOf(receipt);
        if (outcome.kind === "success") {
          promoteOpen.value = false;
          notify({ kind: "success", text: t("board.promoted") });
          const applicationId = outcome.data?.applicationId;
          if (applicationId && canOpenEntry("/app-builder")) openPath(`/app-builder?app=${encodeURIComponent(applicationId)}`);
          return;
        }
        if (!showPromotionBlockers(outcome)) notifyOutcomeFailure(outcome);
      },
      onError(error) {
        if (!showPromotionBlockers(error)) notifyError(error);
      },
    });
    /** The owner's refusal names the personal dependencies in its details (or, over HTTP, in the refusal body). */
    function showPromotionBlockers(refusal) {
      const body = [refusal?.details, refusal?.payload, refusal].find((item) => item?.code === PROMOTION_BLOCKED && Array.isArray(item.dependencies));
      if (!body && refusal?.code !== PROMOTION_BLOCKED) return false;
      promoteBlockers.value = (body?.dependencies ?? [])
        .filter((item) => item && typeof item.id === "string")
        .map((item) => ({ kind: String(item.kind ?? ""), id: item.id, name: typeof item.name === "string" && item.name ? item.name : item.id }));
      return true;
    }
    function dependencyKind(kind) {
      return ["PANEL", "PROJECTION", "METRIC", "READ_FUNCTION"].includes(kind) ? t(`board.dependency.${kind}`) : kind;
    }
    async function confirmPromote() {
      if (!promotePanelId.value || opPromote.running.value) return;
      promoteBlockers.value = [];
      const name = promoteName.value.trim();
      await opPromote.run({ panelId: promotePanelId.value, ...(name ? { name } : {}) });
    }

    /**
     * "Edit with an agent" on one of the reader's own personal board tabs (the row action is offered only on an available,
     * editable personal board): the workbench conversation opens with exactly this board bound for editing and the
     * request's opening sentence in its composer. Nothing of the board is sent until the reader sends that message.
     */
    function editBoardWithAgent(panelId) {
      if (!canOpenEntry(CONVERSATION_PATH)) {
        notify({ kind: "error", text: t("board.aiEditUnavailable") });
        return;
      }
      const query = new URLSearchParams({ editBoard: panelId, editBoardPrefill: t("board.aiEditPrefill") });
      openPath(`${CONVERSATION_PATH}?${query}`);
    }

    function onBoardRowAction(payload) {
      const panelId = payload?.ref?.primaryKey;
      if (!panelId) return;
      if (payload.id === "editWithAgent") {
        editBoardWithAgent(panelId);
        return;
      }
      if (payload.id === "promote") {
        promotePanelId.value = panelId;
        promoteName.value = panelId === boardId.value && typeof boardLabel.value === "string" ? boardLabel.value : "";
        promoteBlockers.value = [];
        promoteOpen.value = true;
      }
    }

    return {
      t,
      greetingText,
      sampleGuideOpen,
      preferencesOpen,
      refreshingAll,
      hiddenCount,
      hiddenItems,
      activePresetId,
      presets: PRESET_LIST,
      openModeObjects,
      openModeTasks,
      hasSelectedObject,
      selectedObject,
      selectedObjectPath,
      objectDrawerOpen,
      hasSelectedTask,
      selectedTaskTarget,
      selectedTaskPath,
      taskDrawerOpen,
      bindProjection,
      refreshAll,
      openPath,
      canOpenEntry,
      blockHeaderLinks,
      setOpenMode,
      applyPreset,
      resetDefaultLayout,
      restoreBlock,
      restoreAllHidden,
      onChooseObject,
      onSelectTask,
      onResolveTask,
      hasBoard,
      showOverview,
      onBoardRowAction,
      createOpen,
      createName,
      creating: opCreate.running,
      openCreate,
      confirmCreate,
      attachOpen,
      attachTargetId,
      attaching: opAttach.running,
      openAttach,
      confirmAttach,
      promoteOpen,
      promoteName,
      promoteBlockers,
      promoting: opPromote.running,
      confirmPromote,
      dependencyKind,
    };
  },
});
