---
name: ontoplato-data-retrieval
description: 把要回答的业务问题落成可复现、可追溯的正式结果表：写明统计口径，以当前用户权限执行查询或补充计算，取得数据集与回执。供问数分析在需要新数据时调用；查结构与写查询见 ontoplato-query。
compatibility: 需要 Node.js 24+ 及已授权的 OntoPlato 本体服务凭据。
---

# 数据提取

需要交付新数据时，先根据问题、已明确的口径和业务知识确定每行代表什么、覆盖哪些对象。只在剩余歧义会影响结论时提出业务问题。查询结构和 DSL 见 `ontoplato-query`，指标匹配和面向用户的解读由 `ontoplato-analyst` 负责。

先核对分组和计算所需的字段。若当前可查范围内缺少必要字段或等价依据，向主助手说明哪项无法计算，只交付有证据支持的部分。例如查不到性别字段时，不能用常量“未填写”给所有人员分组，也不能把总人数当作性别为空的人数。

交付失败时，向主助手交回已交付的表、未完成的表，以及报错中的 HTTP 状态、`code`、`message` 和 `params`，不附 `detail`、HTML 或堆栈。查询成功但没有行（数据为空）、缺字段或关联（模型缺口）、权限不足（403）与一次性故障（5xx、超时、参数错误）是不同结论，不要互相替代，也不要把一次失败说成平台不支持。

准备查询逻辑和表的说明，单表用 `deliver`，多张独立表用 `deliver-batch`。服务端以当前用户身份执行并按表记录列级血缘与回执。从工作区根目录运行 `node <this-skill>/scripts/dataset.mjs <command>`。`<this-skill>` 指本 `SKILL.md` 所在目录，`@file` 相对于工作区根目录。

## 连接与命令

脚本按运行环境自动适配连接：

- **平台内托管取数**：宿主自动注入 `ONTOMATO_RETRIEVAL_CALLBACK_URL` 与 `ONTOMATO_EXECUTION_CALLBACK`，由平台管理本次取数生命周期。执行 `deliver`、`deliver-batch` 或 `preview` 时加 `--active`，切勿调用 `begin` 或 `close`。
- **平台外独立运行**：配置 `ONTOMATO_ONTOLOGY_URL`（或 `ONTOMATO_URL`，自动推导 `<ONTOMATO_URL>/api/data-query`）及 `ONTOMATO_API_KEY` / `ONTOMATO_TK`（缺省时回退读取当前目录或技能目录 `application.yml`），可选 `ONTOMATO_LANGUAGE`、`ONTOMATO_CORRELATION_ID`、`ONTOMATO_OUTPUT_DIR`（默认 `outputs`）。省略 `--active`，交付前先运行 `begin @work/question.json`（内容形如 `{"question":"..."}`），完成后运行 `close`，并保留 `work/.retrieval-*.json` 与 `work/.dataset-*.json` 供外部对账。

| 命令 | 用途 |
| --- | --- |
| `deliver <work/files...> --meta @work/delivery.json [--params @work/parameters.json] [--out outputs/<name>.dataset.json] [--active]` | 在当前用户权限下重跑逻辑包，将正式结果写入 `outputs/`（默认 `outputs/result-<hash>.dataset.json`），输出 `{path,rowCount,columns,truncation,receiptId,filesSha256}`（行数 ≤ 10 时同时附带 `rows`） |
| `deliver-batch @work/deliveries.json [--active]` | 按清单依次正式交付多张独立表，每张表各输出一行回执或错误 |
| `preview <work/files...> --meta @work/delivery.json [--params @work/parameters.json] [--active]` | 以相同参数预演执行并打印完整数据集 JSON，不写输出文件；仅对结果确有疑问时使用 |
| `begin @work/question.json` | 平台外开启或续接一次取数会话（平台内禁用） |
| `close` | 平台外关闭当前取数会话（平台内禁用） |

所有待提交源文件必须位于 `work/` 目录下且不得为符号链接；`--out` 必须位于输出目录（默认 `outputs/`）内且以 `.dataset.json` 结尾。

## 查询逻辑包

选择能产出单张结果表的最小文件集合：

- **纯 DSL（首选）**：`work/q.json` 是单个本体 DSL 对象（不是数组；DSL 语法与 `execute-dsl` 详见 `ontoplato-query` 技能）。单个纯 DSL 文件本身就是完整逻辑包。凡 DSL 能完整表达的计算一律使用纯 DSL——它在数据库内执行、血缘可追溯，质检与后续复用也能直接读取。
- **Python + DSL**：仅当某一步无法用 DSL 表达时使用（例如对以文本存储的年龄求均值，或合并两次独立查询计算比值）。在 `work/` 下编写 `work/main.py` 与配套 Python 或 DSL JSON 文件，通过 `query_runtime.query(dsl)` 获取数据，并在 `deliver` 命令中列出全部源文件（例如 `node <this-skill>/scripts/dataset.mjs deliver work/main.py work/queries/staff.json --meta @work/delivery.json --active`）。业务参数通过 `--params @work/parameters.json`（JSON 对象）传入。具体结构见下方「Python 逻辑包」。

Interface 查询同样使用纯 DSL 或 Python + DSL：对象节点 `class` 写 Interface 名，平台按同源实现类展开。需要区分不同实现类的对象或稳定排序分页时，按 `ontoplato-query` 的 Interface 规范投影 `__ontomato_interface`、`__ontomato_class`、`__ontomato_key`，并把这些输出键写入 `columnLabels`。MetricView 和交付查询都不需要也不能绑定 Interface 读方法。

## 交付元信息（`work/delivery.json`）

