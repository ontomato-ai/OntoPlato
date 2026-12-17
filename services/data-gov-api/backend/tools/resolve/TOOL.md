# 解析资源

用于把平台内部资源 URI 解析为受治理的资源摘要，帮助 Agent 确认一个引用指向什么对象。

支持的 URI：
- `datasource://<id>`：数据源摘要。
- `artifact://<bundle_id>`：产物包摘要。
- `knowledge://object/<id>`、`knowledge://term/<id>`、`knowledge://rule/<id>`、`knowledge://relation/<id>`、`knowledge://flow/<id>`、`knowledge://source/<id>`：知识资产摘要。
- `model://<id>` 或 `ontology://<id>`：本体模型摘要。
- `file://<file_id>`：文件元数据摘要。
- `conversation://<conversation_id>`：会话摘要。

使用原则：
- 只用于解析引用和确认上下文，不读取大正文，不替代业务 evidence 工具。
- 解析结果受项目隔离限制；不存在或无权访问时会返回未找到。
- 输出是安全摘要，不包含连接密码、文件正文或大块知识内容。
