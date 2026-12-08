# 学员名册

紧凑列表旁同时显示一条记录的详情和编辑区时用这个版式。窄容器直接显示选中学员的详情；返回时回到仍挂载的列表，搜索和分页保持不变。

模板假定有客户类型 `Student`、对象目标保存动作 `student.update`，以及声明了 `affects: ["Student"]` 的无目标动作 `student.create`。发布前用 `panel type Student` 核对真实 ID 和表单字段；更新和新建动作必须接收读者可编辑的字段。

`ObjectList` 发出 `choose`，但不写 `selected`。面板在更改已确定的选中项或打开新建前先确认；编辑表单以已确定的选中项为目标。取消、Escape 和返回共用宿主的未保存确认。地址给出的记录不可读或不存在时，由页头显示。`listed` 只在打开时没有选中项的情况下读取一次，用于默认选中。

```sh
template="<this-skill>/references/templates/list-detail-edit"
node <this-skill>/scripts/ontomato.mjs panel check "$template"
```

在应用构建器发布后，打开 `/applications/app-student-directory/students`。
