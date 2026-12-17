---
name: ontoplato-report
description: Write and revise evidence-based analysis reports for substantive analytical tasks, run the platform-wide work/report-review.json pre-delivery self-review, and export an editable PPTX when explicitly requested. Use ontoplato-analyst for simple Q&A, ontoplato-chart for standalone charts, and ontoplato-dashboard for dashboards.
compatibility: Markdown reports use ordinary file tools; PPTX generation uses Python 3 standard library, without pip or third-party packages.
---

# Report

This skill governs evidence-based analysis report writing and revision, serves as the single authoritative `work/report-review.json` pre-delivery self-review specification across OntoPlato, and renders an existing report to an editable PowerPoint (`.pptx`) when explicitly requested.

## When to Use and Where to Stop

- **When to use**: Use this skill when the user explicitly asks for an analysis report or a data-backed PPT, or when host instructions define a substantive analysis task (such as an overview, status assessment, structural comparison, or governance report) as report delivery.
- **When not to use**: Use `ontoplato-analyst` directly for simple Q&A, single figures, definitions, or explicit chat-only requests; stop at `ontoplato-chart` when the user only wants a chart; use `ontoplato-dashboard` for dashboard management.
- **Stop at the user's requested deliverable (no redundant pauses or scope creep)**:
  - **Report only**: Write the report, complete the `work/report-review.json` review, and deliver the report link. Briefly mention that it can be turned into a PPT if needed; do not proactively build a PPT.
  - **Analysis plus PPT**: Gather evidence, write and review the report, and export the PPTX in the same turn, delivering both links together **without pausing to ask the user to approve the intermediate report**.
  - **Same-objective report revision**: Edit the existing report at the same path and update `work/report-review.json`; do not regenerate an existing PPT unless explicitly requested.
  - **Convert or regenerate PPT from an existing report (including the Make PPT action)**: Read the full report and existing datasets and generate the `.pptx` directly without rewriting the report or requerying data.

## Report Writing and Citation Protocol

Markdown reports use ordinary file and shell tools without server credentials.

- **Paths and handoffs**: Write the report to `outputs/reports/<name>/report.md` and link it in the final reply body; keep drafts and working records in `work/`. Build charts with `ontoplato-chart` and follow `ontoplato-analyst` for dataset reading and evidence citation rules.
- **Organize around business questions**: Do not create one section per queried field. Open with a short decision summary (key finding, scope, material limit, and actionable next step), follow with only the relevant size, structure, distribution, or comparison sections, and close with limitations and recommendations. Place supporting charts and tables next to the findings they back; an optional final evidence appendix may link additional sources actually used, never every retrieved file.
- **Evidence embedding protocol**: Cite only verified datasets and charts that directly support the report's conclusions, preserving units and truncation warnings, embedded via Markdown image syntax `![title](outputs/...)` using workspace-relative `outputs/` paths. Never embed unused files, never place data file paths inside inline code or table text, never invent facts, and never repeat a second full report body in chat.
- **Analytical rigor**:
  - Keep scope, time, units, denominator, and missing coverage beside every affected claim.
  - Strictly separate current populations from historical archives, and people counts from appointment/relationship record counts.
  - Never infer age or structure for one population from another.
  - Never call an assumption-based possible range a confidence interval, or a suspected field meaning a proven fact.
  - Matching a grouped sum to a total establishes reconciliation only, not completeness: explicitly check the null/unknown group before claiming a field is complete, and never infer completeness from a metric name or categories that may omit unknown records.

## Pre-Delivery Self-Review (`work/report-review.json`)

This section is the single authoritative pre-delivery review specification across OntoPlato. Before linking a finished report, read it back in full and check every claim that drives its conclusion, recording a brief working log in `work/report-review.json` (an internal working record, not a user-facing deliverable):

