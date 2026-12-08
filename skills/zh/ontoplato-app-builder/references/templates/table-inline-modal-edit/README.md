# 课程目录

全宽 `ObjectList` 在每行声明“编辑”和“归档”。编辑是本地界面跳转；归档是已声明的属主操作，人和助手使用同一个行入口和同一次确认。

模板假定有客户类型 `Course`、可编辑字段 `name`、`description`、`capacity`，以及对象目标动作 `course.update` 和 `course.archive`。用 `panel type Course` 核对你的声明，并相应调整字段指针和动作 ID。

`editing` 是带类型的弹窗目标，有值时弹窗打开。`editing` 和弹窗的 `tab` 都是公开状态，`deepLink: false`。两个页签是同一张表单的不同视图，切换时保持挂载。关闭弹窗会检查未保存的修改并卸载编辑器；在另一行重新打开时绑定该行的引用。

```sh
template="<this-skill>/references/templates/table-inline-modal-edit"
node <this-skill>/scripts/ontomato.mjs panel check "$template"
```

在应用构建器发布后，打开 `/applications/app-course-catalogue/courses`。
