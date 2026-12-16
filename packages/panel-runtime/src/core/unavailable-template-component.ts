import { defineComponent, h, type Component } from "vue";
import { useI18n } from "vue-i18n";
import { DataState } from "@ontomato/foundation-ui/data-state";
import { useDataStateLabels } from "./data-state-labels";

/** A template tag whose component was not approved or could not be loaded fails in its own place, never the panel's. */
export function unavailableTemplateComponent(localName: string, message?: string): Component {
  return defineComponent({
    name: `UnavailablePanelComponent(${localName})`,
    setup() {
      const { t } = useI18n();
      const labels = useDataStateLabels();
      return () => h(DataState as unknown as Component, {
        result: {
          status: "error",
          error: { code: "PANEL_COMPONENT_UNAVAILABLE", message: message ?? t("platform.memberUnavailable") },
        },
        labels: labels.value,
      });
    },
  });
}
