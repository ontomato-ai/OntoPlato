# Workbook, Design Guide and Final Checks

Read this reference when exporting the ontology Excel workbook, writing the companion Markdown design guide, or running final delivery checks. Apply these rules alongside the modeling method, evidence model and acceptance gates in `SKILL.md`.

## 1. Excel workbook specification

Use one sheet per accepted class, including evidence classes and any declared parents/subclasses. Each data row is an instance and each column a property. **Relationship Map is the sole non-class sheet**, using the confirmed recording language's equivalent name if needed. It maps every declared reference, including unpopulated variants, qualified/polymorphic endpoints and inheritance mappings: source class/property → relationship phrase → target class/property, with cardinality and qualifiers. Instance facts belong in class records.

| Row | Contents |
|---|---|
| 1 | Canonical property names matching the schema |
| 2 | Datatypes, including `vector` for original passage content |
| 3 | Short definitions and necessary method/interpretation guidance |
| 4 onward | Accepted instances; null remains blank |

Freeze the first three rows, wrap prose and use readable widths. Preserve IDs/source strings as text and numerical/boolean types correctly. Never interpret source text beginning with `=` as a formula. Give scalar references clickable targets and collections a clear sheet/key lookup; document lossless array/object serialization. Do not filter metadata rows as instances or truncate evidence/reasons. Keep duplicate views and helper tables outside the workbook.

## 2. Markdown design guide specification

Write for someone unfamiliar with the schema and chat. Localize and adapt the [Markdown guide template](#markdown-guide-template) below:

- Open with the purpose, why this book fits the chosen lens and concrete questions. Introduce recognizable examples before technical terms; put counts and process details later.
- Explain important choices as **book phenomenon → modeling choice → useful question**, including what separate relationship/assessment rows mean and why needed.
- Work through a central question using readable names, a supported finding, the connections that reveal it and remaining uncertainty. Then give minimal real IDs/fields for locating records, accepted reasoning and full evidence.
- Include a compact inline fenced Mermaid diagram using actual classes and labelled directed relationships. Label partial views and distinguish inheritance from composition.
- **After the diagram, include a table of every accepted class:** object class | plain-language explanation of one record | **all properties in exact Excel column order**. Include evidence/analysis classes. Explain shared ID/blank conventions once and identify the relationship map separately as a non-class sheet. Keep the explanatory prose and worked example.
- Give short navigation instructions, source/milestone and material limits. Report reading, extraction and analysis separately; distinguish supported unknowns from unfinished work. Keep detailed audits internal.

## 3. Final checks

Apply the usefulness test to every exported class/property; remove bookkeeping-only content. Check keys, types, vocabularies, cardinalities, references, inheritance/identity, relevant cycles, exact evidence spans and analytical support. Compare exported class sheets, headers, types, IDs and values with the accepted data; reconcile the Markdown inventory and relationship map with the workbook. Walk an actual central query through records → property-specific support → full source, including analysis and a meaningful unknown when available. Inspect workbook presentation; preview Mermaid when a renderer is available and state any rendering limitation. Read the guide independently for clarity.

Use these results in the ontology acceptance gates. Preserve earlier releases and deliver the workbook, guide and any requested import package together with their exact milestone, material changes and remaining limits. Successful export does not establish source, analytical or deployment acceptance.

## Markdown guide template

Use the following outline for the companion guide. Replace its placeholders with book-specific content. State ontology acceptance, import readiness and deployment separately.

````markdown
# {{Book title}} — Ontology design guide

{{Purpose, why this book fits the chosen lens, and concrete reader questions.}}

[Open the ontology Excel]({{Workbook filename}})

## Why these objects and properties

{{Recognizable book examples → design choices → useful questions.}}

## A worked example

{{Question, situation, supported finding, connections and uncertainty. Follow with minimal actual IDs/fields for finding the evidence and analysis.}}

## How the model connects

{{Inline fenced Mermaid diagram of the explained path, with actual classes and labelled directed relationships.}}

## Objects and properties

| Object class | What one record represents | All properties in Excel column order |
|---|---|---|
| {{Class}} | {{Plain-language explanation}} | {{Complete ordered property list}} |

{{Shared ID/blank conventions; identify the relationship map as a non-class sheet.}}

## How to use the workbook

{{Entry point and short path through records, property support and full passages.}}

## OntoPlato handoff

{{Package location, the 1:1 Excel/OntoPlato mapping and necessary storage conversions; import readiness, deployment status and any unresolved prerequisites.}}

## Scope and limits

{{Source, milestone, separate reading/extraction/analysis coverage, remaining work and material uncertainties. Distinguish facts from analysis and explain scoring if used.}}
````
