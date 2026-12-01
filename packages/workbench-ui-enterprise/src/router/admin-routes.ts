import type { RouteRecordRaw } from "vue-router";

/** 企业独有的旧管理地址：工作台取消后台管理后只保留转址记录（旧数据浏览入口进 Manager 的数据浏览页）。 */
export const enterpriseAdminRedirects = {
  dataBrowser: {
    path: "/admin/data-browser",
    redirect: "/browser/data",
    meta: { group: "data-assets", permissions: ["ontology-modeling"] },
  },
} satisfies Record<string, RouteRecordRaw>;
