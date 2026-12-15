import { computed, onBeforeUnmount, shallowRef, watch } from "vue";
import { mountPanel, panelAddress, usePanelContext, usePanelOutput } from "@ontomato/sdk/panel";

const DEFAULT_DETAIL_PATH = "/ontology/agents/detail";

/*
 * Agents catalog: full-width searchable table with 28px agent avatars and single-line descriptions,
 * and navigation directly into the full agent editor for new definitions.
 * Create-button availability follows the owner's createForm admission check independently of list view grants.
 */
await mountPanel({
  setup() {
    const { instance, navigate, t } = usePanelContext();
    const values = instance.state.values;
    const title = computed(() => t(values.value.builderMode ? "panel.builderTitle" : "panel.name"));

    const listStatus = usePanelOutput("list", "status");
    const detailPath = computed(() => {
      const configured = values.value.detailPath;
      return typeof configured === "string" && configured.startsWith("/") ? configured : DEFAULT_DETAIL_PATH;
    });

    // Probe the owner's createForm admission rule directly so view-only readers see the real create availability and reason before entering the editor.
    const createFormStateRef = shallowRef(null);
    const hasMemberContext = typeof instance.memberContext === "function";
    if (hasMemberContext) {
      let active = true;
      onBeforeUnmount(() => {
        active = false;
      });
      void instance.memberContext("createForm").then((member) => {
        if (!active) return;
        createFormStateRef.value = member.data.use("createForm");
      }).catch(() => undefined);
    }

    const createFormState = computed(() => createFormStateRef.value?.value ?? null);
    const canCreate = computed(() => {
      if (!hasMemberContext) return listStatus.value !== "forbidden";
      return createFormState.value?.status === "ready";
    });
    const createUnavailableReason = computed(() => {
      if (!hasMemberContext) return "";
      const state = createFormState.value;
      if (!state || state.status === "loading" || state.status === "ready") return "";
      if (state.status === "forbidden") {
        const message = typeof state.message === "string" ? state.message.trim() : "";
        return message || t("agents.createForbidden");
      }
      if (state.status === "error") {
        const message = typeof state.error?.message === "string" ? state.error.message.trim() : "";
        return message || t("agents.createUnavailable");
      }
      return t("agents.createForbidden");
    });

    const creating = computed(() => values.value.creating === true);
    const setCreating = (open) => instance.state.set("creating", Boolean(open));

    const createButtonDisabled = computed(() => !canCreate.value);
    watch(creating, (open) => {
      if (open) void navigate(panelAddress(detailPath.value, { creating: true })).catch(() => undefined);
    }, { immediate: true });

    function agentCellName(value, displayText) {
      if (Array.isArray(value)) return typeof value[0] === "string" ? value[0] : "";
      if (typeof value === "string" && value.length > 0) return value;
      return typeof displayText === "string" ? displayText : "";
    }

    function agentCellIcon(value) {
      if (Array.isArray(value)) return typeof value[1] === "string" ? value[1] : "";
      return "";
    }

    function detailAddress(primaryKey) {
      return panelAddress(detailPath.value, { selected: primaryKey });
    }

    function openDetail(item) {
      if (!item?.primaryKey) return;
      if (creating.value) setCreating(false);
      void navigate(detailAddress(item.primaryKey)).catch(() => undefined);
    }

    function startCreate() {
      if (!canCreate.value) return;
      void navigate(panelAddress(detailPath.value, { creating: true })).catch(() => undefined);
    }

    return {
      t,
      title,
      listStatus,
      canCreate,
      createButtonDisabled,
      createUnavailableReason,
      creating,
      agentCellName,
      agentCellIcon,
      openDetail,
      startCreate,
      refresh: () => instance.refreshObjects(),
    };
  },
});
