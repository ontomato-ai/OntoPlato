# 解析上传文件（含扫描件 OCR）

解析上传文档并返回正文：PDF / Word / PPT / Markdown / TXT。**扫描件、图片型 PDF 由平台内置离线 OCR 识别**，不要在脚本沙箱里安装 OCR 引擎。

## 何时使用

- 用户上传文档后要求「提取内容 / 看看里面写了什么 / 按这份资料做提取」。
- 附件是扫描件、拍照转的 PDF、图片型 PDF：直接用它取文，不要试图用脚本沙箱读 PDF 文本层或安装 OCR。
- 需要先确认文档有多少页、多少章、是否扫描件，再决定怎么处理。

## 不要怎么做

- **不要在脚本沙箱里安装 OCR 引擎**（`pip install pytesseract/rapidocr`、`apt-get install tesseract`）：沙箱不是后端运行环境，装不上也没有权限；平台已经有内置 OCR。
- 不要假设「PDF 没有文本层 = 无法读取」：文本层为空正是 OCR 的触发条件，交给本工具即可。
- 不要先渲染成图片再让模型「看图」：纯文本模型看不了图片，OCR 应在平台侧完成。

## 参数

- 文件标识：`file_id`、`attachment_id`、`file_path`（工作区或存储路径）、`file_name` 至少给一个；同一轮附件优先用 `file_id`/`attachment_id`。
- `offset` / `max_chars`：正文分页读取。默认返回前 20000 字；`truncated=true` 时用返回的 `next_offset` 继续读，直到 `truncated=false`。

## 输出

- `text`：本次返回的正文片段；`char_count` 是全文总字数。
- `ocr_used`：本次是否走了内置 OCR（扫描件应为 `true`）。
- `page_count` / `chapter_count` / `chunk_count` / `chapters`：结构事实（PDF 才有页数；未知时为 `null`，不要当成 0）。
- `truncated` / `next_offset`：是否还有未读正文。
- 解析失败时返回 `error` 与 `error_code`，按错误信息向用户说明，不要改用沙箱硬试。

本工具只读：不登记、不写知识库、不改变任何业务状态。需要把资料登记成知识资产或数据源时，走各自的入口能力。
