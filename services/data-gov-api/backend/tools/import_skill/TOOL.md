# 导入 Skill

把用户上传的 Skill 压缩包（zip）或单个 `SKILL.md` 文件导入为标准 Skill 包，供后续对话选中。

## 何时使用

- 用户上传了一个 skill 压缩包/文件，要求"导入这个 skill"、"安装这个技能"。
- 用户上传了外部 skill 包，要求登记进当前项目的 Skill 列表。

## 输入

- `file_path`：**必须原样使用 `file_context` 里该附件真实返回的 `read_path`（或 `workspace_path`）**，例如 `/inputs/turn_attachments/<entry_id>/xxx.zip`、`/uploads/xxx.md`。不要自己按 `file_id`、`file_name` 或对象键拼接路径（如 `/uploads/file_<file_id>_<name>.md`）——拼出来的路径大概率不存在，会报 `No such file or directory`，白白浪费一轮。
- `file_name`：可选，文件名；缺省从 `file_path` 推断。

## 取 file_path 的正确方式

1. 先回读本轮会话的 `file_context`（附件清单/结构化上下文里带 `read_path` 字段的那份）。
2. 找到用户刚上传的那个文件，直接复制它的 `read_path` 或 `workspace_path` 作为 `file_path`。
3. 找不到对应附件时，先向用户说明「未在会话上下文中找到该文件」，不要猜测路径。

## 关键约束

- 导入前会做安全扫描（危险代码、符号链接、ZIP 炸弹防护）与 frontmatter 校验，不通过会报错。
- 导入是原子操作，失败会回滚。
- `file_path` 不存在时直接失败（`无法读取文件`），不要用别的拼法反复重试同一个不存在的路径。

## 输出

返回 `skill_id`、`path`、`source_scope`、`scan_status`。
