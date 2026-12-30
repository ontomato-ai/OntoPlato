---
name: ontoplato-query
description: Before or while checking numbers, find which business objects, fields, links, and allowed values exist, look up business definitions and ready-made metrics, and write and run read-only queries to verify data. Use ontoplato-analyst to ask data questions or find causes in plain language, and ontoplato-data-retrieval to deliver a traceable formal result table.
compatibility: Requires Node.js 24+ and an authorized OntoPlato ontology service credential.
---

# Query

For classes, fields, relationships and terms, look up only the missing structure or business knowledge. Use the DSL on this page and reuse known class and field names. Use `ontoplato-analyst` to answer natural-language data questions and `ontoplato-data-retrieval` to deliver formal query datasets.

**Distinguish query visibility from model registration.** `classes` lists classes visible to the current identity and session. A missing `schema` result means “not found in the current query scope.” It cannot establish domain-wide absence, zero business records or a missing role grant. If the user needs to know whether a model exists, check its definition with `ontoplato-model-builder` when authorized to read definitions. A catalog entry alone does not grant row access.

Run `node <this-skill>/scripts/ontomato.mjs <command>` from the workspace root. `<this-skill>` is the directory containing this `SKILL.md`. Resolve `@file` relative to the workspace root.

## Explaining Results and Blockers

When explaining to the user, use business names (display names of objects and fields, business definitions) to say which business data you checked, with which conditions and definitions, and what you found. Leave out the DSL, technical class and field names, `__ontomato_*` identity fields, Interfaces, and other internal names and IDs unless the user explicitly asks for technical details.

When something cannot be done, first report what was already found, then classify the failure by the HTTP status, `code`, `message`, and `params` in the error. Do not guess the cause, and do not pass `detail`, HTML, or stack traces through to the user:

- **Empty data or missing model**: A successful query with no rows means there are no records within the current visible scope and conditions. A missing object, field, or link means the queryable business model lacks it. Check whether it really is undefined with `ontoplato-model-builder` as described above; a user who can model may go on to add it, otherwise ask them to contact the domain's data modeling owner.
- **Insufficient permission (403)**: Name the missing permission from the structured 403 and follow "Read a refusal and point to the right person" in `ontoplato-permission` to tell whether to ask the object's author or the domain administrator.
- **One-off failure or usage error**: For a 5xx, timeout, gateway error, expired credential, or bad argument, say that this attempt returned no result, then fix the argument or retry later. Do not call it a platform limitation. Only after confirming that the current version truly lacks the capability (check this page and `ontoplato-product-guide`) use `ontoplato-feedback` to draft feedback from this conversation and submit it after the user confirms.

## Connection

The script automatically adapts to the runtime environment in this order, without separate command sets:

1. **Platform-hosted runs**: The host injects `ONTOMATO_EXECUTION_CALLBACK` (sent as `X-Ontomato-Callback-Credential`) and run context; `run-metric` automatically uses the host-injected `ONTOMATO_RETRIEVAL_CALLBACK_URL`.
2. **External environment variables**: Set `ONTOMATO_ONTOLOGY_URL` (including any ontology gateway prefix, or derived from `ONTOMATO_URL` as `<ONTOMATO_URL>/api/data-query`) together with `ONTOMATO_API_KEY` (sent as `X-API-Key`) or `ONTOMATO_TK` (sent as `tk`).
3. **Configuration fallback**: When those environment variables are unset, the script falls back to `application.yml` in the current working directory or this skill directory (supporting `ontologyUrl`, `envUrl`, `apiKey`, `tk`, or `user`/`password`/`domainId` for automatic RSA SSO login).

`ONTOMATO_LANGUAGE` and `ONTOMATO_CORRELATION_ID` are forwarded when set. `run-metric` honors `ONTOMATO_OUTPUT_DIR` as the output root (default `outputs`).

## Commands

