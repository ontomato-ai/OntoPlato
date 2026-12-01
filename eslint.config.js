import js from "@eslint/js";
import ts from "@typescript-eslint/eslint-plugin";
import tsParser from "@typescript-eslint/parser";
import globals from "globals";
import vue from "eslint-plugin-vue";
import prettierConfig from "eslint-config-prettier";
import vueParser from "vue-eslint-parser";

export default [
  {
    ignores: [
      "**/node_modules/**",
      "**/dist/**",
      // 第三方压缩库。
      "**/*.min.js",
      // 与源仓相同：默认运行资源与技能包不在 lint 范围（源 eslint.config.js 忽略 data/**、skills/**）。
      "packages/workbench-server-enterprise/resources/**",
      // Java 模块。
      "packages/data-engine-enterprise/**",
      "apps/data-engine/**",
    ],
  },
  js.configs.recommended,
  ...vue.configs["flat/recommended"],
  {
    files: ["**/*.ts"],
    languageOptions: {
      parser: tsParser,
      parserOptions: { ecmaVersion: 2022, sourceType: "module" },
      globals: { ...globals.node, ...globals.browser, ...globals.es2021 },
    },
    plugins: { "@typescript-eslint": ts },
    rules: {
      ...ts.configs.recommended.rules,
      "@typescript-eslint/no-unused-vars": [
        "warn",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
      "@typescript-eslint/no-explicit-any": "off",
      "@typescript-eslint/explicit-function-return-type": "off",
      "@typescript-eslint/explicit-module-boundary-types": "off",
      "@typescript-eslint/no-non-null-assertion": "off",
      "@typescript-eslint/no-require-imports": "off",
      "no-console": "off",
      "no-debugger": "warn",
    },
  },
  {
    // 这些 .mjs 都运行在 Node（应用构建入口、开发入口及其测试、Agent 技能命令行）：只补 Node 全局。
    files: ["apps/*/*.mjs", "scripts/**/*.mjs", "agent-skills/**/*.mjs"],
    languageOptions: { globals: globals.node },
  },
  {
    files: ["packages/*/resources/builtin-panels/**/*.mjs"],
    languageOptions: { globals: { ...globals.browser, ...globals.es2021 } },
  },
  {
    // Vue 单文件组件：与公共根配置的 Vue 块相同（公共的 no-enterprise 限制只属公共仓，不套用）。
    files: ["**/*.vue"],
    languageOptions: {
      parser: vueParser,
      parserOptions: { parser: tsParser, ecmaVersion: 2022, sourceType: "module" },
      globals: { ...globals.browser, ...globals.es2021 },
    },
    plugins: { "@typescript-eslint": ts },
    rules: {
      "vue/multi-word-component-names": "off",
      "vue/no-v-html": "off",
      "vue/require-default-prop": "off",
      ...prettierConfig.rules,
    },
  },
];
