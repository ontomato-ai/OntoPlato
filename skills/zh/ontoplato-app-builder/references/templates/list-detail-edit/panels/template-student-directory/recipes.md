# 维护学员记录

- 查看学员：用 `present` 传入其带类型的 `selected` 引用和 `mode: "view"`。
- 编辑该学员：用 `present` 传入同一个 `selected` 和 `mode: "edit"`，再对 `editForm` 调用 `fill_form`。
- 新增学员：用 `present` 传入 `mode: "create"`，再对 `createForm` 调用 `fill_form`。
- 改动保持可见，供人核对。被要求保存时，对已挂载表单声明的保存调用 `page_action`。