| Command | API and output |
| --- | --- |
| `dataset-desc` | `GET /ontology/query/overview`; prints the ontology dataset overview description |
| `classes` | `GET /ontology/query/overview`; prints visible class names and descriptions |
| `schema <class>...` | `POST /ontology/query/schema`; prints enabled fields and direct relationships for the named classes (omitting empty fields) |
| `relationships <class>...` | `POST /ontology/query/schema`; prints only direct relationships for the named classes |
| `distinct-values <class> <attribute> [--like text] [--limit n]` | `POST /ontology/query/distinct-values`; prints distinct values and the completeness marker (`--limit` defaults to 100) |
| `execute-dsl <json\|@file>` | `POST /ontology/query/execute-dsl`; executes one ontology DSL object and prints rows and execution metadata |
| `knowledge <question> [--limit n]` | `POST /ontology/query/knowledge/search`; searches matching business knowledge entries (`--limit` defaults to 10) |
| `metrics <question> [--cursor id] [--limit n]` | `POST /ontology/query/metrics/search`; searches published metric views, revisions, and pagination cursor (`--limit` defaults to 10) |
| `execute-metric <id> --revision <revision> [<json\|@file>] [--binding id]` | `POST /ontology/query/metrics/execute`; executes the specified metric revision directly and prints the result JSON |
| `recall-metrics <question>` | `POST /ontology/query/metrics/recall`; recalls candidate published metrics for a natural-language question, failing with `RECALL_TIMEOUT` after 3 seconds |
| `run-metric <id> --revision <revision> --question <question> [--binding id \| --params <json\|@file>]` | Starts a formal metric retrieval run, waits for completion, writes original bytes to `outputs/metrics/<key>.dataset.json`, and prints `{path,title,rowCount,columns,truncation,receiptId}` |

Argument and output conventions:

- `--binding` selects an existing preset parameter set; `--params` supplies a parameter JSON object. They are mutually exclusive (pass the complete parameter object via `--params` whenever changing any parameter).
- `execute-metric` prints query JSON directly for quick inspection; use `run-metric` when you need a traceable formal dataset file (`.dataset.json`) with a receipt.
- A command that succeeds prints its result on stdout and exits 0. A command that fails prints only the service's own error message on stderr (for example `limit must be between 1 and 100`), prints nothing on stdout, and exits 1.
- Downstream scripts must check the exit status first and parse stdout only after success. Never merge stderr into a file you parse (no `2>&1`), or an error string will be parsed as JSON and hide the real failure.
- Parse JSON output with `node` or `python3` (`jq` is not installed).

**Field visibility.** You can distinguish populated and null values only for readable attributes. If the schema omits a field and there is no equivalent source, its distribution, null count and completion rate are unavailable.

## Ontology DSL Specification

Send a single JSON object to `execute-dsl` containing `problem` (the question) and `answer.steps` (an array of query steps; a one-step query still uses a `steps` array). Use exact concrete class names, field names, field types, and concrete relationship names returned by `schema`; take Interface relationship contract names from the Interface definition or model structure. Write declared names verbatim, without adding a leading slash.

### Interface queries

