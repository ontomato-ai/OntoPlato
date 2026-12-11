import { computed } from "vue";
import {
  mountPanel,
  panelAddress,
  usePanelContext,
  usePanelOutput,
} from "@ontomato/sdk/panel";

const DETAIL_PATH = "/ontology/panels/detail";

const PanelsCatalog = {
  setup() {
    const { instance, navigate, notify, t } = usePanelContext();
    const state = instance.state;
    const values = state.values;

    const scopeModel = computed({
      get: () => (typeof values.value.scope === "string" && values.value.scope ? values.value.scope : "all"),
      set: (next) => state.set("scope", next || "all"),
    });
    const sortModel = computed({
      get: () => (typeof values.value.sort === "string" && values.value.sort ? values.value.sort : "updated"),
      set: (next) => state.set("sort", next || "updated"),
    });
    const templateFilterModel = computed({
      get: () => {
        if (values.value.templateFilter === true) return "template";
        if (values.value.templateFilter === false) return "ordinary";
        return "all";
      },
      set: (next) => {
        if (next === "template") state.set("templateFilter", true);
        else if (next === "ordinary") state.set("templateFilter", false);
        else state.set("templateFilter", null);
      },
    });

    const scopeOptions = computed(() => [
      { value: "all", label: t("scope.all") },
      { value: "mine", label: t("scope.mine") },
      { value: "shared", label: t("scope.shared") },
    ]);

    // Read-only count published by the unavailable panels diagnostic list.
    const unavailableCountOutput = usePanelOutput("unavailableList", "loadedCount");
    const hasUnavailablePanels = computed(
      () => typeof unavailableCountOutput.value === "number" && unavailableCountOutput.value > 0,
    );

    let forwarding = false;
    async function navigateToDetail(primaryKey) {
      if (!primaryKey || forwarding) return;
      forwarding = true;
      try {
        await navigate(panelAddress(DETAIL_PATH, { selected: primaryKey }));
      } catch (reason) {
        notify({ kind: "error", text: reason instanceof Error ? reason.message : String(reason) });
      } finally {
        forwarding = false;
      }
    }

    function openDetail(item) {
      if (!item?.primaryKey) return;
      void navigateToDetail(item.primaryKey);
    }

    return {
      t,
      scopeModel,
      scopeOptions,
      sortModel,
      templateFilterModel,
      hasUnavailablePanels,
      openDetail,
      refresh: () => instance.refreshObjects(),
    };
  },
};

await mountPanel(PanelsCatalog);
