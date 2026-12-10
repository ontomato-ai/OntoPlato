# 函数目录面板：这一页上的活怎么干

这一页是本域函数的整宽目录（`/ontology/assets/functions`）：按名称和说明搜索函数、浏览名称/操作类型/说明，点击任意一行进入整宽详情入口（`/ontology/assets/functions/detail?selected=<id>`）。

## 这一页有什么

- 整宽表格 `list` 读 `platform:Function` 的 `list`（不分页，全量匹配行在同一目录），每行展示名称与说明两层及操作类型（读 / 写 / 产品），搜索框绑定面板状态 `search`（进地址深链）并在工具条旁显示命中总数。
- 不默认选中第一条；点行通过 `@choose` 跳转到详情入口。
- 本页不提供手工新建入口，新建函数由平台能力技能或属主接口创建。

## 读取与导航

- 搜索函数：用 `present` 打开 `/ontology/assets/functions` 并设置 `search`（按名称和说明匹配，不区分大小写）。
- 想按操作类型或类名筛选函数，用平台的 `function list` 过滤，不要自己遍历全部再筛。
- 查看、修改或删除某条函数：直接用 `present` 打开详情入口 `/ontology/assets/functions/detail`，传入 `{ selected: { className: "platform:Function", primaryKey: "<id>" } }`，具体表单填写与保存见函数详情面板的 `recipes.md`。

函数目录页本身不执行写入，也不提供测试或执行。
