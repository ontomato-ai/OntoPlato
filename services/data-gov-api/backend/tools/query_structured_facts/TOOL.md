# 查询结构化文件事实

对**机器结构化文件**（SLCL/XML 物理模型、后续可扩展到 JSON/Excel）做确定性事实查询：按屏柜、装置、端子、连接直接定位，不切分片、不走向量检索、不调用模型。

## 何时使用

- 资料是 XML/JSON/Excel 这类字段和层级明确的机器文件，而不是叙述文本；
- 问题需要精确答案："AA1P 屏柜里有哪些装置""某端子的对侧是什么""某区域有多少屏柜"；
- 想让 Agent 先判断"这份资料是否该走结构化解析"，而不是默认向量检索。

## 参数

- `source_id`：知识来源 ID（必填）；
- `fact_type`：`region` / `cubicle` / `unit` / `board` / `terminal` / `terminal_block` / `cterminal` / `connection` / `all`，默认 `all`；
- `query`：名称/描述/路径/对侧端子的模糊匹配（可选）；
- `limit`：返回事实数上限（1–50，默认 20）；
- `include_connections`：是否同时返回连接事实。

## 输出口径

- `summary`：解析器给出的确定性计数（屏柜/装置/端子/连接等）；
- `items`：按 `fact_type` 返回的事实，含 `path`、`region_name`/`cubicle_name`/`unit_name` 等祖先；
- `connections`：`source -> target` 的连接（端子对侧/电缆关系）；
- `parser=slcl_structured_xml`：说明这是解析器结果，不是 LLM 抽取。

## 边界

- 只支持已能识别的结构化格式；不认识的文件会显式报错，不要把它当通用文本检索工具。
- 解析结果来自源文件本身；如果源文件更新，下一次调用会重新解析（按路径+mtime 缓存）。
- 结构化事实与知识提取产物是两条线：前者用于精确查询，后者用于业务知识/本体；不要把解析事实直接当成已确认知识写入。
