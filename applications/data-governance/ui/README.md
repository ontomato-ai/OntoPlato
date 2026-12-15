# 治理应用界面源码（三栏 + 同步页）

自 2026-12-08 起，本目录是 DataGov 三栏界面的**唯一事实源**。原 `data-gov` 仓的 `frontend/` 不再接收融合改动，只作为历史产品源码保留。

## 为什么放在应用目录

界面属于「治理应用」这个平台应用的资产，和面板、投影一起随应用演进；构建、发布、回滚都与平台版本对齐，不再单独维护一条前端发布线。

## 构建

```bash
cd applications/data-governance/ui
VITE_DATAGOV_SHELL=ontoplato \
VITE_DATAGOV_BASE_PATH=/apps/app-datagov-workbench/ \
npm run build           # 输出 dist/
```

- Node 需 20 以上（Vite 5.4 在 Node 16 上会因 `crypto.getRandomValues` 缺失直接失败）。
- 构建产物 `dist/` 与 `node_modules/` 不入库。
- 底座前缀必须与面板里 iframe 的地址一致；改前缀要同步改面板注册内容。

## 运行时约定

- 三栏界面不持有平台令牌；平台数据全部经面板中继（`datagov:sync-read`、`datagov:knowledge-draft`、`datagov:chat-open`）。
- 同步页在融合构建下为只读，写入口由平台读法与权限决定。
- 主色映射在 `ontoplatoAccent.mjs` 中完成，只改显式声明的主色，不动状态色和图谱分类色。

## 与旧仓的关系

迁移阶段允许从 `data-gov-fusion` 仓对照历史实现，但**新改动只提交到本目录**。迁移完成后旧仓的 fusion 分支作废。
