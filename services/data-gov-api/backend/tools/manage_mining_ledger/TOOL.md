# 管理文档深挖账本

项目级的文档深挖覆盖账本：读回「挖到哪了」，或把本轮结论写进去（维度清单、文档×维度矩阵、逐分片判词、冲突裁决、预算）。它是**工作产物**，跨会话与上下文压缩存活——重启续挖先读它，不要重新枚举。

## 它算什么、不算什么

- **算**：未被任何知识依据引用、且账本里也没有结论的分片；未收敛的维度；还没做的文档×维度格子；未裁决的冲突；轮次预算。
- **不算**：分片/知识/依据的覆盖数字由项目数据库权威计算（另见覆盖事实读取能力）。账本只承载**你给出的解释**，两边数字分开报，别混为一谈。
- **不判定「挖完了」**：`gap.converged` 是算出来的事实，供你和用户判断，不是「必须满足才能结束」的关卡。

## action=read

读回账本与缺口；还没有账本时返回空骨架（`ledger.exists=false`），**不会凭空建一条**。

- `ledger.sections`：已记的账本正文（`corpus` / `dimensions` / `matrix` / `chunk_notes` / `conflicts` / `gaps` / `budget`）。
- `ledger_counts`：账本自身计数（工作稿口径）。
- `authoritative`：数据库权威覆盖（逐资料 + 合计）+ `corpus` 语料结构画像（章节树、页数、是否扫描件、段落数…）。**语料清单以 `authoritative.corpus` 为准**：账本里的 `corpus` 只记平台没有的事实或你的判断，不要把平台给的数字抄一遍。
- `gap`：两者相减的缺口，含 `unexplained_chunks` 清单与一句话 `summary`。

## action=update

只提交要改的段：**默认按段内键合并**，同键条目只覆盖本次带来的字段（增量更新不会把旧字段抹掉）。

- 数组段靠这些键去重：`corpus`=`source_id`、`dimensions`=`dimension`、`matrix`=`source_id`+`dimension`、`chunk_notes`=`source_id`+`chunk_index`、`conflicts`=`conflict_type`+`subject`、`gaps`=`gap`；缺键会被拒。
- 要整段重写就把它列进 `replace_sections`。
- 状态词表是封闭的，写错会被拒：维度 `status` ∈ `pending` / `in_progress` / `converged` / `deferred`；格子 `status` ∈ `produced` / `explained_absent` / `pending`；分片 `verdict` ∈ `mined` / `no_business_info` / `deferred`；冲突 `state` ∈ `open` / `resolved`。
- `chunk_notes` 判为 `no_business_info` 时必须写 `reason`（目录、致谢、免责声明、页脚…），否则缺口会被糊过去；冲突标为 `resolved` 时必须写 `verdict`（怎么裁决的、依据什么）。
- 写入被拒会明确告诉你是哪个字段：照着改再提交，**不要说成「已记录」**。

## 边界

- 本工具是**原子业务 Tool**：一次调用完成账本读取或写入，**不是流程执行器**——不编排多步深挖、不自动循环、不替你做维度裁定或缺口解释。
- 需要读写工作区文件、自行写临时脚本探索时，用 **DeepAgents 原生工作区/shell 能力**；账本不是工作区文件的替代品，而是它跨会话的权威副本。
