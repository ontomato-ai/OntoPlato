import type { NativeLayout } from "@ontomato/platform-web";
import { ElMessage } from "element-plus";
import type { EnterprisePlatformApi } from "@enterprise/platform-admin-enterprise";

/**
 * The edition's external applications, in rail order after the platform's own.
 *
 * The data governance platform is reached through a signed jump: the ontology service signs the address, so the rail asks
 * the host for it and opens it in a new tab. A failed signature shows its message here and opens no blank tab.
 */
export function enterpriseExternalRenderers(api: EnterprisePlatformApi, t: (key: string) => string): Record<string, NativeLayout> {
  const openDataGovernance = async () => {
    try {
      const response = await api.getDataGovernanceSsoUrl();
      if (response.redirect_url) window.open(response.redirect_url, "_blank", "noopener");
      else ElMessage.error(response.error || response.message || t("common.dataGovernanceJumpFailed"));
    } catch (error) {
      ElMessage.error(error instanceof Error ? error.message : t("common.dataGovernanceJumpFailed"));
    }
  };
  return { "data-governance": { sections: [], open: () => void openDataGovernance() } };
}
