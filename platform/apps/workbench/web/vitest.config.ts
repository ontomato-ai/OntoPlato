import { fileURLToPath } from "node:url";
import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vitest/config";
import { elementComponents } from "../node_modules/@ontomato/apps-sdk/element-components.mjs";
import { panelAppearance } from "../node_modules/@ontomato/apps-sdk/panel-appearance.mjs";

/*
 * 公共包的源码在本工作区里是通过 ../ontomato 链接进来的，它们自己会从公共仓的 node_modules 解析 vue 等运行时，
 * 应用则从企业仓解析：同一页面里于是出现两份 Vue，渲染时报 currentRenderingInstance 为 null。这里让这些运行时
 * 只保留一份，全部解析到企业仓这一侧。
 *
 * 平台页面直接运行带代码的面板，用的是 SDK 源码，它要构建期模块和产品版本：测试和构建一样接上 SDK 的插件和 edition。
 */
const editionSource = fileURLToPath(new URL("./src/sdk-edition.ts", import.meta.url));

export default defineConfig(async () => ({
  plugins: [vue(), elementComponents(), await panelAppearance(editionSource)],
  resolve: {
    dedupe: ["vue", "vue-router", "vue-i18n", "element-plus", "pinia"],
    alias: [{ find: /^apps-sdk:edition$/, replacement: editionSource }],
  },
  test: {
    environment: "happy-dom",
    include: ["src/**/__tests__/**/*.test.ts"],
  },
}));
