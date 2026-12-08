# 浏览与新建记录

- 用目录声明的列表找到记录，再用 `present` 带上它的 `selected` 参数打开详情入口。
- 新建记录：对本入口 `present` 并带 `creating: true`，再对 `createForm` 调用 `fill_form`。
- 改动保持可见，供人核对。被要求保存时，用 `page_action` 发起声明的保存。
