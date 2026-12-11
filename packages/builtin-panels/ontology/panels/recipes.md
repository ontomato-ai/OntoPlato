# 面板目录：这一页怎么用，智能体怎么做

这一页是本域可用面板的整宽目录，同时列出定义已损坏、需要诊断或清理的不可用面板。
所有读取均通过 `platform:ProductPanel` 属主声明的标准读取完成；点击任意面板行（含不可用面板）都会跳往整宽详情入口 `/ontology/panels/detail?selected=<id>`。

## 页面现在显示什么

- **面板目录**（`catalogue`，`ObjectList`，整宽表格）：绑定 `platform:ProductPanel.query`。
  - 搜索词写进 `search`，范围 `scope` 取 `all`（全部可用）、`mine`（我的）、`shared`（共享给我），
    排序 `sort` 取 `updated`（最近更新）或 `name`（名称），模板筛选 `templateFilter` 取 `true`（仅模板）、`false`（非模板）或 `null`（全部）。
  - 支持每页 20/50/100 条服务端分页；页码不写入 URL。点击任意行（`@choose`）进入 `/ontology/panels/detail?selected=<id>`。
- **不可用面板清单**（`unavailableList`，`ObjectList`）：绑定 `platform:ProductPanel.unavailable`，仅在存在损坏面板时显示。
  - 点击任意不可用面板条目会跳往 `/ontology/panels/detail?selected=<id>`，在详情页查看损坏原因并在有权限时确认删除。
- 本目录页不提供手工新建面板弹窗；新面板由应用构建（`/app-builder`）或平台技能创建，基于已有面板的「复制 / 另存为模板 / 从模板创建」仍在详情页提供。

## 公开状态与地址

- 同步到 URL 的扁平具名参数（`deepLink: true`）：`search`、`scope`、`sort`、`templateFilter`。
- 返回目录时由平台保活并自动刷新列表；无需在面板内自写保活逻辑。

## 人与智能体怎么操作

- **筛选与查找**：用 `present` 设置 `/ontology/panels` 的 `search`、`scope`、`sort`、`templateFilter`。
- **打开面板详情或诊断不可用面板**：用 `present` 直接打开 `/ontology/panels/detail?selected=<panelId>`。
