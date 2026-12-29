---
name: ontoplato-data-retrieval
description: Turn a business question into a reproducible, traceable formal result table. State the counting rules, run the query or extra calculation under the current user's permissions, and obtain a dataset and receipt. Called by data analysis when new data is needed; see ontoplato-query for structure and query writing.
compatibility: Requires Node.js 24+ and an authorized OntoPlato ontology service credential.
---

# Data Retrieval

When a new dataset is needed, use the question, agreed definitions and business knowledge to establish the population and what each row represents. Raise only business ambiguities that affect the conclusion. Use `ontoplato-query` for schema and DSL. The `ontoplato-analyst` skill handles metric matching and interpretation for the user.

Check that the fields needed for grouping and calculation are available. If a required field has no accessible equivalent, explain to the caller which calculation is unavailable and deliver only supported results. For example, an unavailable gender field cannot justify assigning everyone a constant “unfilled” label or reporting total headcount as a null count.

When a delivery fails, return to the caller the tables already delivered, the tables still missing, and the HTTP status, `code`, `message`, and `params` from the error, without `detail`, HTML, or stack traces. A successful query with no rows (empty data), a missing field or link (model gap), insufficient permission (403), and a one-off failure (5xx, timeout, bad argument) are different findings. Do not substitute one for another, and do not present a single failure as a platform limitation.

Prepare the query logic and table description, then use `deliver` for one table or `deliver-batch` for independent tables. The server runs each table as the current user and records its column lineage and receipt. Run `node <this-skill>/scripts/dataset.mjs <command>` from the workspace root. `<this-skill>` is the directory containing this `SKILL.md`. Resolve `@file` from the workspace root.

## Connection and Commands

The script adapts automatically to the runtime environment:

- **Platform-hosted retrieval**: The host injects `ONTOMATO_RETRIEVAL_CALLBACK_URL` and `ONTOMATO_EXECUTION_CALLBACK` and owns the retrieval lifecycle. Pass `--active` to `deliver`, `deliver-batch` or `preview`. Never call `begin` or `close`.
- **External standalone runs**: Set `ONTOMATO_ONTOLOGY_URL` (or `ONTOMATO_URL`, deriving `<ONTOMATO_URL>/api/data-query`) and `ONTOMATO_API_KEY` or `ONTOMATO_TK` (falling back to `application.yml` in the current working directory or skill directory), plus optional `ONTOMATO_LANGUAGE`, `ONTOMATO_CORRELATION_ID`, and `ONTOMATO_OUTPUT_DIR` (default `outputs`). Omit `--active`, run `begin @work/question.json` (with `{"question":"..."}`) before delivering, and run `close` when finished. Retain `work/.retrieval-*.json` and `work/.dataset-*.json` for external reconciliation.

| Command | Purpose |
| --- | --- |
| `deliver <work/files...> --meta @work/delivery.json [--params @work/parameters.json] [--out outputs/<name>.dataset.json] [--active]` | Reruns the logic package under the user's authorization, writes the formal file under `outputs/` (default `outputs/result-<hash>.dataset.json`), and prints `{path,rowCount,columns,truncation,receiptId,filesSha256}` (plus `rows` when rowCount ≤ 10) |
| `deliver-batch @work/deliveries.json [--active]` | Delivers independent tables in manifest order and prints a receipt or error line for each table |
| `preview <work/files...> --meta @work/delivery.json [--params @work/parameters.json] [--active]` | Runs with the same arguments and prints the full dataset JSON without writing an output file; use only when you have a real doubt about the result |
| `begin @work/question.json` | Starts or resumes an external retrieval session (forbidden inside platform runs) |
| `close` | Closes the current external retrieval session (forbidden inside platform runs) |

All submitted source files must live under `work/` with no symbolic links; `--out` must end in `.dataset.json` under the output root (default `outputs/`).

## Query Logic Package

Choose the smallest set of files that produces one result table:

- **Pure DSL (preferred)**: `work/q.json` is a single ontology DSL object (not an array; see the `ontoplato-query` skill for full DSL syntax and `execute-dsl`). A single plain DSL file is already a complete package. Use pure DSL whenever it can express the whole calculation—it runs in the database, preserves traceable lineage, and can be read directly by quality checks and reuse.
- **Python with DSL**: Use only when one step cannot be expressed in DSL (for example, averaging an age stored as text or combining two independent queries into a ratio). Write `work/main.py` and supporting Python or DSL JSON files under `work/`, read data through `query_runtime.query(dsl)`, and pass every source file to `deliver` (for example, `node <this-skill>/scripts/dataset.mjs deliver work/main.py work/queries/staff.json --meta @work/delivery.json --active`). Supply business input values via `--params @work/parameters.json` (a JSON object). See "Python Packages" below for the exact layout.

Interface queries use the same pure-DSL or Python-with-DSL paths: write an Interface name in an object node's `class`, and the platform expands it over same-source implementations. When distinguishing concrete objects or sorting and paginating stably, project `__ontomato_interface`, `__ontomato_class`, and `__ontomato_key` as specified by `ontoplato-query`, and include every selected output key in `columnLabels`. MetricViews and delivered queries neither need nor bind Interface read methods.

