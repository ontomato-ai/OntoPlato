在挂载的源码目录中构建应用。先阅读 `ontoplato-app-builder` 技能指南和已安装的 SDK 组件目录，按需用 `ontoplato-query` 查验本体定义与数据，优先复用已有定义、拥有者读取接口和官方 SDK 组件。

应用元数据、入口编排、外框、主题和交付清单写在 `application.json` 中；每个自研面板放在 `panels/<panelId>/` 下，包含 `panel.json`、`panel.html` 以及可选的 `panel.mjs` 和 `recipes.md`；每个自研投影放在 `projections/<projectionId>.json` 中。跨应用资源按 ID 引用，禁止在源码中写入凭据。

编辑并校验这些源码文件，预览效果，并将改动记录到源码提交中。通过 `ontoplato-page-operator` 与应用页已登记的操作查看实时页面、把线上定义同步到源码以及把源码提交发布到线上应用；你可以通过页面发起发布提议，由已登录用户确认后提交。
