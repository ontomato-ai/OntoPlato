# OntoPlato Agent Skills

This directory is the single canonical source of OntoPlato's official Agent Skills, maintained with strict Chinese (`skills/zh/`) and English (`skills/en/`) parity. Both the platform runtime (`workbench-server`) and external Agent Skills clients consume this same tree.

## Installing Skills

### Download from Your Running Instance (Recommended)

Sign in to your running OntoPlato instance, open **Ontology manager → Capabilities → Skill** (`/ontology/skills`), and click **Download external Agent skills** in the page header to download a single `.zip` archive (`ontoplato-skills-zh.zip` or `ontoplato-skills-en.zip`) containing all built-in `ontoplato-*` skills for that instance.

- **Exact version match & offline-ready**: packaged directly from the instance's own built-in skills, with no GitHub access required.
- **Language switch & prefilled connection config**: defaults to the current interface language (Chinese or English) and can be switched before downloading. The archive places a single shared `application.yml` at the bundle root—prefilled with this instance's URL and notes on version alignment and API key revocation—which every `ontoplato-*` skill inside that extracted skills directory reads automatically (lookup order: `cwd/application.yml` → `<skill-dir>/application.yml` → `<skills-root>/application.yml`).
- **Optional self-service API key**: interactive domain members can optionally check **Also generate an API key and write it into the configuration** (unchecked by default) to mint a personal API key under their own identity and embed it into that root `application.yml`.
- **Standard directory layout**: one top-level folder per skill (`ontoplato-<name>/SKILL.md`), matching the layout installed by `npx skills add`. Domain custom skills are excluded and exported individually.
- **Complete binaries included**: `ontoplato-report` ships its Markdown report workflow in git, while its heavy PPTX rendering binaries (`scripts/render.cjs`, `vendor/`, `licenses/`) are built into the container image and included automatically in downloads from the instance.

You can also export any individual built-in or domain custom skill as a `.zip` package from its card or detail page. Any signed-in member can also download the full built-in bundle via `GET /api/platform-skills/bundle?language=en` (or `language=zh`).

### Online Alternative (`npx skills add`)