## Delivery Metadata (`work/delivery.json`)

`work/delivery.json` describes the table for readers and has exactly these four top-level fields:

```json
{
  "title": "Active employees",
  "columnLabels": {"headcount": "Active employees"},
  "assumptions": ["Counts only employees in active status, the business knowledge's default."],
  "selfCheck": {"scope": "", "filters": "", "grain": "", "denominator": "", "nullGroups": ""}
}
```

- `title`: Human-readable table title. `title`, `columnLabels`, `assumptions`, and `selfCheck` are all for business readers: write them with business names and definitions, not technical class names, DSL field names, or `__ontomato_*`.
- `columnLabels`: A user-language label for every output column key.
- `assumptions`: Every scope decision you made (filters, deduplication, grouping) and why.
- `selfCheck`: Short text for each field explaining the covered population (`scope`), applied filters (`filters`), single-row grain (`grain`), denominator if a share exists (`denominator`), and treatment of empty/unknown groups (`nullGroups`); write `"not applicable"` where one does not apply.

The host adds the original question, decisions, column lineage, file hashes and execution receipt.

## Delivery Rules

- **One table per delivery**: Each table is submitted and executed independently and gets its own receipt. Use one `deliver-batch` manifest for independent tables. Do not merge unrelated results with Python.
- **Use the delivered result.** Call `deliver` once the logic is ready. To investigate a single query use `execute-dsl` from `ontoplato-query` on the same file. Use `preview` to inspect the whole package if needed. Neither command produces a formal delivery file.
- **Reuse small-table receipts**: When the receipt includes `rows` (≤ 10 rows), use them directly without reopening the file.
- **Never edit delivered artifacts**: Reference the returned formal `.dataset.json` path; never hand-edit its rows or receipt.

### Batch Delivery Manifest

`work/deliveries.json` is an array. Each entry contains workspace-relative source `files`, inline `meta` in the same format as `delivery.json`, an optional inline `params` object, and a distinct output path `out`.

```json
[
  {
    "files": ["work/staff-count.json"],
    "meta": {
      "title": "Active employees",
      "columnLabels": {"headcount": "Headcount"},
      "assumptions": ["Counts only active employees."],
      "selfCheck": {"scope": "Employees", "filters": "Active", "grain": "Overall total", "denominator": "not applicable", "nullGroups": "not applicable"}
    },
    "out": "outputs/staff-count.dataset.json"
  }
]
```

When several tables share `work/main.py`, list the entry point and its required files for each table and pass different values through `params`. A table failure prints `{path,error}` and the command continues processing the remaining entries. It exits with status 1 if any table fails. Keep successful results and correct and redeliver only the failed entries.

### File Fields

For detailed records, check the ontology schema for file fields relevant to the request and return them as separate dataset columns with user-language labels. When the user asks to inspect, open, or download source files, return the corresponding file fields intact and associated with their source record; retain records with missing attachments and empty file cells rather than replacing file values with prose, guessed URLs, or links from other records. For vector fields, follow the DSL specification in `ontoplato-query`. If the schema does not expose a requested file field or a record has no file, state the limitation instead of fabricating a link.

## Python Packages

Use a Python package only for the step DSL cannot express. Data must still come from DSL queries; place `main.py` and all supporting files under `work/`, and list every source file in the `deliver` command. Paths sent to the service are relative to `work/`, and Python resolves relative paths from the function's working directory:

- **Entrypoint must be `work/main.py` (at the `work/` root)**: never nest it in a subdirectory such as `work/map/main.py`—the relative path `map/main.py` will be rejected with HTTP 400 because the root `main.py` is missing.
- **Multiple Python packages in one workspace**: rotate `work/main.py` between deliveries (archive the previous script under e.g. `work/archive/<name>.py` or use separate working directories) and pass only the active `work/main.py` plus its supporting files to each `deliver` call.

```text
work/main.py
work/queries/staff.json    one DSL object, identical to what ontoplato-query execute-dsl accepts
```

In a hosted retrieval, deliver the entry point and its supporting files together.

```sh
node <this-skill>/scripts/dataset.mjs deliver work/main.py work/queries/staff.json --meta @work/delivery.json --active
```

Example `main.py`:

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

- The first line `# ontomato-python:2` is mandatory; stdout must print exactly one JSON object: `{"answer": [rows]}`.
- Each call to `query(dsl)` takes one non-empty DSL dictionary and returns the row array keyed by output `as` aliases.
- Import `parameters` from `query_runtime` when passing business inputs via `--params @work/parameters.json`.
- Printed row keys must match the exact key set of `columnLabels` in `delivery.json`.
- The server supplies `query_runtime`, executes under the user's authorization, derives the column source graph, and masks final output before delivery. Preserve nulls, zeroes, and the meaning of any partial result.
