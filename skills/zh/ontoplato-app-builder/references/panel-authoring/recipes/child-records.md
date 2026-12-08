# 选中子记录并从父对象读取

子记录选中用 [child-object 字段与值的形状](../RUNTIME.md#child-objects)，同时另设一个父对象状态供父对象的读法使用。给读取用的投影声明一个父对象输入，把它作为读法的 `source: { "object": { "input": "<端口>" } }`，在放置中把该输入接到父对象状态，所需的子记录/来源参数写在 `data.<name>.params` 中（见 [FIELDS.md](../FIELDS.md)）。要把 `ObjectList` 的 `selected` 输出写到 `child-object` 状态，父类型须在 `childCollections` 中声明该集合，且属主的读法须描述子记录行。列指向属主的 `kind: "child-reference"` 字段或此类引用的数组。`@navigate-child` 发出解析后的 `{ parent, collection, primaryKey }` 引用与列键；用 `instance.state.setState` 同时更新对应的子记录选中（或代码片段）及其页签。
