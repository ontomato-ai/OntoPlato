# 维护课程

- 编辑课程：用 `present` 传入其带类型的 `editing` 引用和相应的 `tab`（`details` 或 `capacity`）。
- 对 `form` 调用 `fill_form`。被要求保存时，对它声明的保存调用 `page_action`。
- 归档课程：使用表格声明的归档操作，并传入该行的主键。默认在对话中确认。