- An object node's `class` may name either a concrete class or an Interface visible in the current query scope. An Interface is not a physical object type; naming it queries the object set of all currently visible implementing classes.
- The platform expands an Interface node into a source-side `UNION ALL` over its implementations using the Interface definition and `interfaceImplementations`. Filters use declared Interface attributes (mapped to each implementation's concrete field); grouping, HAVING, sorting, pagination, and graph joins run source-side over that union within one data source, with no product-level materialization layer. A source without Interface read support is rejected explicitly.
- For an Interface relationship edge, `type` names the contract in the Interface's `relationships[].name` (if the edge names another Interface endpoint, use the contract declared on that Interface). Each implementation's relationship mapping expands it to a concrete class relationship. The contract's `direction` (`outgoing` / `incoming`) describes the Interface's side of the concrete relationship but does not change how the DSL is written: `from` and `to` select the two endpoints to connect, and the platform joins them using the contract direction and the concrete relationship's actual `fromclass` / `toclass`. Interface and concrete-class objects may appear in the same pattern: an edge connects an Interface contract to a concrete target class or connects two Interfaces; concrete relationship names are used only for concrete-class edges.
- Implementations of one Interface must share a data source, and neither Interface relationships nor their mapped concrete relationships may cross sources. Built-in adapters with Interface reads enabled are PostgreSQL, MySQL, SQL Server, ClickHouse, GaussDB, DuckDB, MongoDB, Neo4j, ArangoDB, and TDengine. M3, Elasticsearch, and OpenSearch do not support them.
- Row and column permissions apply independently to each implementation branch before visible rows are merged. A hidden or filtered implementation does not bypass permissions simply by implementing the same Interface.
- In Interface results, `__ontomato_interface` is the Interface name, `__ontomato_class` is the actual implementing class, and `__ontomato_key` is that class's primary-key value. The Interface name is not an object key; object identity is always concrete class + concrete key. Project all three identity fields when rows must be distinguished, and include `__ontomato_class` and `__ontomato_key` first in sort keys for stable ordering and pagination:

```json
{
  "problem": "Facilities with alerts",
  "answer": {
    "steps": [
      {
        "graph": {
          "patterns": [
            {
              "objects": [
                {
                  "idx": 0,
                  "variable": "facility",
                  "class": "Facility",
                  "conditions": {
                    "properties": {
                      "operator": "logic",
                      "and": [{"field": "code", "operator": "like", "value": "PVG"}]
                    }
                  }
                },
                {"idx": 1, "variable": "alert", "class": "Alert"}
              ],
              "relationship": [
                {"from": 0, "to": 1, "type": ["facility_has_alert"], "min_hops": 1, "max_hops": 1}
              ]
            }
          ],
          "pattern_logic": "and"
        },
        "output": {
          "to_user": true,
          "fields": [
            {"variable": "facility", "field": "__ontomato_interface", "as": "interface_name"},
            {"variable": "facility", "field": "__ontomato_class", "as": "class_name"},
            {"variable": "facility", "field": "__ontomato_key", "as": "class_key"},
            {"variable": "facility", "field": "name", "as": "facility_name"},
            {"variable": "alert", "field": "id", "as": "alert_id"}
          ],
          "sort": {
            "fields": [
              {"variable": "facility", "field": "__ontomato_class", "order": "asc"},
              {"variable": "facility", "field": "__ontomato_key", "order": "asc"}
            ]
          },
          "limit": {"count": 20, "offset": 0}
        }
      }
    ]
  }
}
```

- `classes` may list visible Interfaces, and `schema <Interface>` returns its visible fields, including the identity fields above. Complete Interface relationship contracts and implementation mappings are model definitions; inspect them with `ontoplato-model-builder` when authorized to read model definitions.
- DSL supports Interface reads only. Do not use an Interface as a physical `insert` / `update` / `delete` target. Interface Action dispatch uses `callInterface` in `ontoplato-capability-builder`, not DSL.

### Graph patterns and filters

- Each step has `graph` and `output`. `graph.patterns` lists graph patterns, and `graph.pattern_logic` (`and` or `or`) combines multiple patterns.
- Each pattern contains `objects`. Every object needs a pattern-unique integer `idx`, a `variable` for field references, a class name `class`, and optional `conditions`.
- Put `relationship` in the same pattern as its objects. Each edge uses `from` and `to` pointing to the source and target object `idx` of the declared relationship. Read `fromclass`/`fromField` and `toclass`/`toField` from `schema`: the edge connects the `from` object's `fromField` to the `to` object's `toField` (for a self-relationship such as `id` → `parent_id`, the parent is `from` and the child is `to`). `type` takes an array of declared relationship names (`["*"]` means all), `min_hops: 1`, and `max_hops: 1` for relational key columns; on sources supporting multi-hop traversal, `-1` means unlimited hops. In a multi-object pattern, edges must connect all objects; a single object can omit `relationship`; query unrelated objects separately.
- An object's `conditions` can contain `properties`, `text`, `vector`, and `timeseries`. Different constraint types combine with AND; an omitted type adds no constraint.
- A property condition has `field`, `operator`, and `value` matching the field's declared type. Supported operators: `=`, `!=`, `>`, `>=`, `<`, `<=`, `between` (two-element array), `like`, `not like`, `in` (array), `is`, and `is not` (with JSON `null`). For list exclusion, wrap `in` inside `not`. Compound logic uses `operator: "logic"` with `and`, `or`, or `not` arrays (put exactly 1 predicate in `not`; to negate multiple conditions, wrap a single `and`/`or` inside it). Text compares lexicographically (`'100' < '45'`); when numbers stored as text need numeric comparison or `avg`/`sum`, convert them in a Python package per `ontoplato-data-retrieval`. `null` matches none of `=`, `!=`, `like`, `not like`, or `in` (even under `not`); add an explicit `is null` with `or` when null rows belong in the result.
- Full-text `text` accepts `fields` (array of field names), `query`, `operator` (`match`, `phrase`, or `fuzzy`), and `boost` (weight). On relational database sources, `text` performs substring matching over the requested fields (or all authorized enabled `varchar`/`text` fields when `fields` is omitted or empty, equivalent to an `OR` of `like` predicates), supports only `operator: "match"` (or omitted) and default `boost: 1.0` (or omitted), and performs no relevance ranking; passing `phrase`, `fuzzy`, a `boost` other than `1.0`, or querying a class with no authorized searchable `varchar`/`text` fields fails with an explicit error instead of being silently ignored.
- Vector `vector.properties` uses `operator: "logic"` with `and`/`or` arrays; each entry specifies vector `field`, text `query`, and optional `topK` (1–50, default 20). It finds the `topK` files nearest to `query` across the whole class and keeps the objects that own them (an object owning multiple matching files counts once, so fewer than `topK` objects may match). Vector search has no relevance threshold and returns no score, returning nearest neighbors even when no file is directly relevant.
- Time-series `timeseries.properties` uses `operator: "logic"` with `and`/`or` arrays; each entry names bucket `field`, `time_range`, `conditions`, and a non-empty `asserts` array. `time_range` `start`/`end` use `yyyy-MM-dd HH:mm:ss` (empty `end` means now). Metric conditions combine with AND, each having `metric`, `operator`, and `value` (`name` supports `=`/`like` with a string or `in` with a string array; `value` supports `=`/`>`/`>=`/`<`/`<=` with a number). Each assertion has `function` (`avg`/`sum`/`max`/`min`), `interval` (positive integer followed by `m`/`h`/`d`/`w`/`M`/`y`), numeric comparison `operator`, and `value`; assertions combine with AND on the filtered time series.

### Output, aggregation, and temporary tables

- `output.fields` is the projection list; a normal projection specifies `variable`, `field`, and `as` (output alias). `to_user: true` returns that step's result.
- **Only a step with a single object and no relationship can aggregate, group, or deduplicate.** A step with two or more objects must never use `function`, `distinct`, or `group_by` (not even for a total count or quick check): first join and project detail columns with `to_user: false` and `save_table`, then compute from that temporary table in the next step. Joined detail rows without calculation can be returned in one step. Name temporary tables starting with a letter (for example `temp01`); subsequent steps use that exact `save_table` name as `class` and its projected `as` aliases as fields. Temporary tables live only for one DSL execution, and object filters belong on the step that saves them.
- After a proven one-to-many foreign-key join, do not sum, average, or count a projected field from the unique end on the joined temporary table: each source value repeats once per matching row. Aggregate at the source grain first, or group by the unique-side key before calculating. The server checks this when relationship and primary-key metadata prove the cardinality.
- Aggregate with `function`: `count`, `sum`, `avg`, `min`, or `max`; `distinct: true` deduplicates output or aggregate inputs. `group_by.fields` lists `variable` and `field` for each group key; all non-aggregated input fields in projection, arithmetic, or sorting must appear in `group_by.fields`. `group_by.having` filters groups using `variable`, `field`, `function`, optional `distinct`, `operator` (`=`/`!=`/`>`/`>=`/`<`/`<=`), and `value`.
- Numeric arithmetic reads from a temporary table using a projection with only `expr` and `as` (supporting field references, numbers, parentheses, and `+` `-` `*` `/`); place aggregates in `function` fields. Arithmetic, grouping, and sorting follow each field's declared type.
- To return a vector field or time-series bucket field, project it into a temporary table first. In the later step, a vector projection may specify `query` and optional `topK` to return matching files: it finds files the same way as a vector condition, keeps only rows whose object owns a matching file, and lists each row's matching files nearest first; without `query`, it returns all files. Each returned file entry contains `path`, `text`, and optional `name` when an original filename was saved; results with a `query` default to similarity order unless sorting is specified. A time-series bucket projection may specify `time_range`, metric `conditions`, and optional `function`/`interval` for in-bucket aggregation, outputting timestamp, metric name, value, and labels together. Keep vector and bucket fields out of group keys, HAVING, and sort keys.
- `sort.fields` lists `variable`, `field`, and `order` (`asc` or `desc`); to sort by a calculated result, use its output alias and omit `variable`. `limit` takes `count` and `offset` and belongs only on the final step (where it can share the step with sorting and grouping). Omitting `limit` applies a default cap of 20,000 rows; use explicit pagination or aggregation for complete results.

Source adapters reject constructs they do not support. Use the complete example below as a query shape and replace placeholders with actual class, field, and relationship names from `schema`.

### Complete example

```json
{
  "problem": "Summarize matching records by category and bounds",
  "answer": {
    "steps": [
      {
        "graph": {
          "patterns": [
            {
              "objects": [
                {
                  "idx": 0,
                  "variable": "record",
                  "class": "record",
                  "conditions": {
                    "properties": {
                      "operator": "logic",
                      "and": [
                        {"field": "status", "operator": "=", "value": "active"},
                        {"field": "reading", "operator": "between", "value": [20, 30]},
                        {"field": "length", "operator": ">", "value": 10},
                        {"field": "name", "operator": "in", "value": ["Example A", "Example B"]},
                        {"field": "label", "operator": "like", "value": "sample"},
                        {"field": "owner", "operator": "is not", "value": null},
                        {"field": "upper_bound", "operator": ">", "value": 0}
                      ]
                    },
                    "text": {"fields": ["description"], "query": "example terms", "operator": "match", "boost": 1.0},
                    "vector": {
                      "properties": {
                        "operator": "logic",
                        "and": [{"field": "feature_vector", "query": "example terms", "topK": 10}]
                      }
                    },
                    "timeseries": {
                      "properties": {
                        "operator": "logic",
                        "and": [
                          {
                            "field": "metrics",
                            "time_range": {"start": "2024-01-01 00:00:00", "end": "2024-01-31 23:59:59"},
                            "conditions": [
                              {"metric": "name", "operator": "=", "value": "example_metric"},
                              {"metric": "value", "operator": ">", "value": 80}
                            ],
                            "asserts": [
                              {"function": "avg", "interval": "1h", "operator": ">", "value": 80},
                              {"function": "max", "interval": "1m", "operator": "<", "value": 80}
                            ]
                          }
                        ]
                      }
                    }
                  }
                },
                {"idx": 1, "variable": "collection", "class": "collection"}
              ],
              "relationship": [{"from": 0, "to": 1, "type": ["record_collection"], "min_hops": 1, "max_hops": 1}]
            }
          ],
          "pattern_logic": "and"
        },
        "output": {
          "to_user": false,
          "save_table": "temp01",
          "fields": [
            {"variable": "record", "field": "id", "as": "record_id"},
            {"variable": "record", "field": "category", "as": "category"},
            {"variable": "record", "field": "lower_bound", "as": "lower_bound"},
            {"variable": "record", "field": "upper_bound", "as": "upper_bound"}
          ]
        }
      },
      {
        "graph": {"patterns": [{"objects": [{"class": "temp01", "variable": "temp01", "idx": 0}]}], "pattern_logic": "and"},
        "output": {
          "to_user": true,
          "fields": [
            {"variable": "temp01", "field": "category", "as": "category"},
            {"variable": "temp01", "field": "lower_bound", "as": "lower_bound"},
            {"variable": "temp01", "field": "upper_bound", "as": "upper_bound"},
            {
              "variable": "temp01",
              "field": "record_id",
              "function": "count",
              "distinct": true,
              "as": "record_count"
            },
            {"expr": "(temp01.lower_bound / temp01.upper_bound) * 100", "as": "bound_percent"}
          ],
          "sort": {
            "fields": [
              {"field": "record_count", "order": "desc"},
              {"variable": "temp01", "field": "category", "order": "asc"},
              {"variable": "temp01", "field": "lower_bound", "order": "asc"},
              {"variable": "temp01", "field": "upper_bound", "order": "asc"}
            ]
          },
          "limit": {"count": 100, "offset": 0},
          "group_by": {
            "fields": [
              {"variable": "temp01", "field": "category"},
              {"variable": "temp01", "field": "lower_bound"},
              {"variable": "temp01", "field": "upper_bound"}
            ],
            "having": [
              {
                "variable": "temp01",
                "field": "record_id",
                "function": "count",
                "distinct": true,
                "operator": ">",
                "value": 5
              }
            ]
          }
        }
      }
    ]
  }
}
```

### Execution results

Run `execute-dsl @query.json`. The backend endpoint takes one DSL object and derives caller identity and domain from credentials. Data rows live at `data[0].answer`, with each row keyed by its output `as` aliases. A Python function calling `query_runtime.query(dsl)` with the DSL dictionary receives the same row array. Preserve nulls and source limits; a capped response includes `truncated: true`, `rowLimit`, and `truncationHint` in `data[0]`. An empty partial result does not establish that no matching objects exist.
