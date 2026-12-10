import { mountPanel, panelAddress, usePanelContext, usePanelOutput } from "@ontomato/sdk/panel";

const DETAIL_PATH = "/ontology/assets/metrics/detail";

/*
 * Metric views catalog panel: full-width unpaged searchable table with matched count. Row selection and creation
 * navigate to the dedicated non-menu detail entry.
 */
await mountPanel({
  setup() {
    const { navigate } = usePanelContext();
    const listTotal = usePanelOutput("list", "total");

    function openDetail(ref) {
      if (!ref?.primaryKey) return;
      void navigate(panelAddress(DETAIL_PATH, { selected: ref.primaryKey })).catch(() => undefined);
    }

    function startCreate() {
      void navigate(panelAddress(DETAIL_PATH, { mode: "create" })).catch(() => undefined);
    }

    return {
      listTotal,
      openDetail,
      startCreate,
    };
  },
});
