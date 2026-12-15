# 表结构契约（lark-cli 口径）

表名默认 `需求`，13 个字段。**字段名是接口契约**：脚本按名字读写，改名或删字段会直接失败，`doctor` 的「字段契约」会报出来。

字段 JSON 用 lark-cli 的写法（`type` + `name` + 类型属性），**不是**原始 OpenAPI 的 `field_name` / 数字 `type` / `property`。

## 字段明细

| 顺序 | 字段名 | `type` | 关键属性 | 谁维护 |
| --- | --- | --- | --- | --- |
| 1 | 需求ID | `auto_number` | 主字段；`style.rules` = 前缀 `R-` + 创建日期 `yyyyMMdd` + `-` + 4 位递增号，得到 `R-20261209-0001` | 飞书生成，脚本只读 |
| 2 | 需求标题 | `text` | — | AI |
| 3 | 模块 | `text` | 功能模块/业务域，如 订单、支付、账号 | AI |
| 4 | 需求描述 | `text` | — | AI |
| 5 | 提出人 | `text` | — | AI |
| 6 | 负责人 | `text` | 未定写「待定」 | AI |
| 7 | 状态 | `select` | `multiple:false`，5 个选项 | AI |
| 8 | 进度 | `number` | `style:{type:"plain",precision:0}`，0-100 | AI |
| 9 | 优先级 | `select` | `multiple:false`，P0–P3 | AI |
| 10 | 计划完成 | `datetime` | `style:{format:"yyyy/MM/dd"}` | AI |
| 11 | 最近更新 | `datetime` | 每次写入自动置当天 | 脚本 |
| 12 | 备注 | `text` | 阻塞、依赖、链接 | AI |
| 13 | 操作人 | `text` | `<名字>的AI`，如「张三的AI」；`setup --operator` 登记，写入时自动带 | 脚本自动 |
| 14 | 任务 | `link` | 指向任务表的双向关联列，由 `task-init` 自动生成；只读展示，点开可见该需求的任务 | 飞书 |

## 任务表契约（14 字段）

表名默认 `任务`，与需求表在同一个多维表格里。`task-init` 按下面的契约建表，并把任务表 id 写进 `config.json` 的 `task_table_id`。

| 顺序 | 字段名 | `type` | 关键属性 | 谁维护 |
| --- | --- | --- | --- | --- |
| 1 | 任务ID | `auto_number` | 主字段；前缀 `T-` + 创建日期 + `-` + 4 位递增号，得到 `T-20261210-0001` | 飞书生成，脚本只读 |
| 2 | 任务标题 | `text` | 一句话动宾短语 | AI |
| 3 | 所属需求 | `link` | `link_table` = 需求表 id，`bidirectional: true`，反向列名「任务」 | AI |
| 4 | 任务描述 | `text` | 做什么 + 完成标准 | AI |
| 5 | 类型 | `select` | `multiple:false`，7 个选项：前端 / 后端 / 数据 / 算法模型 / 测试 / 部署运维 / 文档 | AI |
| 6 | 状态 | `select` | 与需求同口径，5 个选项 | AI |
| 7 | 进度 | `number` | 0-100 整数 | AI |
| 8 | 优先级 | `select` | P0–P3 | AI |
| 9 | 负责人 | `text` | 未定写「待定」 | AI |
| 10 | 计划完成 | `datetime` | `yyyy/MM/dd` | AI |
| 11 | 最近更新 | `datetime` | 每次写入自动置当天 | 脚本 |
| 12 | 备注 | `text` | 阻塞、依赖、链接 | AI |
| 13 | 关键改动 | `text` | 改动文件 / 接口，便于追溯 | AI |
| 14 | 操作人 | `text` | 谁写的 | 脚本自动 |

**关联写值**：任务记录写 `所属需求` 时必须传 `[{"id": "<需求记录的 record_id>"}]`，不是需求编号；脚本会把 `--req R-...` 解析成 record_id 再写。需求表的「任务」列由飞书自动维护，脚本不写。

**视图**（`task-init` 幂等创建）：

| 视图 | 类型 | 分组 | 用途 |
| --- | --- | --- | --- |
| 任务总表 | grid | 状态 | 日常推进，按优先级 + 计划完成排序 |
| 按需求 | grid | 所属需求 | 需求当分组头，等于「展开需求看任务」 |
| 看板 | kanban | 状态 | 按状态分栏，看谁卡住 |

多维表格没有 Jira 式的父行折叠：需求里的「任务」关联列点开是关联记录列表，等价体验靠「按需求」视图的分组。

## CellValue 约定（写错了必失败）

| 类型 | 写入格式 | 常见错误 |
| --- | --- | --- |
| `text` | `"字符串"` | 传了数字或对象 |
| `select` | `["进行中"]`（**永远是数组**，单选也只是长度 1） | 传 `"进行中"` 报 invalid_argument |
| `number` | `30`（纯数字，不带 %） | 传 `"30%"` |
| `datetime` | `1797696000000`（毫秒）或 `"2026-03-24 10:00"` | 传 `"2026/03/24"` 有的场景不认 |
| `user` / `group_chat` | `[{"id":"ou_xxx"}]` | 传姓名字符串（必须先查 id） |
| `created_at`/`updated_at`/`created_by`/`updated_by`/`auto_number`/`formula`/`lookup` | 只读 | 写入会被静默忽略并出现在 `ignored_fields` |