```json
{
  "report": "outputs/reports/<name>/report.md",
  "scope": "...",
  "claims": [
    {
      "claim": "...",
      "sources": ["outputs/...dataset.json"],
      "calculation": "...",
      "finding": "supported|qualified|removed",
      "reason": "..."
    }
  ],
  "changes": ["..."]
}
```

The review must satisfy every check below:

1. **Numbers and recomputation**: Every numeric headline must name its source population, time, and denominator. Recompute derived figures from the actual files with executable arithmetic and record the expression and result in `calculation`. Check missing values, truncation, and duplicate identities before treating a count as people or using a table for population-wide shares.
2. **Evidence strength**: `supported` describes your own self-review, not an independent certification; any host `unverified` diagnostic remains unverified. Do not introduce unsupported generalizations (such as "this is typical of universities" or "all ratios are distorted"); describe only the observed difference and the specific comparison it does not support. Recommendations are proposed actions, not causal proof.
3. **Semantic and causal claims**: Distinguish direct evidence from assumptions or hypotheses. When evidence is insufficient, mark the claim `qualified` or `removed` rather than discarding the entire report. Never fabricate data, invent comparisons, or rerun a query merely to make a claim look verified.
4. **Links and consistency**: Verify that every source link resolves to a real workspace file and that chat summary and report body report identical figures and limitations. Never describe this self-review in the final reply as a verified audit or proof of correctness.

## Revising the Same Objective

For follow-ups or edits targeting the same analysis objective (including shorter summaries or added dimensions):

- **Read first, keep the same path**: Read the existing report and its cited sources before editing. Keep the exact same report path for the same objective, and record the requested change and preserved scope in `work/report-review.json`.
- **Minimal retrieval**: Wording-only revisions require no new retrieval. Scope changes reuse existing data only when it can genuinely select the target population—never relabel all-record counts as current-active figures. Retrieve only the missing subset or dimension while carrying forward unchanged conditions.
- **Maintain coherence**: Keep supported sections, replace superseded claims, and remove obsolete or unused source links; never append a contradictory second conclusion. If a requested addition is unavailable, explain that specific gap and preserve the existing supported report.
- **Reply and existing PPT notice**: Link the updated report once in chat and summarize what changed plus remaining limitations. **Do not regenerate a PPT on a report revision unless explicitly requested; any previous PPT was built from the earlier report, does not auto-refresh, and must not be described as updated.**

## Editable Presentation (PPTX, on Request)

Run only when the user requests creating or regenerating a PPT. Using the current conversation's complete report and existing datasets, write OOXML directly with the Python 3 standard library to produce a downloadable, editable `.pptx`—**skip `render.cjs`, do not install `pip` or `python-pptx`, and do not depend on Node.js, PptxGenJS, or the ECharts renderer**.

Before building, read the full report and the [presentation guide](references/presentation.md) (which specifies layout, palette, pagination rules, and a complete script example loading `<this-skill>/scripts/ooxml.py`). Compose the slides in `work/build_pptx.py` and run:

```sh
python3 work/build_pptx.py
```

- Preserve the report's statistical scope, sources, chart/dataset coverage, and material limitations. Read original values directly from existing data files without requerying, altering data to fit the layout, or rasterizing slides or charts to images.
- Save the deck beside the report under `outputs/`, keeping the original report path unchanged. Validate the OOXML package, charts, tables, and text layout before delivery, and preview every slide when preview tooling is available to fix overflow or overlap.

## Completion and Chat Reply

The task is complete once the report passes `work/report-review.json` review (and, when a PPT was requested, package validation and visual/layout inspection), every `outputs/` link resolves to a real file, and figures match between the report body and chat summary.

- When the `present` tool is available, call `present` with the requested `outputs/` deliverables before writing the final reply.
- Keep the final chat reply concise: at most three key takeaways, one material limitation, and the actual link to the report (plus the PPT if requested). Rely on the report's source links rather than repeating the full report body or appending dataset cards in chat.
