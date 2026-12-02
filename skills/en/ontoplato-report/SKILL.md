---
name: ontoplato-report
description: Deliver evidence-based analysis reports in OntoPlato, run the platform-wide work/report-review.json pre-delivery review and same-objective revisions, and convert an existing report to PPTX when explicitly requested.
compatibility: Markdown reports require no extra runtime binaries; local PPTX rendering requires Node.js 24+ and the full package (scripts/render.cjs and vendor/, available via Ontology Manager export).
---

# Report

This skill governs evidence-based analysis report writing and revision, serves as the single authoritative `work/report-review.json` pre-delivery self-review specification across OntoPlato, and renders an existing report to PowerPoint (`.pptx`) when explicitly requested.

## Runtime and Tooling Notes

Markdown report authoring uses ordinary file and shell tools with no server credentials. On-demand PPTX conversion runs locally from the workspace root via `node <this-skill>/scripts/render.cjs work/slides.json` (offline, no runtime package installation), where `<this-skill>` is the directory containing this `SKILL.md`.

## Report Writing Rules

Write a report when the user explicitly requests one or asks for a PPT based on data or when host instructions define a substantive analysis task as report delivery; simple questions and explicit chat-only requests do not need a report.

- **Paths and artifacts**: Write the report to `outputs/reports/<name>/report.md` and link it in the final reply body; keep drafts and working records in `work/`. Build charts with `ontoplato-chart` and follow `ontoplato-analyst` for dataset reading and evidence citation rules.
- **Organize around business questions**: Do not create one section per queried field. Open with a short decision summary (key finding, scope, material limit, and actionable next step), follow with only the relevant size, structure, distribution, or comparison sections, and close with limitations and recommendations. Place supporting tables and charts next to the findings they back; an optional final evidence appendix may link additional sources actually used, never every retrieved file.
- **Evidence embedding**: Cite only verified datasets and charts that directly support the report's conclusions, preserving units and truncation warnings, embedded via Markdown image syntax `![title](outputs/...)` using workspace-relative `outputs/` paths. Never embed unused files, never place data file paths inside inline code or table text, never invent facts, and never repeat a second full report body in chat.
- **Analytical rigor**:
  - Keep scope, time, units, denominator, and missing coverage beside every affected claim.
  - Separate current populations from historical archives, and people counts from appointment/relationship record counts.
  - Never infer age or structure for one population from another.
  - Never call an assumption-based possible range a confidence interval, or a suspected field meaning a proven fact.
  - Matching a grouped sum to a total establishes reconciliation only, not completeness: explicitly check the null/unknown group before claiming a field is complete, and never infer completeness from a metric name or categories that may omit unknown records.
- **Concise chat summary**: Return a brief summary and the report link—at most three takeaways and one material limitation—relying on the report's source links rather than repeating the full body or appending dataset cards in chat.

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

When the requested deliverables are ready and the `present` tool is available, call `present` with their `outputs/` paths before writing the final reply.

## Revising the Same Objective

For follow-ups or edits targeting the same analysis objective (including shorter summaries or added dimensions):

- **Read first, keep the same path**: Read the existing report and its cited sources before editing. Keep the exact same report path for the same objective, and record the requested change and preserved scope in `work/report-review.json`.
- **Minimal retrieval**: Wording-only revisions require no new retrieval. Scope changes reuse existing data only when it can genuinely select the target population—never relabel all-record counts as current-active figures. Retrieve only the missing subset or dimension while carrying forward unchanged conditions.
- **Maintain coherence**: Keep supported sections, replace superseded claims, and remove obsolete or unused source links; never append a contradictory second conclusion. If a requested addition is unavailable, explain that specific gap and preserve the existing supported report.
- **Reply and existing PPT notice**: Link the updated report once in chat and summarize what changed plus remaining limitations. **Do not regenerate a PPT on a report revision unless explicitly requested; any previous PPT was built from the earlier report, does not auto-refresh, and must not be described as updated.**

## Presentation (PPTX, on Request)

When the user asks for a data analysis and a PPT, gather evidence, write and review the report, and export the deck in the same turn. Deliver both links together without asking the user to approve the intermediate report. If the user only requests the report, briefly mention that it can be turned into a PPT.

> Writing Markdown reports requires no binaries. To render PPTX locally outside the platform, export the full `ontoplato-report` package from the Ontology Manager Skills page (bundling `scripts/render.cjs` and `vendor/`).

When the user explicitly requests PPT, read [references/presentation.md](references/presentation.md) and the full report, write `work/slides.json`, and run:

```sh
node <this-skill>/scripts/render.cjs work/slides.json
```

Keep the existing report path unchanged (do not rename it or create symbolic links) and link the generated `.pptx` beside the report in the final reply body. No extra publish command, second model, runtime package installation, or network access is needed.
