import { computed } from "vue";
import {
  mountPanel,
  usePanelContext,
  usePanelOutput,
} from "@ontomato/sdk/panel";

/*
 * Built-in share links management panel (`builtin-product-share-links`):
 * - `mineLinks` reads `platform:ApplicationShareLink.list(scope="mine")` and binds row-level `applicationShareLink.revoke`.
 * - `domainLinks` reads `platform:ApplicationShareLink.list(scope="domain")`; its server-returned read status (`ready`/`empty`
 *   vs `forbidden`) is the single source of truth for exposing the "All in domain" scope switch.
 */
await mountPanel({
  setup() {
    const { instance, t } = usePanelContext();
    const values = instance.state.values;

    const domainStatus = usePanelOutput("domainLinks", "status");
    const canViewDomain = computed(() => domainStatus.value === "ready" || domainStatus.value === "empty");
    const activeScope = computed(() => (canViewDomain.value && values.value.scope === "domain" ? "domain" : "mine"));

    const scopeOptions = computed(() => [
      { value: "mine", label: t("scope.mine") },
      { value: "domain", label: t("scope.domain") },
    ]);

    function setScope(next) {
      instance.state.set("scope", next === "domain" ? "domain" : "mine");
    }

    function refresh() {
      instance.refreshObjects();
    }

    return {
      t,
      canViewDomain,
      activeScope,
      scopeOptions,
      setScope,
      refresh,
    };
  },
});
