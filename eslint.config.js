import js from "@eslint/js";
import ts from "@typescript-eslint/eslint-plugin";
import tsParser from "@typescript-eslint/parser";
import globals from "globals";
import vue from "eslint-plugin-vue";
import prettierConfig from "eslint-config-prettier";
import vueParser from "vue-eslint-parser";

const layerSpec = "the Node.js server module and dependency rules";
const frontendLayerSpec = "the Layer 0-4 frontend and product-layer dependency rules";
const server = "packages/workbench-server/src";

const retiredPackages = ["ontology-manager", "platform-schedules", "workbench-ui"];
const frontendPackages = [
  "platform-auth",
  "platform-core",
  "foundation-ui",
  "agent-shell-ui",
  "panel-runtime",
  "apps-sdk",
  "platform-shell",
  "platform-web",
  "platform-admin",
  "builtin-panels",
];
const allWorkspacePackages = [
  "contracts",
  "design-tokens",
  "markdown",
  "service-logging",
  "model-directory",
  ...frontendPackages,
  "workbench-server",
  "agent-runtime",
  "skill-scripts",
  ...retiredPackages,
];

const pkgGroup = (names) => names.join("|");
const restrict = (patterns) => ["error", { patterns }];
const layerPatterns = (source, targets) =>
  targets.map((target) => ({
    regex: `^(\\.\\./)+${target}(/|$)`,
    message: `${source} must not depend on ${target}, see ${layerSpec}`,
  }));

/**
 * Build no-restricted-imports patterns for a workspace layer.
 * - `allowed`: `@ontomato/*` package short names this layer may import.
 * - `forbiddenRelative`: workspace package directories forbidden via relative imports.
 */
const workspaceBoundaryPatterns = ({
  source,
  allowed = [],
  forbiddenRelative = allWorkspacePackages.filter((name) => !allowed.includes(name)),
  forbidAppsRelative = true,
  message,
  extra = [],
}) => [
  {
    regex: allowed.length > 0 ? `^@ontomato/(?!(${pkgGroup(allowed)})(/|$))` : "^@ontomato/",
    message,
  },
  ...(forbiddenRelative.length > 0
    ? [
        {
          regex: `^(\\.\\./)+(?:packages/)?(${pkgGroup(forbiddenRelative)})/`,
          message: `${source} must not bypass package boundaries via relative imports (${message})`,
        },
      ]
    : []),
  ...(forbidAppsRelative
    ? [
        {
          regex: "^(\\.\\./)+apps/",
          message: `${source} must not import from apps/ (${message})`,
        },
      ]
    : []),
  ...extra,
];

const retiredPackagePatterns = (source) => [
  {
    regex: `^@ontomato/(${pkgGroup(retiredPackages)})(/|$)`,
    message: `${source} must not reference retired packages (${retiredPackages.join(", ")})`,
  },
  {
    regex: `^(\\.\\./)+(?:packages/)?(${pkgGroup(retiredPackages)})/`,
    message: `${source} must not reference retired packages (${retiredPackages.join(", ")})`,
  },
];

const serverExternalBoundaryPatterns = workspaceBoundaryPatterns({
  source: "workbench-server",
  allowed: ["contracts", "design-tokens", "markdown", "service-logging", "model-directory", "workbench-server"],
  forbiddenRelative: [...frontendPackages, ...retiredPackages],
  message: `workbench-server may depend only on Layer 0 shared packages, never on frontend packages or retired packages (${frontendLayerSpec})`,
});

const serverTestBoundaryPatterns = [
  {
    regex: `^@ontomato/(${pkgGroup([
      "platform-auth",
      "platform-core",
      "foundation-ui",
      "agent-shell-ui",
      "platform-shell",
      "platform-web",
      "platform-admin",
      ...retiredPackages,
    ])})(/|$)`,
    message: `workbench-server tests must not depend on frontend UI shell packages or retired packages (${frontendLayerSpec})`,
  },
  {
    regex: `^(\\.\\./)+(?:packages/)?(${pkgGroup([
      "platform-auth",
      "platform-core",
      "foundation-ui",
      "agent-shell-ui",
      "platform-shell",
      "platform-web",
      "platform-admin",
      ...retiredPackages,
    ])})/`,
    message: `workbench-server tests must not depend on frontend UI shell packages or retired packages (${frontendLayerSpec})`,
  },
];

