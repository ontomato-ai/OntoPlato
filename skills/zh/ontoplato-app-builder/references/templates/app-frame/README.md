# 教务规划外框

外框把 `term` 作为写入地址的状态持有。子入口通过 `frameState` 引用的外框状态，必须在外框清单中同时声明 `"external": true`。每个入口用 `"inputs": { "term": { "frameState": "term" } }` 把它传给内容面板；内容面板把 `term` 声明为对外状态，因此 `/applications/app-academic-planner/courses?frame.term=2027-spring` 这样的地址在整页和对话旁都能用。

宿主提供按权限显示的菜单，不列出隐藏入口和读者进不了的入口。把每个 `ObjectCount` 放进紧凑容器，挂在所渲染菜单项的尾部插槽里。计数由投影读取，窄菜单里的文字使用同一个已发布的总数。只读取它的输出，不会为未列出的菜单项发起请求。

示例假定有客户类型 `Course` 和 `Enrollment`：学期代码能用其声明的 `query.search` 搜到，查询结果带属主总数。属主若提供专门的学期读参数，就改用它，并在列表和对应计数上以相同方式绑定。示例学期为 2026 秋季和 2027 春季。

检查应用根目录，然后在应用构建器中预览并发布已提交的源码。

```sh
template="<this-skill>/references/templates/app-frame"
node <this-skill>/scripts/ontomato.mjs panel check "$template"
```
