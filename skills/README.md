# OntoPlato Agent Skills

This directory is the single canonical source of OntoPlato's 22 official Agent Skills, maintained with strict Chinese (`skills/zh/`) and English (`skills/en/`) parity. Both the platform runtime (`workbench-server`) and external Agent Skills clients consume this same tree.

## Installing Skills

Install directly via [`skills`](https://github.com/vercel-labs/skills) (replace `en` with `zh` for Chinese):

```bash
# Install all English skills
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en

# Install all Chinese skills
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/zh

# Install a single skill (example: ontoplato-query)
npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en --skill ontoplato-query
```

### Exporting from Ontology Manager

Inside a running OntoPlato deployment, open **Ontology Manager → Skills** (`/ontology/skills`) to export any built-in skill as a ready-to-use `.zip` package.

> Note: `ontoplato-report` ships its Markdown report workflow in git; its heavy PPTX rendering binaries (`scripts/render.cjs`, `vendor/`, `licenses/`) are built into the container image and included automatically when exported from Ontology Manager.

### Staying in Step with Your Instance

Installed skills follow the OntoPlato instance they connect to, so updating the server is enough. Each time a skill script connects with credentials (`ONTOMATO_API_KEY`, `ONTOMATO_TK`, or `application.yml`), it compares every built-in skill installed beside it with the instance's copy (`GET /api/platform-skills`) and replaces each one that differs as a whole package, keeping that skill's own `application.yml`. Skills that are not installed are not added. When the skill running the command was replaced, the command stops and asks the Agent to read its `SKILL.md` again and rerun. Platform-hosted runs, skills inside a source checkout of this repository, and instances without that endpoint are left alone. Keep each skill in a directory named after its ID (for example `ontoplato-query`) so it can be matched.

## Skill Catalog (22 Official Skills)

| Skill ID | Chinese Title | English Title | Layer / Purpose | Host Callbacks / Scope (`ontoplato.json`) |
| --- | --- | --- | --- | --- |
| `ontoplato-query` | 本体查询 | OntoPlato Query | Query ontology schema, DSL, values, knowledge, and published metrics | `callbacks: ["retrieval"]`, `selectionScope: "all"` |
| `ontoplato-analyst` | 数据分析 | OntoPlato Analyst | Delegate data retrieval, reuse metrics, and present evidence-backed answers | — |
| `ontoplato-data-retrieval` | 数据提取 | OntoPlato Data Retrieval | Deliver verified `.dataset.json` files from DSL or Python packages | `callbacks: ["retrieval-session"]` (the retriever's own session; runs that cannot provide it do not load the skill), `selectionScope: "system-only"` |
| `ontoplato-chart` | 图表制作 | OntoPlato Chart | Generate `.chart.json` charts, WGS-84 point maps, and China province choropleths | — |
| `ontoplato-report` | 分析报告 | OntoPlato Report | Produce evidence-based Markdown reports and on-demand PPTX decks | — |
| `ontoplato-knowledge-submit` | 知识提交 | OntoPlato Knowledge Submit | Submit user-confirmed business scope as pending business knowledge | `callbacks: ["knowledge-submit"]`, `selectionScope: "all"` |
| `ontoplato-knowledge-governance` | 知识治理 | OntoPlato Knowledge Governance | Audit ontology/knowledge, extract source-backed knowledge, and track work records | `callbacks: ["governance"]`, `selectionScope: "all"` |
| `ontoplato-model-builder` | 本体建模 | OntoPlato Model Builder | Connect data sources, build/update ontomap definitions, and import business/vector data | — |
| `ontoplato-book-modeling` | 文献建模 | OntoPlato Book Modeling | Build sourced book/document ontologies (Excel, Markdown guide, import package) | — |
| `ontoplato-capability-builder` | 动作与指标开发 | OntoPlato Capability Builder | Author, trial, explain, publish, and quality-check Action, MetricView, and Function packages | `callbacks: []`, `selectionScope: "system-only"` |
| `ontoplato-workflow-admin` | 流程编排 | OntoPlato Workflow Admin | Orchestrate and activate Workflow v2 graphs, Cases, Praxis multiSource ledgers, and Triggers | — |
| `ontoplato-workflow-operator` | 业务办理 | OntoPlato Workflow Operator | Discover and execute assigned workflow steps/Actions or temporary workflows | — |
| `ontoplato-permission` | 权限配置 | OntoPlato Permission | Configure users, organizations, roles, row/column policies, API keys, and directory sync | — |
| `ontoplato-domain-config` | 域配置迁移 | OntoPlato Domain Config | Export, copy, publish, and restore the 20 domain configuration tables across domains | — |
| `ontoplato-app-builder` | 应用构建 | OntoPlato App Builder | Decompose requirements across layers, coordinate atomic skills, and assemble/preview/publish applications | `callbacks: []`, `selectionScope: "system-only"` |
| `ontoplato-panel-builder` | 面板构建 | OntoPlato Panel Builder | Select SDK base components, author custom domain components, projections, and panels, and run `panel check` | `callbacks: []`, `selectionScope: "system-only"` |
| `ontoplato-page-operator` | 页面操作 | OntoPlato Page Operator | Discover live pages, read projections, fill forms, and run declared page operations | `callbacks: ["page-control"]`, `selectionScope: "all"` |
| `ontoplato-agent-builder` | 智能体配置 | OntoPlato Agent Builder | Create and edit agent definitions via live page tools or direct CLI | — |
| `ontoplato-dashboard` | 仪表盘管理 | OntoPlato Dashboard | Headless CLI for reading, linking, creating, and updating saved dashboards | — |
| `ontoplato-ops-diagnosis` | 质量诊断 | OntoPlato Quality Diagnosis | Diagnose service or Q&A faults using authorized read-only evidence | `callbacks: ["diagnosis-evidence"]`, `selectionScope: "system-only"` |
| `ontoplato-adapter-builder` | 适配器开发 | OntoPlato Adapter Builder | Develop and test standalone data-adapter plugins against the DataAdapter contract | — |
| `ontoplato-demo` | 示例演练 | OntoPlato Demo | Generate and populate domain demonstration datasets and scenarios | — |

## Maintenance and Parity Checks

All bundled scripts (`scripts/*.mjs`), mirrored language-neutral assets (`ontoplato.json`, `application.yml`, template assets), and contract references are built from `packages/skill-scripts/`:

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