本技能的 `schema.js` 负责把「字段名 → 原始值」转成上表格式，调用方不用手拼。

## 读取归一

真实返回可能因表结构不同而略有差异，`rowFromRecord()` 全部兼容：

- 记录可能是 `{record_id, fields:{...}}`，也可能是扁平 `{record_id, 需求标题: ...}`
- 单选可能回 `["进行中"]`、`[{name:"进行中"}]` 或 `"进行中"`
- 日期可能回毫秒、`"2026/03/24"` 或 `"2026-03-24 10:00"`
- 富文本可能是 `[{text:"..."}]`

## 取值归一（脚本兜底）

| 输入 | 归一 |
| --- | --- |
| 状态：完成 / 做完 / 已上线 / done | 已完成 |
| 状态：进行 / 开发中 / doing | 进行中 |
| 状态：未开始 / 排队 / todo | 待排期 |
| 状态：待评审 / 验收中 / 待确认 | 待验收 |
| 状态：挂起 / 暂停 / 取消 | 已搁置 |
| 优先级：紧急 / 最高 | P0 |
| 优先级：高 | P1；中 / 普通 → P2；低 / 不急 → P3 |
| 进度：`60%` / `60` / `0.6` | 60（超 0-100 报错） |
| 日期：`2026/12/20`、`2026年12月20日`、`today`、`+7d`、`+2w` | 对应毫秒 |
| 日期：自然语言（「下周」） | 报错，由 AI 先换算 |

一致性：

- 状态=已完成 且进度<100 → 拉满 100（用户显式给了冲突进度会附警告）
- 只给进度不给状态 → 0=待排期、1–99=进行中、100=已完成
- 只给状态=已完成不给进度 → 进度 100

## 字段变更策略

**加字段（推荐流程，3 步，一分钟）**

1. 在 `scripts/lib/schema.js` 的 `FIELDS` 里加一项（`type` 用 lark-cli 的类型名：`text` / `number` / `select` / `datetime`；`select` 要写 `options`）
2. 跑一次补字段：`node scripts/feishu_ledger.js --action init --url "<表格链接>" --force`（只补缺失字段，不删任何列）
3. `node scripts/feishu_ledger.js --action doctor`，确认「字段契约」全绿

例：给台账加「模块」——`{ name: '模块', type: 'text', desc: '功能模块/业务域' }`，然后 CLI 增加 `--module` 映射即可（`FLAG_TO_FIELD` 里一行）。已在线上验证：12→13→14 字段都是这么加上去的。

**注意**

- 在飞书界面里手工加列不会自动被脚本识别；脚本只认契约里的字段名。手工加的列会被 `doctor` 列为「多余字段」但不报错。
- **不改名、不删除**。`init --force` 只补缺失字段（`+field-create`），不删多余列。
- 改已有字段配置（选项、格式）要用 `lark-cli base +field-update`，它**是完整覆盖**：先 `+field-get` 读出当前定义，改目标属性后整体写回，并带 `--yes`。
- 想改成「单选」收敛取值（比如模块固定为 订单/支付/账号）：新建一个 `select` 字段、回填数据、再删旧字段；不要在已有文本列上直接改类型。

## 编号（自动编号，日期 + 序号）

`需求ID` 是飞书 `auto_number` 字段，规则四段：

```json
{ "rules": [
  { "type": "text", "text": "R-" },
  { "type": "created_time", "date_format": "yyyyMMdd" },
  { "type": "text", "text": "-" },
  { "type": "incremental_number", "length": 4 }
] }
```

得到 `R-20261209-0001`。编号由飞书生成，脚本**只读**，新增时不再写这一列，也不会撞号；写入后等 1–2 秒回读，把编号填进回执。

- `created_time` 的 `date_format` 只支持 `yyyyMMdd` / `yyyyMM` / `yyMM` / `MMdd` / `yyyy` / `MM` / `dd`，**没有时分秒**。需要唯一性时靠末尾的递增序号（全局唯一），不要试图把时钟时间拼进编号。
- 改编号规则会按新规则重排已有记录：旧的编号引用（聊天、文档）会失效，切换前先和用户确认。
- 想保留旧编号快照，先加一列文本字段回填当前值，再改规则。

老表还是文本编号时，用 `+field-update` 整体覆盖（同名字段不能再用 `+field-create` 建）：

```bash
lark-cli base +field-update --base-token <base_token> --table-id <table_id> --field-id <需求ID 的 field_id> \
  --json '{"name":"需求ID","type":"auto_number","style":{"rules":[{"type":"text","text":"R-"},{"type":"created_time","date_format":"yyyyMMdd"},{"type":"text","text":"-"},{"type":"incremental_number","length":4}]}}' --yes
```

`+field-update` 是完整覆盖（PUT 语义）：先 `+field-get` 读出当前定义，改目标属性后整体写回；`description` 不写就保留不动。

## 多台账

一个多维表格可放多张表（`需求` / `缺陷` / `运营需求`）。每个台账存一份 `config.json`，用 `--config <path>` 指定；字段契约相同。
