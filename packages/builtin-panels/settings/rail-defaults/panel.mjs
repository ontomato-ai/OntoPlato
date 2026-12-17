import { computed } from "vue";
import { appIcon, mountPanel, usePanelContext } from "@ontomato/sdk/panel";

/*
 * Built-in rail defaults panel: the domain's default applications and agents (`platform:RailDefault.list`), in the
 * order everyone sees them in the platform rail, and the applications and agents an administrator can add, read
 * through the rail default owner's `candidates` read, which marks the gallery rows that are already defaults.
 */
await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();

    const searchText = computed({
      get: () => {
        const value = instance.state.values.value.search;
        return typeof value === "string" ? value : "";
      },
      set: (value) => {
        const next = typeof value === "string" ? value : "";
        instance.state.set("search", next === "" ? null : next);
      },
    });

    return { t, appIcon, searchText };
  },
});
