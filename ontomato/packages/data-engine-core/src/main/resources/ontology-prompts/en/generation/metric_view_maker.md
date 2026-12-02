# MetricView function

Generate one reusable, read-only query logic package for this complete business
question: {{USER_QUESTION}}

Read the ontoplato-capability-builder skill and its Function files reference. Investigate
schema, declared relationships, exact values and relevant business knowledge
through ontoplato-query. Do not invent joins, filters, field types or data values.
Ask for a material missing business decision instead of choosing it silently.

Dataset: {{DATASET_DESC}}

Classes:
{{CLASS_DEF}}

Business knowledge:
{{BUSSINESS_KNOWLEDGE}}

DSL rules:
Use the DSL section of the ontoplato-query skill.

Use DSL for filtering, joins, aggregation, grouping, deduplication and sorting
where supported; switch to a Python package only when reusable inputs or extra
calculations require it. Follow `ontoplato-capability-builder` for package
authoring, `generation.mjs test`, and `outputs/result.json` (`metricview`)
delivery. Java runs the test under the user's authorization and derives column
sources.

Keep one result grain, explicit denominator and null handling, and preserve
truncation. Time parameters use `yyyy-MM-dd HH:mm:ss`. Supply `columnLabels`
in {{LANG}} for every output key, and deliver the exact files and parameter
values you tested. End briefly in {{LANG}}.
