# 仓库结构与准入约束（融合期）

日期：2026-12-08。本文约束「DataGov 融合」带来的新增内容在 OntoPlato 仓库中的位置与边界，目标是让目录长期保持干净、可审查。与 `AGENTS.md` 的目录表冲突时，以 `AGENTS.md` 为准并同步修正本文。

## 1. 三个桶：新增内容只能落在一处

任何新增代码先回答三个问题：

1. 它是**平台能力**（对浏览器暴露、需要平台鉴权、属于平台域）→ 放 `packages/`。
2. 它是**某个应用自己的界面或面板**→ 放 `applications/<application-id>/`。
3. 它是**被平台复用但不属于平台域能力的外部服务**（长任务、目标写入、独立运行时）→ 放 `services/<service-name>/`。

三个问题都答不出来的内容**不得进仓**。临时脚本放 `scripts/` 并在文件头标注 `transitional`，迁移完成后删除。

## 2. 目录形状

```text
applications/<application-id>/
  application.json          必需：应用声明
  panels/<panel-id>/        面板（html/css/module/manifest）
  projections/              投影定义
  ui/                       可选：该应用的界面源码（唯一事实源）
    package.json  README.md  vite.config.js  src/  public/
services/<service-name>/
  README.md                 必需：为何独立、边界、如何部署、退役条件
  backend/  frontend/       该服务自己的构建单元
scripts/fusion/             融合期运行时与验收脚本（标注 transitional）
```

`services/README.md` 是服务索引：新增服务必须登记名称、负责人、边界、退役条件；未登记即视为违规。

## 3. 边界规则

- `packages/` **不得**依赖 `services/` 源码；只允许通过契约、HTTP 或 Unix socket 交互。
- `services/` **不得** import 平台包；它只认冻结计划与回执契约。
- `applications/*/ui` **不得**直接持有平台令牌；平台数据经面板中继，令牌留在平台页面。
- 对浏览器暴露的路由只允许出现在 `packages/workbench-server`。

## 4. 禁止入库的内容

- 构建产物与依赖：`dist/`、`node_modules/`、`.vite/`、`__pycache__/`、`.pytest_cache/`。
- 运行产物：截图、日志、导出包、测试报告。
- 一次性探针与迁移脚本未标注 `transitional` 的。
- 内网地址、真实凭据、客户名称（本仓为公开仓库，见 `AGENTS.md` 的 Public Repository Hygiene）。
- 与某个部署环境强绑定的配置（域名、IP、令牌、库名）。

## 5. 约束如何被执行

`scripts/repo-layout.node-test.mjs` 随 `pnpm test:scripts` 运行，检查：

1. 顶层目录在允许集合内，新增顶层目录必须先更新 `AGENTS.md` 与本文件。
2. 每个 `applications/*` 有 `application.json`；有 `ui/` 的必须有 `package.json` 与 `README.md`。
3. 每个 `services/*` 有 `README.md`，且在 `services/README.md` 索引中登记。
4. 仓库（除 `node_modules`、`.git`、产物目录外）不含被禁止的产物目录名。
5. `applications/`、`services/`、`scripts/fusion/` 下不出现 RFC1918 内网地址。

违反时测试失败，修复方式是改结构或缺内容，**不允许**通过放宽断言绕过。

## 6. 融合期的临时例外

| 内容 | 例外理由 | 退出条件 |
| --- | --- | --- |
| `applications/data-governance/ui/` | DataGov 三栏界面的迁移目的地；迁移期保留其构建依赖 | DataGov 旧仓 fusion 分支作废、旧后端退场后仍保留（界面长期归此应用） |
| `services/sync-engine/` | 复用现有同步引擎，不重写 | 目标适配器由平台或引擎长期维护；若并入平台能力则移入 `packages/` |
| `scripts/fusion/` | 迁移期验收与运行时桥 | P4 清理阶段删除一次性脚本，保留验收脚本 |

## 7. 新增内容的准入清单

提交前逐条对照：

- [ ] 归属三问有明确答案，且落在对应目录。
- [ ] `applications/*/ui` 或 `services/*` 带 README，说明来源与退出条件。
- [ ] 没有 `dist/`、`node_modules/`、截图、日志进入提交。
- [ ] 没有内网地址、真实凭据、客户信息。
- [ ] 对浏览器暴露的路由在 `packages/workbench-server`，并有鉴权与拒绝路径的测试。
- [ ] `pnpm test:scripts` 通过（含本约束脚本）。