`work/delivery.json` 面向读者描述该结果表，顶层字段固定为以下四项：

```json
{
  "title": "在职员工人数",
  "columnLabels": {"headcount": "在职员工人数"},
  "assumptions": ["按业务知识默认口径，仅统计在职状态的员工。"],
  "selfCheck": {"scope": "", "filters": "", "grain": "", "denominator": "", "nullGroups": ""}
}
```

- `title`：结果表标题。`title`、`columnLabels`、`assumptions` 与 `selfCheck` 都面向业务读者，用业务名称和口径书写，不写类技术名、DSL 字段名或 `__ontomato_*`。
- `columnLabels`：为每个输出列键提供用户语言的列标签。
- `assumptions`：列出你所做的每一项口径选择（过滤、去重、分组）及其依据。
- `selfCheck`：每一项均为简短文本，分别说明覆盖人群（`scope`）、生效过滤条件（`filters`）、单行粒度（`grain`）、占比分母口径（`denominator`）以及空值/未知分组处理（`nullGroups`）；不适用时填写“不适用”。

问题原文、决策记录、列级来源图谱、文件哈希与执行回执由宿主自动补齐。

## 交付规则

- **一表一交付**：每张表独立提交、执行并产出回执。多张互不依赖的表用 `deliver-batch` 一次提交清单，不用 Python 硬拼无关结果。
- **以实际交付为准**。逻辑准备好就调用 `deliver`。若需要排查单条查询，直接用 `ontoplato-query` 的 `execute-dsl` 运行同一份文件。要查看整包效果才用 `preview`。两者均不产生正式交付文件。
- **复用小表回执**：交付回执已返回小表 `rows`（≤ 10 行）时直接使用，无需再打开文件复读。
- **严禁篡改产物**：在最终交付说明中引用返回的正式 `.dataset.json` 路径，严禁手工修改其中的数据行或回执。

### 批量交付清单

`work/deliveries.json` 是数组。每项包含相对于工作区的源文件 `files`、与 `delivery.json` 同格式的内联 `meta`、可选的内联参数对象 `params`，以及唯一的输出路径 `out`。

```json
[
  {
    "files": ["work/staff-count.json"],
    "meta": {
      "title": "在职员工人数",
      "columnLabels": {"headcount": "人数"},
      "assumptions": ["仅统计在职员工。"],
      "selfCheck": {"scope": "员工", "filters": "在职", "grain": "全体合计", "denominator": "不适用", "nullGroups": "不适用"}
    },
    "out": "outputs/staff-count.dataset.json"
  }
]
```

同一个 `work/main.py` 支持多张表时，在对应项里分别列出入口和所需文件，通过 `params` 传入不同参数。批量命令遇到单表错误会继续处理其余项，逐行返回正常回执或 `{path,error}`；任一表失败时退出码为 1。保留已成功的结果，只修正并补交失败项。

### 文件字段规则

涉及明细记录时，检查本体 Schema 中与需求相关的文件字段，作为独立列返回并配好用户语言列标签。当用户要求查看、打开或下载源文件时，如实返回对应文件字段，保持原值并与所属记录关联；保留缺少附件的记录与空文件单元格，不要把文件值替换成文字说明、猜测 URL 或其他记录的链接。向量字段查询遵循 `ontoplato-query` 技能的 DSL 规范。若 Schema 未暴露所需文件字段或记录本身无文件，如实说明限制，切勿编造链接。

## Python 逻辑包

仅用于 DSL 无法完成的步骤。数据仍必须经 DSL 查询取得；把 `main.py` 与所有支撑文件放在 `work/` 下，并在 `deliver` 命令中列出全部源文件。提交给服务端的路径相对于 `work/`，Python 运行时从函数工作目录解析相对路径：

- **入口文件必须位于 `work/main.py`（根路径）**：不要放在子目录（如 `work/map/main.py`），否则相对路径 `map/main.py` 会因找不到根目录 `main.py` 被服务端 `400` 拒绝。
- **同一工作区交付多个 Python 逻辑包时**：每次 `deliver` 须分别覆盖 `work/main.py`（可将前一个版本另存为 `work/archive/<name>.py` 或改用独立工作目录，提交参数只传本次包内的 `work/main.py` 与对应支撑文件）。

```text
work/main.py
work/queries/staff.json    单个 DSL 对象，格式与 ontoplato-query 的 execute-dsl 一致
```

平台内将入口和支撑文件一起交付。

```sh
node <this-skill>/scripts/dataset.mjs deliver work/main.py work/queries/staff.json --meta @work/delivery.json --active
```

`main.py` 示例：

```python
# ontomato-python:2
import json
from pathlib import Path
from query_runtime import query

dsl = json.loads(Path("queries/staff.json").read_text(encoding="utf-8"))
rows = query(dsl)
ages = [float(row["age"]) for row in rows if row["age"] not in (None, "")]
print(json.dumps({"answer": [{"average_age": round(sum(ages) / len(ages), 2)}]}, ensure_ascii=False))
```

- 首行必须为 `# ontomato-python:2`；stdout 仅打印一个 JSON 对象 `{"answer": [rows]}`。
- 每次调用 `query(dsl)` 传入一个非空 DSL 字典，返回以输出 `as` 别名作键的行数组。
- 通过 `--params @work/parameters.json` 传入业务输入值时，从 `query_runtime` 导入 `parameters`。
- 打印行的键集合必须与 `delivery.json` 中的 `columnLabels` 完全一致。
- 服务端提供 `query_runtime`，在当前用户权限下执行查询、推导列级血缘并对最终输出做脱敏后交付。请完整保留空值、零值及部分结果的原意。
