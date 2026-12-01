import type { ManagerPresentation } from "@ontomato/ontology-manager";
import { brandProperties } from "@ontomato/design-tokens";
import { enterpriseBrand } from "@enterprise/brand-enterprise";

/**
 * Manager 组件专用属性，不是品牌色（c0287200）。2026-11-04 外壳统一：关系图标改用主色角色（原青色不在企业色板里），
 * 建模面板头不用渐变，筛选抽屉圆角按 DESIGN 的 lg。
 */
const managerProperties = {
  "--manager-model-catalog-min-height": "100%",
  "--manager-modeling-panel-header-background": "var(--el-bg-color)",
  "--manager-filter-drawer-radius": "var(--radius-lg) 0 0 var(--radius-lg)",
};

/**
 * 企业 Manager 的展示值，由 profile 交给组件。颜色变量与图谱节点色板都由企业品牌色源生成，与工作台主题同源；
 * 其余为组件专用属性。
 */
export const enterprisePresentation: ManagerPresentation = {
  themeProperties: {
    light: { ...brandProperties(enterpriseBrand, "light"), ...managerProperties },
    dark: { ...brandProperties(enterpriseBrand, "dark"), ...managerProperties },
  },
  nodePalette: enterpriseBrand.dataviz,
  maxFitZoom: null,
  dataBrowserDescription: (objectLabel) => objectLabel || "",
  compactDialogs: false,
};
