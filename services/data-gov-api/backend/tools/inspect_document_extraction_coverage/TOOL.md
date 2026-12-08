# 查看文档抽取覆盖

读取文档抽取的**覆盖事实**：这份资料被切成多少个分片、哪些分片产出了业务知识、哪些分片一条知识都没产出、每条知识关联到哪些本体目标。**数字由项目数据库权威计算，不调用模型，也不改变任何状态。**

## 何时使用

- 判断「这轮文档深挖到底挖到了什么程度」：需要未引用分片清单与覆盖率，而不是凭感觉说"看得差不多了"。
- 准备补抽之前：先看未引用分片、候选未落位知识与定位不到分片的知识，用差集决定下一轮抽什么。
- 向用户解释"还差什么"：未引用分片比例、无分片定位的知识条数都是可展示的事实。

不要用它代替阅读原文：它只给统计与清单，**分片正文要用原文回读能力按引用读取**。

## 两种模式

- 省略 `source_id`：项目内**文档级总览**，每份资料一行（分片数、被引用分片数、未引用分片数、知识条数、关联本体的知识条数）。
- 给定 `source_id`：该资料的**分片级明细**，含逐分片产出的知识与本体目标、未引用分片清单、定位不到分片的知识；用 `chunk_offset` + `chunk_limit` 分页。

## 输出口径（必须照抄给用户的数字）

- `chunk_total` / `cited_chunk_total` / `uncited_chunk_total` / `cited_chunk_ratio`：分片级覆盖。
- `knowledge_total` / `knowledge_linked_total` / `knowledge_without_chunk_link`：**知识条**口径。
- `evidence_total` / `evidence_without_chunk_link` / `evidence_from_parsed_locator` / `evidence_from_snippet_match`：**依据条**口径（一条知识可以有多条依据）。`chunks[].knowledge[].link_source` 说明这条依据的分片定位怎么来的：
  - `explicit`：写入时带的权威定位；
  - `parsed_locator`：按已存的定位信息解析出来的；
  - `snippet_match`：按依据原文逐字命中**唯一**分片反查出来的（命中 0 个或多个都不定位）。
  这三类都要如实区分，**不要把它们说成"没有定位"**。
- `ontology_targets`：经「知识 ↔ 本体引用」间接关联到的本体目标（`object` / `attribute` / `relation`），是知识被建模消费的证据，不是分片直接产出的。

## 收尾提示（`closure` 与 `audit_samples`）

两种模式都返回 `closure`：把覆盖事实折算成"这一轮能不能说挖完了"的差集与必做动作，**只暴露不设门禁**。

- `ready_for_finalize`：**只表示"没有待解释的差集"**，不表示内容一定够；未引用分片可能是目录、致谢、免责声明。
- `open_items`：逐条差集（哪份资料还有多少分片没被引用、多少条知识缺分片定位、账本口径下还有多少未解释）。
- `required_before_finalize`：收尾前必做的动作（逐条解释差集 / 抽检已保存候选 / 写回账本；没有账本时要求先建）。
- `uncited_chunk_total` / `documents_with_uncited` / `knowledge_without_chunk_link` / `unexplained_chunk_total`：确定性计数，回复里要照抄。

带 `source_id` 下钻时另返回 `audit_samples`：从本页已落位到分片的知识里按分片顺序挑出的固定抽检清单（含 `chunk_index`、`chunk_key`、`chapter_title`、`snippet`）。收尾时按它回读原文核对——`snippet` 是否原文逐字、属性是否真属于该对象、单位口径是否一致。**抽检发现系统性错误就整批修正**，只改被抽到的那几条等于没修。

`closure` 不是完成条件：判定与解释由 Agent 给出，工具只保证数字来自数据库。

## 边界

- 分片匹配口径与知识语义索引共用同一套规则，**不要自己按 chunk 序号猜归属**。
- 未引用分片不等于"没有价值"：可能是目录、致谢、免责声明等无业务信息的分片。判断由 Agent 或用户做出，本工具只给事实。
- 定位不到分片的知识（`knowledge_without_chunk_link`）说明依据里缺分片定位，是数据质量事实，不要当成"没抽取"。
