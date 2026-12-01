# 应用与工作台

想打开和核对现有应用、查看仪表盘，或者为 Agent 找应用搭建流程和 SDK 文档时，读本页。

<a name="use-an-existing-application"></a>

## 使用已有应用与仪表盘

- **找应用**：打开 **应用广场** 搜索应用并进入，常用应用可以固定到 **个人工作台**，最近访问过的入口也会留在那里。
- **看看板**：从侧栏打开 **仪表盘** 查看常用业务指标。如果对看板上某个指标的口径有疑问，去 **本体管理器 → 能力层 → 指标视图** 查它的原始定义，详见[查询与指标](query-and-metrics.md)。
- **理解入口与面板的分工**：应用通过「入口」决定访问路径和谁能进来，入口挂载的「面板」负责具体界面内容；同一张面板可以被多个入口直接引用。

<a name="choose-the-authoring-reference"></a>

## 查找应用搭建与 SDK 参考

应用开发细节和组件清单由配套技能与当前安装版的 SDK 生成参考维护，本页不另写副本；动手前按下面分工直接查对应出处：

| 你要做什么 | 去哪里查 |
| --- | --- |
| 新建应用、迁移旧页面，或查看预览与发布流程 | [App Builder 技能](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/SKILL.md) |
| 挑选基础组件，或查某个组件支持哪些属性配置 | 按 [App Builder 指南](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/GUIDE.md) 里的说明，读取当前安装版 SDK 生成的组件参考 |
| 给面板上的投影绑定查询、指标或业务动作 | 用目标域作者身份按指南的[业务能力发现](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/GUIDE.md#discover-and-save-business-capabilities)查找可用能力 |

按指南里的[检查、预览和发布](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/GUIDE.md#check-preview-and-publish)把应用发出去后，别只用作者账号自己看——换一个真实目标读者的身份从 **应用广场** 打开入口，确认数据展示和权限边界都符合预期。
