# 读取与继续建模

按 SKILL.md 所在实际目录运行 node "<目录>/scripts/modeling.mjs" 命令。命令与参数：

- overview / scope：核实当前项目、本体、来源 ID、物理表与建模范围。只要本轮数量时可用 source_overview。
- prescan '{"sourceIds":[3]}' / table '{"sourceId":3,"tableName":"orders","schema":"public"}'：用真实 ID 和物理名替换示例，schema 可省。match 传 {"sourceId":数字,"relationships":[候选项]}。含特殊字符用命令后跟 - 及单引号 heredoc 输入 JSON。
- model / mappings / coverage / checks / todos：自动读取活动本体，no_ontology 时不重复调用。
- write：只在用户要求且证据齐备时。下例仅说明格式，不可照抄；按实际范围、动作与业务事实填写。新建本体时 ontologyId 为 null。

```sh
node "<目录>/scripts/modeling.mjs" write <<'GEWU_JSON'
{"projectId":项目数字,"ontologyId":当前本体数字或null,"action":"batch_write","payload":{"objects":[有依据的完整对象],"object_decisions":[边界判断]}}
GEWU_JSON
```

等待平台原生确认，不代为确认。写后根据回执及 model、mappings 只读核对。继续时先核对范围、身份和已完成项，只补缺失；未知结果不重试，不转页面或直接访问接口。
仅直映预览、原生删除影响或弹窗等需要 page_action。页面未连接不代表业务工具失效。