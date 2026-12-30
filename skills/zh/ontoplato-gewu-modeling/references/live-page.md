# 读取与继续建模

按 SKILL.md 所在实际目录运行 node "<目录>/scripts/modeling.mjs" 命令。命令与参数：

- overview / scope：核实当前项目、本体、来源 ID、物理表与建模范围。只要本轮数量时可用 source_overview。
- prescan '{"sourceIds":[3]}' / table '{"sourceId":3,"tableName":"orders","schema":"public"}'：用真实 ID 和物理名替换示例，schema 可省。match 传 {"sourceId":数字,"relationships":[候选项]}。含特殊字符用命令后跟 - 及单引号 heredoc 输入 JSON。
- model / mappings / coverage / checks / todos：自动读取活动本体，no_ontology 时不重复调用。
- connection-test '{"type":"postgresql","config":{...}}'：只读验证关系型数据库连通性，不保存；config 填该连接器需要的 host、port、database、schema、username、user、password 等字段。
- datasource：只在用户明确要求新增数据来源且已提供连接信息时使用，从标准输入接收单一 JSON，顶层只允许 name、type、description（可选）、tags（可选）、config。不传 project_id、ontologyId、用户或确认标记。示例仅说明格式，按实际连接器与用户提供的值替换，不猜凭据；保存后按回执和 overview 核对。
- knowledge / profile：knowledge 可按 kind、id、query 回读知识资产（object、term、rule、relation、flow、interview_note）；profile 传入 sourceId、tableName 及可选 schema、fields，只读返回低基数枚举值、最高频值与受控样本统计，不改变来源。
- knowledge-save：仅从标准输入接收一个知识资产 JSON，保存后必须回读；支持对象（含属性）、关系、术语、规则、流程与访谈纪要；不写正式本体。完整字段契约为 ontoplato-gewu-knowledge。
- questions / question-save / question-paths / question-validate：业务问题清单读取、保存、对象间有向支撑路径确定性查询、可回答性验证保存。详见 ontoplato-gewu-questions。
- semantics / semantic-context / semantic-validate / semantic-save / semantic-delete / semantic-publish：问数语义术语/规则/指标维护、问题覆盖校验、重复引用报告与发布。详见 ontoplato-gewu-semantics。
- quality-report / quality-findings / quality-investigate / quality-start / quality-identity / quality-finding：读取质量报告与发现、有界定向调查、独立质量运行、业务键配置和发现处置标记。详见 ontoplato-gewu-quality。
- documents / document-chunks / extraction-input / document-structure / document-candidates / structured-facts / mining-ledger：知识提取的文档/分片/结构/候选/结构化事实/深挖账本读取；knowledge-save-candidates 保存带 evidence_refs 的候选，knowledge-finalize 完成校验。详见 ontoplato-gewu-extraction。
- import-layout / import-file：读取工作区文件（xlsx/xls/csv/tsv/sql），Excel 可先取表头建议，再经原生确认导入为数据来源并回读。任意格式：Agent 代码解析为 Parquet/CSV/TSV + JSON 清单，用原生 import-tables（manifest_path 或 tables）流式批量入库并逐表回执；不要把复杂文件强转 XLSX。详见 ontoplato-gewu-import。

```sh
node "<目录>/scripts/modeling.mjs" datasource <<'GEWU_JSON'
{"name":"sales_warehouse","type":"postgresql","description":"销售分析库","config":{"name":"sales_warehouse","host":"192.0.2.10","port":5432,"database":"sales","schema":"public","username":"readonly_user","user":"readonly_user","password":"<用户提供的密码>","charset":"utf8mb4","connect_timeout":30,"timeout":30}}
GEWU_JSON
```
- 局部合并/移除：先 structure-preview，再以同一 operations 和 expected_effect 发起 write 的 apply_operations，按 SKILL.md 等待平台本人确认。整模删除不是此操作。
- write：只在用户要求且证据齐备时。下例仅说明格式，不可照抄；按实际范围、动作与业务事实填写。新建本体时 ontologyId 为 null。

```sh
node "<目录>/scripts/modeling.mjs" write <<'GEWU_JSON'
{"ontologyId":当前本体数字或null,"action":"batch_write","payload":{"objects":[有依据的完整对象],"object_decisions":[边界判断]}}
GEWU_JSON
```

等待平台原生确认，不代为确认。写后根据回执及 model、mappings 只读核对。继续时先核对范围、身份和已完成项，只补缺失；未知结果不重试，不转页面或直接访问接口。
仅直映预览、原生删除影响或弹窗等需要 page_action。页面未连接不代表业务工具失效。