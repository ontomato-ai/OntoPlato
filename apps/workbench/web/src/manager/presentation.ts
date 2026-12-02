import type { ManagerPresentation } from "@ontomato/ontology-manager";
import { brandProperties, ontomatoBrand } from "@ontomato/design-tokens";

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
 * Manager 的展示值，由 profile 交给组件。颜色变量与图谱节点色板都由产品品牌色源生成，与工作台主题同源；
 * 其余为组件专用属性。
 */
export const managerPresentation: ManagerPresentation = {
  themeProperties: {
    light: { ...brandProperties(ontomatoBrand, "light"), ...managerProperties },
    dark: { ...brandProperties(ontomatoBrand, "dark"), ...managerProperties },
  },
  nodePalette: ontomatoBrand.dataviz,
  maxFitZoom: null,
  dataBrowserDescription: (objectLabel) => objectLabel || "",
  compactDialogs: false,
};
