import type { RuntimeDefaults } from "@ontomato/workbench-server";

/** Platform local runtime defaults; request locale fallback follows APP_DEFAULT_LOCALE via i18n. */
export const enterpriseRuntimeDefaults: RuntimeDefaults = {
  postgresFallback: "postgresql://data_agent:data_agent@localhost:5432/data_agent",
};

