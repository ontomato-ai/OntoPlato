# 检查、预览与发布应用

## 预览并发布本地应用源码目录

适用于包含 `application.json`、`panels/` 及可选 `projections/` 的目录。先按[连接与工作区](../../../GUIDE.md#连接与工作区)将 CLI 连接到与浏览器相同的部署和域（需要应用构建器访问权限与发布权限）：

1. 在**应用构建器**中点击**新建应用**并打开草稿，记下草稿地址中分配的 `app-…` ID，将应用路径与入口路径统一放在 `/applications/<app-id>/` 下。`entry` 仅写 `{ "path": "/applications/<app-id>", "renderer": "panels" }`（不要写 `entry.home`，由平台派生），`icon` 从 `sdk icons` 选择，入口（含首次发布的 `initialOpenEntryIds`）按[应用源码结构](../../../GUIDE.md#应用源码结构)声明。
2. 在终端对照目标部署检查完整本地源码：

   ```sh
   node <this-skill>/scripts/ontomato.mjs panel check "$APP_DIR"
   ```

   将 `APP_DIR` 设为包含 `application.json` 的目录。组件单页文档、`components.json` 与 `panel check` 共用同一套驼峰 `config` 键；若报未公开键，按报错提示的允许键修正。
3. 在对应草稿的应用构建器对话中提供本地文件及相对路径，让助手复制到挂载的 `work/` 并运行 `panel check`。运行时会在该轮结束后自动生成一条源码提交，可在**文件**中查看复制结果、在**历史**中确认提交（注：CLI 的 `workspace create`/`workspace import` 操作个人工作区，应用构建器草稿存放在应用工作区）。
4. 打开工作区面板点击**预览**检查各入口；确认无误后在用户确认下对已检查的提交点击**发布**。若对已发布应用报告存在漂移（drift），按[检查、预览与发布](../../../GUIDE.md#检查预览与发布)执行**同步**后再发布。
5. 从应用构建器或按部署上解析出的入口路径 / `application.json` 的 `entry.path` 打开已发布应用，确认入口按预期准入。

## 登记旧单面板源码根目录

适用于旧的 `panel.json` + `panel.html` + `registration.json` 根目录（`panel.json` 省略 `name`、`description`、`visibility`，由登记材料提供）：

- **每份登记材料仅限一个面板**：旧 `panel register` 每份登记材料只接受一个面板；多面板应用请改用 `application.json` 目录树（`panels/<id>/`）。
- **依赖自底向上登记**：若面板嵌套了另一张子面板（`target.panelId`），先登记子面板，否则单面板 `panel check` 报未找到。
- **更新既有对象须带当前 `revision`**：`mode: "update"` 更新已有面板或投影前，先通过 `panel get <id>` 或 `panel projection <id>` 获取当前正整数 `revision` 写入 `registration.json`（缺失或过期会报错或 409 冲突）。
- **应用入口字段**：`mode: "create"` 需提供 `entry`、`panelUses`、`declaration` 与 `initialOpenEntryIds`；`mode: "update"` 仅接受 `entry`、`panelUses` 及可选 `framePanelId`、`theme`、`delivery` 和部分 `declaration`（`names`、`descriptions`、`icon`、`allowStandalone`，不含 `initialOpenEntryIds` 与 `groups`）。

```sh
node <this-skill>/scripts/ontomato.mjs panel check "$PANEL_DIR" --material "$MATERIAL"
node <this-skill>/scripts/ontomato.mjs panel register "$PANEL_DIR" --material "$MATERIAL"
node <this-skill>/scripts/ontomato.mjs panel applications
```

个人工作区中的单面板候选也可预览：执行 `workspace create` / `workspace import` 后，`panel preview <working|commit> --workspace <id>` 返回其预览 JSON。候选需要运行就绪的 `panel.json`，其 manifest 只引用已存在且已授权的面板与投影。完整应用目录树在应用构建器的**预览**页签中渲染。
