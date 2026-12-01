---
name: ontoplato-data-retrieval
description: 将查询逻辑包在 OntoPlato 中以当前用户权限重新执行并交付为正式数据集（.dataset.json）。
compatibility: 需要 Node.js 24 或更高版本，以及已授权的 OntoPlato 本体服务凭据。
---

# 数据提取

每张结果表都以正式数据集交付：宿主按当前用户权限重跑你的查询逻辑、记录数据血缘并写出 `.dataset.json` 文件。从工作区根目录执行以下命令即可交付（`<this-skill>` 指本 `SKILL.md` 所在目录）：

```sh
node <this-skill>/scripts/dataset.mjs deliver work/q.json --meta @work/delivery.json --active [--out outputs/name.dataset.json]
```

`--active` 交付到平台为你开启的当前取数任务；仅在平台外独立运行时省略 `--active`（见文末说明）。

## 查询逻辑包

选择能产出单张结果表的最小文件集合：

- **纯 DSL（首选）**：`work/q.json` 是单个 DSL 对象（不是数组）。单个纯 DSL 文件本身就是完整逻辑包。凡 DSL 能完整表达的计算一律使用纯 DSL——在数据库内执行、血缘可追溯，质检与后续复用也能直接读取。
- **Python + DSL**：仅当某一步无法用 DSL 表达时使用（如对以文本存储的年龄求均值，或合并两次独立查询计算比值）。在 `work/` 下编写 `work/main.py` 与配套 Python/DSL JSON 文件，通过 `query_runtime.query(dsl)` 读取数据，并在 `deliver` 命令中列出全部源文件（例如 `deliver work/main.py work/queries/staff.json --meta @work/delivery.json --active`）。业务参数通过 `--params @work/parameters.json`（JSON 对象）传入。具体结构见下方「Python 逻辑包」。

## 交付元信息（`work/delivery.json`）

`work/delivery.json` 面向读者描述该表，顶层字段固定为以下四项：

```json
{
  "title": "在职员工人数",
  "columnLabels": {"headcount": "在职员工人数"},
  "assumptions": ["按业务知识默认口径，仅统计 status = active 的在职员工。"],
  "selfCheck": {"scope": "", "filters": "", "grain": "", "denominator": "", "nullGroups": ""}
}
```

`columnLabels` 为每个输出列键提供用户语言的列标签；`assumptions` 列出你所做的口径选择（过滤、去重、分组）及原因；`selfCheck` 每一项用简短文字说明覆盖人群、过滤条件、单行粒度、分母口径及空值分组处理（不适用时填“不适用”）。问题、决策、来源图谱、哈希与回执由宿主自动补齐。交付的是你自己的查询逻辑，不需要去搜索或复用已发布指标。

## 交付规则

- 每次交付一张表。需要多张表的问题分别多次 `deliver` 并指定不同 `--out`，不要用 Python 硬拼无关结果。
- 直接把查询写入将要交付的文件。逻辑准备好即可交付，`deliver` 会亲自执行查询并报告任何错误。如需先看数据，可用 `ontoplato-query` 的 `execute-dsl` 运行同一份文件，确认满足后原样交付。仅对结果确有疑问时再使用与 `deliver` 同参的 `preview`。
- 交付回执已返回小表数据行时直接使用，无需再打开文件复读。
- 引用返回的正式文件路径，严禁手工修改其中的数据行或回执。

### 文件字段

涉及明细记录时，检查本体 Schema 中与需求相关的文件字段，作为独立列返回并配好用户语言列标签。用户要求查看、打开或下载源文件时，如实返回对应文件字段，保持原值并与所属记录关联；保留缺少附件的记录与空文件单元格，不要把文件值替换成文字说明、猜测 URL 或其他记录的链接。向量字段遵循 `ontoplato-query` 技能的 DSL 规范。若 Schema 未暴露该文件字段或记录无文件，如实说明限制，切勿编造链接。

平台外独立运行时：配置 `ONTOMATO_ONTOLOGY_URL` 与 `ONTOMATO_TK`（或 `ONTOMATO_API_KEY`），可选 `ONTOMATO_LANGUAGE` 与 `ONTOMATO_OUTPUT_DIR`，省略 `--active`；交付前先执行 `begin @work/question.json`（内容 `{"question":"..."}`），完成后执行 `close`。保留 `work/.retrieval-*.json` 与 `work/.dataset-*.json` 供外部对账。

## Python 逻辑包

仅用于 DSL 无法完成的步骤。数据仍必须经 DSL 查询取得；把 `main.py` 与所有支撑文件放在 `work/` 下，并在 `deliver` 命令中列出全部源文件。提交给服务端的路径相对于 `work/`，Python 运行时从函数工作目录解析相对路径。

```text
work/main.py
work/queries/staff.json    单个 DSL 对象，格式与 execute-dsl 一致
```

先用 `ontoplato-query` 的 `execute-dsl @work/queries/staff.json` 单独验证查询，再一次性交付：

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
- 服务端提供 `query_runtime`，在当前用户权限下执行、推导列级血缘并对最终输出做脱敏后交付。请保留空值、零值及部分结果的原意。
