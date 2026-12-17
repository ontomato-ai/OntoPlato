import { computed, defineComponent, h, onBeforeUnmount, ref, watch } from "vue";
import {
  mountPanel,
  usePanelBack,
  usePanelContext,
  usePanelFormDraft,
  usePanelNarrow,
  usePanelOutput,
} from "@ontomato/sdk/panel";

const INTERFACE_TYPE = "platform:Interface";

/** Sets the currently expanded child row as the panel's edit target. */
const RowTargetSync = defineComponent({
  name: "RowTargetSync",
  props: {
    target: { type: Object, required: true },
    stateKey: { type: String, required: true },
  },
  setup(props, { slots }) {
    const { instance } = usePanelContext();
    const sync = (value) => {
      if (!value?.primaryKey) return;
      const current = instance.state.values.value[props.stateKey];
      if (current?.primaryKey === value.primaryKey) return;
      instance.state.set(props.stateKey, value);
    };
    sync(props.target);
    watch(() => props.target, sync);
    onBeforeUnmount(() => {
      const current = instance.state.values.value[props.stateKey];
      if (current?.primaryKey === props.target?.primaryKey) {
        instance.state.set(props.stateKey, null);
      }
    });
    return () => h("div", slots.default?.());
  },
});

await mountPanel({
  components: { RowTargetSync },
  setup() {
    const { instance, t, notify } = usePanelContext();
    const rootRef = ref(null);
    const narrow = usePanelNarrow(rootRef);
    const dialogWidth = computed(() => (narrow.value ? "94%" : "620px"));

    const state = computed(() => instance.state.values.value);
    const selected = computed(() => state.value.selected ?? null);
    const selectedKey = computed(() => selected.value?.primaryKey ?? "");
    const creating = computed(() => state.value.creating === true);

    const search = computed({
      get: () => state.value.search ?? "",
      set: (value) => instance.state.set("search", value || null),
    });

    const catalogCount = usePanelOutput("catalog", "filteredCount");
    const detailStatus = usePanelOutput("detail", "status");
    const detailError = usePanelOutput("detail", "errorMessage");
    const detailClassName = usePanelOutput("detail", "className");
    const attributeCount = usePanelOutput("attributes", "loadedCount");
    const relationshipCount = usePanelOutput("relationships", "loadedCount");
    const actionCount = usePanelOutput("actions", "loadedCount");
    const implementationCount = usePanelOutput("implementations", "loadedCount");

    const detailEverReady = ref(false);
    watch(selectedKey, () => {
      detailEverReady.value = false;
    });
    watch([detailStatus, detailClassName], ([status, className]) => {
      if (selectedKey.value && status === "ready" && (!className || className === selectedKey.value)) {
        detailEverReady.value = true;
      }
    }, { immediate: true });

    const showDetailBody = computed(
      () => Boolean(selectedKey.value)
        && detailEverReady.value
        && detailStatus.value !== "forbidden"
        && detailStatus.value !== "empty"
        && detailStatus.value !== "missing",
    );

    const interfaceDraft = usePanelFormDraft("interfaceForm", { when: showDetailBody });

    function resetChildState() {
      return {
        creatingAttribute: false,
        editingAttribute: null,
        expandedAttributes: [],
        creatingRelationship: false,
        editingRelationship: null,
        expandedRelationships: [],
        creatingAction: false,
        editingAction: null,
        expandedActions: [],
        creatingImplementation: false,
        editingImplementation: null,
        expandedImplementations: [],
      };
    }

    function openInterface(reference) {
      const primaryKey = typeof reference === "string" ? reference : reference?.primaryKey;
      if (!primaryKey) return;
      instance.state.setState({
        selected: { className: INTERFACE_TYPE, primaryKey },
        creating: false,
        ...resetChildState(),
      });
    }

    function backToCatalog() {
      instance.state.setState({
        selected: null,
        creating: false,
        ...resetChildState(),
      });
    }

    function startCreate() {
      instance.state.setState({
        selected: null,
        creating: true,
        ...resetChildState(),
      });
    }

    function cancelCreate() {
      instance.state.set("creating", false);
    }

    const detailBack = usePanelBack(
      () => Boolean(selectedKey.value),
      backToCatalog,
      { pushHistory: true, forms: "interfaceForm" },
    );

    watch(selectedKey, (next, previous) => {
      if (!next || (previous && next !== previous)) {
        const patch = resetChildState();
        const current = instance.state.values.value;
        const changed = Object.entries(patch).some(([key, value]) => {
          const existing = current[key];
          return Array.isArray(value) ? (existing?.length ?? 0) !== 0 : existing !== value;
        });
        if (changed) instance.state.setState(patch);
      }
    }, { immediate: true });

    watch(creating, (value) => {
      if (!value) return;
      if (selected.value || !selectedKey.value && Object.values(state.value).some((item) => item === true)) {
        instance.state.setState({ selected: null, ...resetChildState() });
      }
    }, { immediate: true });

    const createInterfaceDialog = computed({
      get: () => creating.value && !selectedKey.value,
      set: (value) => {
        if (!value && creating.value) cancelCreate();
      },
    });

    function childCreateDialog(key, selectedValue) {
      return computed({
        get: () => Boolean(selectedValue.value && state.value[key] === true),
        set: (value) => {
          if (!value && state.value[key] === true) instance.state.set(key, false);
        },
      });
    }

    const createAttributeDialog = childCreateDialog("creatingAttribute", selectedKey);
    const createRelationshipDialog = childCreateDialog("creatingRelationship", selectedKey);
    const createActionDialog = childCreateDialog("creatingAction", selectedKey);
    const createImplementationDialog = childCreateDialog("creatingImplementation", selectedKey);

    function startChildCreate(flag) {
      if (!selectedKey.value) return;
      instance.state.set(flag, true);
    }

    function interfaceSaved(saved) {
      if (!creating.value) {
        instance.refreshObjects();
        return;
      }
      const key = saved?.primaryKey;
      if (key) openInterface(key);
      else instance.state.set("creating", false);
      instance.refreshObjects();
    }

    function interfaceDiscarded() {
      if (creating.value) cancelCreate();
    }

    function childSaved(flag, expandedKey) {
      instance.state.setState({ [flag]: false, [expandedKey]: [] });
      instance.refreshObjects();
      notify({ kind: "success", text: t("if.saved") });
    }

    function childDiscarded(flag) {
      if (state.value[flag] === true) instance.state.set(flag, false);
    }

    function childDeleted(flag, editingKey, expandedKey, outcome) {
      if (outcome?.kind !== "success") return;
      instance.state.setState({ [editingKey]: null, [expandedKey]: [] });
      instance.refreshObjects();
    }

    function onDeleteInterfaceDone(outcome) {
      if (outcome?.kind !== "success") return;
      backToCatalog();
      instance.refreshObjects();
    }

    function refresh() {
      void instance.refreshObjects();
    }

    return {
      rootRef,
      dialogWidth,
      t,
      search,
      creating,
      selected,
      selectedKey,
      catalogCount,
      detailStatus,
      detailError,
      detailEverReady,
      detailClassName,
      showDetailBody,
      attributeCount,
      relationshipCount,
      actionCount,
      implementationCount,
      interfaceDraft,
      createInterfaceDialog,
      createAttributeDialog,
      createRelationshipDialog,
      createActionDialog,
      createImplementationDialog,
      openInterface,
      backToCatalog: () => void detailBack.back(),
      startCreate,
      cancelCreate,
      startChildCreate,
      interfaceSaved,
      interfaceDiscarded,
      childSaved,
      childDiscarded,
      childDeleted,
      onDeleteInterfaceDone,
      refresh,
    };
  },
});