In an online environment, you can install directly from GitHub via [`skills`](https://github.com/vercel-labs/skills). Note that this installs the latest version on the `main` branch, which may differ from your running instance until the first synced command runs:

```bash
# Install all English skills (from main)
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en

# Install all Chinese skills (from main)
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/zh

# Install a single skill (example: ontoplato-query, from main)
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en --skill ontoplato-query
```

### Staying in Step with Your Instance

Installed skills follow the OntoPlato instance they connect to, so updating the server is enough. Each time a skill script connects with credentials (`ONTOMATO_API_KEY`, `ONTOMATO_TK`, or `application.yml`), it compares every built-in skill installed beside it with the instance's copy (`GET /api/platform-skills`) and replaces each one that differs as a whole package, keeping that skill's own `application.yml`. Skills that are not installed are not added. When the skill running the command was replaced, the command stops and asks the Agent to read its `SKILL.md` again and rerun. Platform-hosted runs, skills inside a source checkout of this repository, and instances without that endpoint are left alone. Keep each skill in a directory named after its ID (for example `ontoplato-query`) so it can be matched.

## Skill Catalog

| Skill ID | Chinese Title | English Title | Layer / Purpose | Host Callbacks / Scope / Surface (`ontoplato.json`; `surface` defaults to `"intent"`) |
| --- | --- | --- | --- | --- |
| `ontoplato-query` | 本体查询 | OntoPlato Query | Query ontology schema, DSL, values, knowledge, and published metrics | `callbacks: ["retrieval"]`, `selectionScope: "all"`, `surface: "internal"` |
| `ontoplato-analyst` | 数据分析 | OntoPlato Analyst | Delegate data retrieval, reuse metrics, and present evidence-backed answers | — |
| `ontoplato-data-retrieval` | 数据提取 | OntoPlato Data Retrieval | Deliver verified `.dataset.json` files from DSL or Python packages | `callbacks: ["retrieval-session"]` (the retriever's own session; runs that cannot provide it do not load the skill), `selectionScope: "system-only"`, `surface: "internal"` |
| `ontoplato-chart` | 图表制作 | OntoPlato Chart | Generate `.chart.json` charts, WGS-84 point maps, and China province choropleths | — |
| `ontoplato-report` | 深度分析与报告 | Deep Analysis & Report | Multi-angle root-cause, comparison, and anomaly analysis in chat, or evidence-based Markdown reports with self-review and on-demand PPTX decks | — |
| `ontoplato-feedback` | 产品反馈 | Product Feedback | Draft and submit product issues, feature requests, or verified platform capability gaps after user confirmation | `surface: "internal"` |
| `ontoplato-product-guide` | 产品说明 | Product guide | Answer product capability, usage, deployment, configuration, and release-note questions from bundled docs | `surface: "internal"` |
| `ontoplato-knowledge-submit` | 知识提交 | OntoPlato Knowledge Submit | Submit user-confirmed business scope as pending business knowledge | `callbacks: ["knowledge-submit"]`, `selectionScope: "all"`, `surface: "internal"` |
| `ontoplato-knowledge-governance` | 知识治理 | OntoPlato Knowledge Governance | Audit ontology/knowledge, extract source-backed knowledge, and track work records | `callbacks: ["governance"]`, `selectionScope: "all"`, `surface: "internal"` |
| `ontoplato-model-builder` | 本体建模 | OntoPlato Model Builder | Connect data sources, build/update ontomap definitions, and import business/vector data | `surface: "internal"` |
| `ontoplato-book-modeling` | 文献建模 | OntoPlato Book Modeling | Build sourced book/document ontologies (Excel, Markdown guide, import package) | `surface: "internal"` |
| `ontoplato-capability-builder` | 动作与指标开发 | OntoPlato Capability Builder | Author, trial, explain, publish, and quality-check Action, MetricView, and Function packages | `callbacks: []`, `selectionScope: "all"` |
| `ontoplato-workflow-admin` | 流程编排 | OntoPlato Workflow Admin | Orchestrate and activate Workflow v2 graphs, Cases, Praxis multiSource ledgers, and Triggers | — |
| `ontoplato-workflow-operator` | 业务办理 | OntoPlato Workflow Operator | Discover and execute assigned workflow steps/Actions or temporary workflows | — |
| `ontoplato-permission` | 权限配置 | OntoPlato Permission | Configure users, organizations, roles, row/column policies, API keys, and directory sync | `surface: "internal"` |
| `ontoplato-domain-config` | 域配置迁移 | OntoPlato Domain Config | Export, copy, publish, and restore the 20 domain configuration tables across domains | `surface: "internal"` |
| `ontoplato-app-builder` | 应用构建 | OntoPlato App Builder | Decompose requirements across layers, coordinate atomic skills, and assemble/preview/publish applications | `callbacks: []`, `selectionScope: "system-only"` |
| `ontoplato-panel-builder` | 面板构建 | OntoPlato Panel Builder | Select SDK base components, author custom domain components, projections, and panels, and run `panel check` | `callbacks: []`, `selectionScope: "all"`, `surface: "internal"` |
| `ontoplato-page-operator` | 页面操作 | OntoPlato Page Operator | Discover live pages, read projections, fill forms, and run declared page operations | `callbacks: ["page-control"]`, `selectionScope: "all"`, `surface: "internal"` |
| `ontoplato-agent-builder` | 智能体配置 | OntoPlato Agent Builder | Create and edit agent definitions via live page tools or direct CLI | `surface: "internal"` |
| `ontoplato-dashboard` | 仪表盘管理 | OntoPlato Dashboard | Headless CLI for reading, linking, creating, and updating saved dashboards | `surface: "internal"` |
| `ontoplato-ops-diagnosis` | 质量诊断 | OntoPlato Quality Diagnosis | Diagnose service or Q&A faults using authorized read-only evidence | `callbacks: ["diagnosis-evidence"]`, `selectionScope: "all"`, `surface: "internal"` |
| `ontoplato-adapter-builder` | 适配器开发 | OntoPlato Adapter Builder | Develop and test standalone data-adapter plugins against the DataAdapter contract | `surface: "internal"` |
| `ontoplato-identity-plugin-builder` | 身份插件开发 | OntoPlato Identity Plugin Builder | Develop, test, build, and install identity plugins for external password sign-in, redirect SSO, and directory sync | `surface: "internal"` |
| `ontoplato-engine-adapter-builder` | 执行引擎适配器开发 | OntoPlato Engine Adapter Builder | Develop, test, pack, and install execution engine adapters that connect a new coding Agent engine, then select it in an agent | `surface: "internal"` |
| `ontoplato-demo` | 示例演练 | OntoPlato Demo | Generate and populate domain demonstration datasets and scenarios | `surface: "internal"` |

Omitted fields use the defaults `callbacks: []`, `selectionScope: "all"` and `surface: "intent"`. The default Assistant of a new domain mounts every built-in skill that its runs can serve, except `system-only` ones, and preloads only `ontoplato-analyst`. Its empty-conversation hints show up to six `intent` skills that are not preloaded (currently `ontoplato-report`, `ontoplato-chart`, `ontoplato-capability-builder`, `ontoplato-workflow-admin` and `ontoplato-workflow-operator`). `internal` skills stay mounted and remain available from the `/` menu and through natural-language routing. Neither the catalog nor the hints grant access: the owning service checks the current user's permissions on every call.

## Maintenance and Parity Checks

All bundled scripts (`scripts/*.mjs`), mirrored language-neutral assets (`ontoplato.json`, `application.yml`, template assets), contract references, and bundled product documentation (`ontoplato-product-guide/references/docs/`, generated from `docs/{zh,en}/`) are built from `packages/skill-scripts/`:

```bash
# Rebuild all git-tracked scripts and mirrored assets (skipping heavy report binaries)
node packages/skill-scripts/build.mjs --no-binaries

# Full build including ontoplato-report PPTX runtime binaries (gitignored)
node packages/skill-scripts/build.mjs

# Verify generated scripts and mirrored assets match source (used in CI)
node packages/skill-scripts/build.mjs --check

# Verify zh/en structural parity, frontmatter, ontoplato.json schemas, and translation manifest
node packages/skill-scripts/check-parity.mjs

# Refresh skills/en/.translation-manifest.json after updating zh and en Markdown files together
node packages/skill-scripts/check-parity.mjs --update-manifest
```
