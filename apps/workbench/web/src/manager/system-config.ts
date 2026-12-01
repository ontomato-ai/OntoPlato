import type { BusinessConfigProps } from "@ontomato/platform-admin";

/** 本版系统配置页的原值（迁出工作台前企业 BusinessConfig 与子卡的值）。 */
export const enterpriseSystemConfig: BusinessConfigProps = {
  defaultLanguage: "zh-CN",
  adapterDisplay: {
    labelWidth: "140px",
    urlSpan: 16,
    credentialSpan: 8,
  },
  // 企业数据引擎的语言资源：公共 en 与企业七语（原下拉顺序与原标签）。
  languageOptions: [
    { value: "zh-CN", label: "简体中文" },
    { value: "zh-TW", label: "繁體中文" },
    { value: "en", label: "English" },
    { value: "ja", label: "日本語" },
    { value: "fr", label: "Français" },
    { value: "it", label: "Italiano" },
    { value: "de", label: "Deutsch" },
    { value: "ar", label: "العربية" },
  ],
};
