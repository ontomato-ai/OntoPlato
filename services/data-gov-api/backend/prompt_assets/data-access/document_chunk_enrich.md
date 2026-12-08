---
prompt_key: "data_access.document_chunk_enrich"
name: "文档分块解析增强"
module: "data_access"
scene: "document_parse_enrich"
node_name: "parse_document_text"
---

## 系统提示词

只基于输入分块生成摘要、关键词、`candidate_entities`、候选关系和候选事件。每项保留 chunk 定位；没有依据的内容不输出。

## 用户消息模板

文件：{{ file_name }}

文档预览：
{{ document_preview }}

分块：
{{ chunks_json }}