const serverApiRoutePatterns = [
  { regex: "^pg(/|$)", message: `api/routes must not depend on pg, see ${layerSpec}` },
  {
    regex: "^(\\.\\./)+infrastructure/postgres[^/]*(/|$)",
    message: `api/routes must not depend on infrastructure/postgres, see ${layerSpec}`,
  },
];

export default [
  {
    ignores: [
      "**/node_modules/**",
      "**/dist/**",
      // Third-party minified libraries.
      "**/*.min.js",
      // Default runtime resources are out of lint scope.
      "packages/workbench-server/data/**",
      // Java modules.
      "packages/data-engine-core/**",
      "packages/data-adapters/**",
      "packages/data-adapter-test-support/**",
      "apps/data-engine/**",
      // Standalone CommonJS operational tooling with its own offline selftest.
      "scripts/feishu-requirement-ledger/**",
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
      // Undefined identifiers and DOM/Node type names in TypeScript are checked by tsc/vue-tsc.
      "no-undef": "off",
    },
  },
  {
    // Every .mjs here runs on Node (build, packaging and development entries, their tests, and
    // the skill script sources): add only the Node globals.
    files: ["scripts/**/*.mjs", "apps/*/*.mjs", "apps/praxis/scripts/**/*.mjs", "packages/builtin-panels/index.mjs", "packages/skill-scripts/**/*.mjs", "packages/agent-runtime/src/**/*.mjs", "packages/contracts/scripts/**/*.mjs", "packages/apps-sdk/*.mjs", "packages/apps-sdk/scripts/**/*.mjs", "packages/apps-sdk/examples/**/*.mjs"],
    languageOptions: { globals: globals.node },
  },
  {
    // Fusion acceptance scripts run in a Node container with Playwright's browser globals.
    files: ["scripts/fusion/*.cjs"],
    languageOptions: { globals: { ...globals.node, ...globals.browser } },
    rules: { "no-empty": ["error", { allowEmptyCatch: true }] },
  },
  {
    // A built-in panel's module is the same author module a registered panel ships: it runs in the
    // browser, inside the panel frame.
    files: ["packages/builtin-panels/*/*/*.mjs"],
    languageOptions: { globals: { ...globals.browser, ...globals.es2021 } },
  },
  {
    // Vue single-file components; rules match the source repository (without the prettier
    // plugin, formatting is checked separately).
    files: ["**/*.vue"],
    languageOptions: {
      parser: vueParser,
      parserOptions: { parser: tsParser, ecmaVersion: 2022, sourceType: "module" },
      globals: { ...globals.browser, ...globals.es2021 },
    },
    plugins: { "@typescript-eslint": ts },
    rules: {
      // The base rule reads a function type's parameter name as an unused variable in a single-file component; the
      // TypeScript-aware rule (as for .ts) tells a type position from a value one.
      "no-unused-vars": "off",
      "@typescript-eslint/no-unused-vars": ["warn", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
      "vue/multi-word-component-names": "off",
      "vue/no-v-html": "off",
      "vue/require-default-prop": "off",
      // As in the source repository, prettier owns formatting; only the template formatting
      // rules are off for Vue files, without changing the existing TS checks.
      ...prettierConfig.rules,
    },
  },
  {
    // Browser code and shared contracts must also work on plain HTTP intranet deployments.
    files: [
      "packages/{contracts,apps-sdk,design-tokens,foundation-ui,agent-shell-ui,panel-runtime,platform-admin,platform-core,platform-shell,platform-web}/src/**/*.{ts,js,vue}",
    ],
    rules: {
      "no-restricted-properties": [
        "error",
        {
          property: "randomUUID",
          message: "Use randomId() from @ontomato/contracts/random-id; crypto.randomUUID is unavailable over HTTP.",
        },
      ],
    },
  },
  {
    files: ["packages/{agent-shell-ui,foundation-ui,panel-runtime,platform-core,platform-web}/src/**/*.{ts,vue}"],
    rules: {
      // DOM type names (such as RequestInit) are not runtime globals; undefined identifiers
      // are checked by vue-tsc.
      "no-undef": "off",
    },
  },
  {
    files: ["packages/agent-runtime/src/**/*.ts"],
    rules: {
      "no-restricted-imports": restrict([
        {
          regex: `^@ontomato/(?!(contracts|service-logging|model-directory)(/|$))|(^|/)(workbench-server|${pkgGroup([...frontendPackages, ...retiredPackages])}|data-engine-core|apps)(/|$)`,
          message: "agent-runtime may depend on contracts and lower-level libraries, never on a host implementation",
        },
      ]),
    },
  },
  // --- Layer 0: pure contracts and dependency-free libraries ---
  {
    files: ["packages/contracts/src/**/*.ts"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "contracts",
          allowed: ["contracts"],
          message: `Layer 0 contracts may depend only on shared contracts, never on server or browser packages (${frontendLayerSpec})`,
          extra: [
            {
              regex: "(^|/)(?:src|web)(?:/|$)",
              message: "contracts may depend only on the shared contracts, not on server or browser implementations",
            },
          ],
        })
      ),
    },
  },
  {
    files: ["packages/contracts/scripts/**/*.{ts,mjs}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "contracts/scripts",
          allowed: ["contracts"],
          message: `Layer 0 contracts scripts must not import upper layers such as apps-sdk or workbench-server (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/design-tokens/src/**/*.{ts,js,mjs}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "design-tokens",
          allowed: [],
          message: `Layer 0 design-tokens must not depend on other workspace packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    // The product Markdown is the one definition pages and exports read a text with, so both the browser and Node
    // load it: it depends on its parser only, never on Vue, a UI library or another package of the platform.
    files: ["packages/markdown/src/**/*.ts"],
    ignores: ["packages/markdown/src/**/__tests__/**"],
    rules: {
      "no-restricted-imports": restrict([
        {
          regex: "^(?!stream-markdown-parser$|\\.)",
          message: "@ontomato/markdown may depend only on its parser, stream-markdown-parser",
        },
        {
          regex: `^(\\.\\./)+(?:packages/)?(${pkgGroup(allWorkspacePackages)})/|^(\\.\\./)+apps/`,
          message: `Layer 0 markdown must not bypass package boundaries via relative imports (${frontendLayerSpec})`,
        },
      ]),
    },
  },
  {
    files: ["packages/markdown/src/**/__tests__/**/*.ts"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "markdown",
          allowed: [],
          message: `Layer 0 markdown must not depend on other workspace packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/model-directory/src/**/*.ts"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "model-directory",
          allowed: [],
          message: `Layer 0 model-directory must not depend on other workspace packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/service-logging/src/**/*.ts"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "service-logging",
          allowed: ["contracts"],
          message: `Layer 0 service-logging may depend only on @ontomato/contracts (${frontendLayerSpec})`,
        })
      ),
    },
  },
  // --- Layer 1A: frontend runtime core ---
  {
    files: ["packages/platform-auth/src/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "platform-auth",
          allowed: ["contracts"],
          message: `Layer 1A platform-auth may depend only on Layer 0 @ontomato/contracts (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/platform-core/src/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "platform-core",
          allowed: ["contracts", "design-tokens", "markdown", "platform-auth", "agent-shell-ui"],
          message: `Layer 1A platform-core may depend only on Layer 0, platform-auth, and agent-shell-ui; never on Layer 2+ or server/retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  // --- Layer 1B: pure UI foundation ---
  {
    // The foundation UI is the bottom layer every application and the SDK share (one implementation per
    // capability, exported by capability subpath): it depends only on Vue, Element Plus, ECharts, G6, markstream-vue,
    // CodeMirror and the product Markdown, never on a platform package or a host. It may name the wire contracts'
    // types, so a shape it draws has one definition, but carries no contract code: the TypeScript form of the rule tells
    // a type import from a value import. The chart file's filling and presentation rules are the exception: they are
    // the pure code the browser, the export and the server share (overall design 8.1, 8.4), and the browser's chart
    // component is their caller. Contracts stay a lower pure layer that never depends on the foundation UI, so this
    // import runs downward and forms no cycle.
    files: ["packages/foundation-ui/src/**/*.{ts,vue}"],
    ignores: ["packages/foundation-ui/src/**/__tests__/**"],
    rules: {
      "no-restricted-imports": "off",
      "@typescript-eslint/no-restricted-imports": restrict([
        {
          regex: "^(?!(vue|element-plus|echarts|@antv/g6|lucide-vue-next|markstream-vue|codemirror|@codemirror/[a-z-]+|@ontomato/design-tokens|@ontomato/markdown|@ontomato/contracts)(/|$)|\\.)",
          message: "foundation-ui may depend only on Vue, Element Plus, ECharts, G6, Lucide, markstream-vue, CodeMirror, design tokens, and the product Markdown; the packages that use it depend on it, not the other way round",
        },
        {
          // Only these subpaths are value code the browser shares with the export and the server.
          regex: "^@ontomato/contracts(?!(/application-icons|/chart-data|/chart-presentation|/chart-maps)(/|$))(/|$)",
          allowTypeImports: true,
          message: "foundation-ui may name contract types (import type) but carries no contract code; only application-icons, chart-data, chart-presentation and chart-maps are shared value code",
        },
        {
          regex: `^(\\.\\./)+(?:packages/)?(${pkgGroup(allWorkspacePackages.filter((name) => name !== "markdown"))})/|^(\\.\\./)+apps/`,
          message: `Layer 1B foundation-ui must not bypass package boundaries via relative imports (${frontendLayerSpec})`,
        },
      ]),
    },
  },
  {
    files: ["packages/foundation-ui/src/**/__tests__/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "foundation-ui",
          allowed: ["contracts", "design-tokens", "markdown"],
          forbiddenRelative: allWorkspacePackages.filter((name) => name !== "markdown"),
          message: `Layer 1B foundation-ui may depend only on Layer 0 contracts, design-tokens, and markdown (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    // The agent shell is a platform UI package: it depends only on contracts, the foundation UI and
    // third-party libraries, never on a host (workbench, Manager), a global store, router or i18n instance.
    files: ["packages/agent-shell-ui/src/**/*.{ts,vue}"],
    ignores: ["packages/agent-shell-ui/src/**/__tests__/**"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "agent-shell-ui",
          allowed: ["contracts", "foundation-ui"],
          message: "agent-shell-ui may depend only on contracts and the foundation UI; hosts pass labels, data ports and renderers",
          extra: [
            {
              regex: "^(pinia|vue-router|vue-i18n|element-plus)(/|$)",
              message: "agent-shell-ui may depend only on contracts and the foundation UI; hosts pass labels, data ports and renderers",
            },
          ],
        })
      ),
    },
  },
  {
    files: ["packages/agent-shell-ui/src/**/__tests__/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict([
        {
          regex: "^@ontomato/(?!(contracts|foundation-ui)(/|$))|^(pinia|vue-router|vue-i18n|element-plus)(/|$)",
          message: "agent-shell-ui may depend only on contracts and the foundation UI; hosts pass labels, data ports and renderers",
        },
        {
          regex: `^(\\.\\./)+(?:packages/)?(${pkgGroup([
            "platform-auth",
            "platform-core",
            "panel-runtime",
            "platform-shell",
            "platform-web",
            "platform-admin",
            "builtin-panels",
            "workbench-server",
            "agent-runtime",
            ...retiredPackages,
          ])})/|^(\\.\\./)+apps/`,
          message: `Layer 1B agent-shell-ui tests must not depend on upper platform layers, servers, or retired packages (${frontendLayerSpec})`,
        },
      ]),
    },
  },
  // --- Layer 2A: product panel rendering core ---
  {
    files: ["packages/panel-runtime/src/**/*.{ts,vue}"],
    ignores: ["packages/panel-runtime/src/**/__tests__/**"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "panel-runtime",
          allowed: ["contracts", "design-tokens", "markdown", "platform-auth", "platform-core", "foundation-ui", "agent-shell-ui"],
          message: `Layer 2A panel-runtime may depend only on Layer 0 and Layer 1 packages, never on apps-sdk, Layer 3-4, or server/retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/panel-runtime/src/**/__tests__/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "panel-runtime tests",
          allowed: ["contracts", "design-tokens", "markdown", "platform-auth", "platform-core", "foundation-ui", "agent-shell-ui", "builtin-panels", "sdk"],
          forbiddenRelative: ["apps-sdk", "platform-shell", "platform-web", "platform-admin", "workbench-server", "agent-runtime", ...retiredPackages],
          message: `Layer 2A panel-runtime tests must not depend on apps-sdk, Layer 3, platform-admin, or server/retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  // --- Layer 2B: SDK and component catalogue ---
  {
    files: ["packages/apps-sdk/**/*.{ts,vue,mjs}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "apps-sdk",
          allowed: [
            "contracts",
            "design-tokens",
            "markdown",
            "platform-auth",
            "platform-core",
            "foundation-ui",
            "agent-shell-ui",
            "panel-runtime",
            "sdk",
          ],
          forbiddenRelative: [
            "platform-shell",
            "platform-web",
            "builtin-panels",
            "platform-admin",
            "workbench-server",
            "agent-runtime",
            "skill-scripts",
            "service-logging",
            "model-directory",
            ...retiredPackages,
          ],
          message: `Layer 2B apps-sdk may depend only on Layer 0-2A packages, never on Layer 3-4, workbench-server, or retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  // --- Layer 3: platform shell and assembly ---
  {
    files: ["packages/platform-shell/src/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "platform-shell",
          allowed: [
            "contracts",
            "design-tokens",
            "markdown",
            "platform-auth",
            "platform-core",
            "foundation-ui",
            "agent-shell-ui",
            "panel-runtime",
            "apps-sdk",
          ],
          message: `Layer 3 platform-shell may depend only on Layer 0-2 packages, never on platform-web, Layer 4, or server/retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/platform-web/src/**/*.{ts,vue}"],
    ignores: ["packages/platform-web/src/**/__tests__/**"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "platform-web",
          allowed: [
            "contracts",
            "design-tokens",
            "markdown",
            "platform-auth",
            "platform-core",
            "foundation-ui",
            "agent-shell-ui",
            "panel-runtime",
            "apps-sdk",
            "platform-shell",
            "platform-admin",
          ],
          message: `Layer 3 platform-web may depend only on Layer 0-3 and retained platform-admin pages, never on builtin-panels, apps/, servers, or retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["packages/platform-web/src/**/__tests__/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "platform-web tests",
          allowed: [
            "contracts",
            "design-tokens",
            "markdown",
            "platform-auth",
            "platform-core",
            "foundation-ui",
            "agent-shell-ui",
            "panel-runtime",
            "apps-sdk",
            "platform-shell",
            "platform-web",
            "platform-admin",
            "builtin-panels",
            "sdk",
          ],
          forbiddenRelative: ["agent-runtime", "skill-scripts", "service-logging", "model-directory", ...retiredPackages],
          message: `Layer 3 platform-web tests must not depend on server packages or retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  // --- Layer 4A: product built-in panels ---
  {
    files: ["packages/builtin-panels/*/*/*.mjs"],
    ignores: ["packages/builtin-panels/**/*.node-test.mjs"],
    rules: {
      "no-restricted-imports": restrict([
        {
          regex: "^(?!(vue|@ontomato/sdk)(/|$)|\\./)",
          message: `Layer 4A builtin-panels scripts may import only vue and public @ontomato/sdk/* contracts (${frontendLayerSpec})`,
        },
      ]),
    },
  },
  {
    files: ["packages/builtin-panels/**/*.node-test.mjs"],
    rules: {
      "no-restricted-imports": restrict([
        {
          regex: "^@ontomato/(?!sdk(/|$))",
          message: `Layer 4A builtin-panels tests may import only Node built-ins and @ontomato/sdk (${frontendLayerSpec})`,
        },
        ...retiredPackagePatterns("builtin-panels tests"),
      ]),
    },
  },
  {
    files: ["packages/builtin-panels/index.mjs"],
    rules: {
      "no-restricted-imports": restrict([
        {
          regex: "^@ontomato/|^\\.\\./",
          message: `Layer 4A builtin-panels index helper must not depend on other workspace packages (${frontendLayerSpec})`,
        },
      ]),
    },
  },
  // --- Layer 4B: retained native pages and workbench web entrypoint ---
  {
    files: ["packages/platform-admin/src/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "platform-admin",
          allowed: [
            "contracts",
            "design-tokens",
            "markdown",
            "platform-auth",
            "platform-core",
            "foundation-ui",
            "agent-shell-ui",
            "panel-runtime",
            "apps-sdk",
            "platform-shell",
          ],
          message: `Layer 4B platform-admin may depend only on Layer 0-2 and platform-shell, never on platform-web, builtin-panels, or server/retired packages (${frontendLayerSpec})`,
        })
      ),
    },
  },
  {
    files: ["apps/workbench/web/src/**/*.{ts,vue}"],
    ignores: ["apps/workbench/web/src/**/__tests__/**"],
    rules: {
      "no-restricted-imports": restrict(
        workspaceBoundaryPatterns({
          source: "apps/workbench/web",
          allowed: [
            "contracts",
            "design-tokens",
            "markdown",
            "platform-auth",
            "platform-core",
            "foundation-ui",
            "agent-shell-ui",
            "panel-runtime",
            "apps-sdk",
            "platform-shell",
            "platform-web",
            "platform-admin",
          ],
          forbiddenRelative: allWorkspacePackages,
          forbidAppsRelative: false,
          message: `Layer 4B apps/workbench/web may depend only on frontend Layer 0-4B packages, never on builtin-panels, servers, or retired packages (${frontendLayerSpec})`,
          extra: [
            {
              regex: "^(\\.\\./)+packages/",
              message: `Layer 4B apps/workbench/web must import workspace packages by package name, never via relative packages/ paths (${frontendLayerSpec})`,
            },
          ],
        })
      ),
    },
  },
  {
    files: ["apps/workbench/web/src/**/__tests__/**/*.{ts,vue}"],
    rules: {
      "no-restricted-imports": restrict(retiredPackagePatterns("apps/workbench/web tests")),
    },
  },
  // --- Server: workbench-server external + internal layer guards ---
  {
    files: [`${server}/**/*.ts`],
    ignores: [`${server}/**/__tests__/**`],
    rules: {
      "no-restricted-imports": restrict(serverExternalBoundaryPatterns),
    },
  },
  {
    files: [`${server}/**/__tests__/**/*.ts`],
    rules: {
      "no-restricted-imports": restrict(serverTestBoundaryPatterns),
    },
  },
  ...[
    ["core", ["services", "platform", "api", "infrastructure"]],
    ["platform", ["services", "api"]],
    ["services", ["api"]],
    ["utils", ["services", "platform", "api", "core"]],
    ["i18n", ["services", "platform", "api", "core"]],
    ["logging", ["services", "platform", "api", "core"]],
    ["config", ["services", "platform", "api", "core"]],
    ["infrastructure", ["services", "platform", "api", "core"]],
    // Core path and identity modules at the bottommost layer.
    ["content", ["services", "platform", "api", "core", "infrastructure"]],
    ["identity", ["services", "platform", "api", "core", "infrastructure"]],
  ].flatMap(([source, targets]) => [
    {
      files: [`${server}/${source}/**/*.ts`],
      ignores: [`${server}/${source}/**/__tests__/**`],
      rules: {
        "no-restricted-imports": restrict([...serverExternalBoundaryPatterns, ...layerPatterns(source, targets)]),
      },
    },
    {
      files: [`${server}/${source}/**/__tests__/**/*.ts`],
      rules: {
        "no-restricted-imports": restrict([...serverTestBoundaryPatterns, ...layerPatterns(source, targets)]),
      },
    },
  ]),
  {
    files: [`${server}/api/routes/**/*.ts`],
    ignores: [`${server}/api/routes/**/__tests__/**`],
    rules: {
      "no-restricted-imports": restrict([...serverExternalBoundaryPatterns, ...serverApiRoutePatterns]),
    },
  },
  {
    files: [`${server}/api/routes/**/__tests__/**/*.ts`],
    rules: {
      "no-restricted-imports": restrict([...serverTestBoundaryPatterns, ...serverApiRoutePatterns]),
    },
  },

];
