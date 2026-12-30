import { computed, watch } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();
    const values = instance.state.values;
    const selectedClass = computed(() => values.value.selectedClass ?? null);
    const selectedAttribute = computed(() => values.value.selectedAttribute ?? null);
    const activeTab = computed(() => (values.value.activeTab === "relations" ? "relations" : "attributes"));

    watch(
      () => selectedClass.value?.primaryKey ?? "",
      (next, previous) => {
        if (next === previous) return;
        const patch = {};
        if (values.value.activeTab !== "attributes") patch.activeTab = "attributes";
        if (values.value.selectedAttribute) patch.selectedAttribute = null;
        if (Object.keys(patch).length > 0) instance.state.setState(patch);
      },
    );

    watch(activeTab, (next) => {
      if (next !== "attributes" && values.value.selectedAttribute) {
        instance.state.set("selectedAttribute", null);
      }
    });

    function selectTab(next) {
      if (next !== "attributes" && next !== "relations") return;
      if (activeTab.value !== next) instance.state.set("activeTab", next);
    }

    function closeAttributeEditor() {
      instance.state.set("selectedAttribute", null);
    }

    function onAttributeSaved() {
      closeAttributeEditor();
    }

    return { t, selectedClass, selectedAttribute, activeTab, selectTab, closeAttributeEditor, onAttributeSaved };
  },
});
