import type { RuntimeDefaults } from "@ontomato/workbench-server";

/** 企业版历史本地默认值。只留在私有应用，不进入公共包。 */
export const enterpriseRuntimeDefaults: RuntimeDefaults = {
  postgresFallback: "postgresql://data_agent:data_agent@localhost:5432/data_agent",
  /** 企业历史缺省请求语言；不随 APP_DEFAULT_LOCALE 改变。 */
  requestLocaleFallback: "zh-CN",
};

