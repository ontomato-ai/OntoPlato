---
name: ontoplato-report
description: Deep analysis and reports. Use when the user asks for root-cause analysis (why something changed, what caused it), a multi-angle comparison, an anomaly deep-dive or a comprehensive investigation, or asks for a formal analysis report or a PPT export of one. Plans two to four analysis angles, reuses datasets already in this conversation and retrieves only what is missing, then delivers structured findings in chat or a report file checked with the work/report-review.json self-review. Use ontoplato-analyst for single figures, lists, definitions and short follow-ups, and ontoplato-chart when only a chart is wanted.
compatibility: Markdown reports use ordinary file tools; PPTX generation uses Python 3 standard library, without pip or third-party packages.
---

# Deep Analysis & Report

This skill handles business analysis that needs a multi-angle argument: root causes, comparisons, anomaly deep-dives and comprehensive investigations, plus formal analysis reports and on-demand PPT decks. Follow `ontoplato-analyst` for retrieval, metric reuse and evidence citation, and use `ontoplato-chart` for charts. This skill is also the single authoritative `work/report-review.json` pre-delivery self-review specification across OntoPlato.

## Choose the Deliverable and Where to Stop

Let the user's wording decide the endpoint, without redundant questions or scope creep:

- **Do not use this skill**: Answer single figures, lists, definitions, short follow-ups and explicit chat-only requests directly with `ontoplato-analyst`; stop at `ontoplato-chart` when the user only wants a chart; when the user wants a report kept on a board, tell them to press **Pin to board** on the report preview, a save they confirm themselves.
- **A. Continue a multi-angle analysis in chat**: The user asks for causes, a multi-angle comparison, an anomaly deep-dive or a comprehensive investigation without asking for a report file. Deliver structured findings in the chat reply and write no report file.
- **B. Produce a formal analysis report file**: The user asks for a report, a written document or a PPT, or host instructions define a substantive analysis task as report delivery. Build on the analysis from A, then write, review and present the report:
  - **Report only**: Finish once the report link is delivered. Briefly mention that it can be turned into a PPT if needed; do not build one proactively.
  - **Analysis plus PPT**: Gather evidence, write and review the report, and export the PPTX in the same turn, delivering both links together without pausing for approval of the intermediate report.
  - **Report after an in-chat analysis**: Write the report from the findings and datasets already in this conversation, retrieving only what is missing.
  - **Same-objective revision** and **converting or regenerating a PPT from an existing report (including the **Create PPT** button)**: See "Revising the Same Objective" and "Editable Presentation (PPTX, on Request)".

## Plan the Analysis Angles (A and B)

1. **Plan before retrieval**: State the objective and any population or time scope the user has already set. Choose two to four non-overlapping angles that answer the objective, such as size and totals, structure and shares, ranking and comparison, trend over time, and anomalies or concentration; follow any angle the user names. Decide which question each angle answers.
2. **Reuse before retrieving**: Inspect the `.dataset.json` files already delivered in this conversation (`outputs/agents/<taskId>/`, `outputs/metrics/`) and reuse any whose population, period, grain and completeness cover an angle. Delegate retrieval or run a published metric through `ontoplato-analyst` only for the gaps.
3. **Leave scope decisions to the retriever**: Pass the user's confirmed scope unchanged without inventing new filters or definitions. The retriever determines filters, deduplication, and current population versus historical or inactive records from business knowledge and the data.
4. **Align scope when datasets return**: Verify that population, time, unique identity and denominator are consistent across angles; drop any incompatible comparison or state the difference. Do not expand every available field; a field that is almost entirely missing needs a coverage summary, not a structural analysis.

## Comparison Scope and Reasoning Limits (A and B)

- Strictly separate people counts from appointment/relationship record counts, and current populations from historical archives. Never infer age or structure for one population from another.
- Keep "unknown" distinct from "does not have". Keep scope, time, units, denominator and coverage gaps beside every affected finding.
- Matching a grouped sum to a total establishes reconciliation only, not completeness: explicitly check the null/unknown group before claiming a field is complete, and never infer completeness from a metric name or categories that may omit unknown records.
- Every numeric claim must be reproducible from a dataset or an executable calculation.
- Distinguish supported findings from causal hypotheses; recommendations are proposed actions, not causal proof. A possible range under assumptions is not a confidence interval, and a suspicious category label is a hypothesis to check, not proof of the field's meaning or the cause of a problem.

## When Blocked (A and B)

- When some dimensions are not accessible, data is empty or an upstream call fails once, still deliver the completed analysis and state the specific gap beside each affected finding; for a 403, relay the exact permission it names and follow `ontoplato-permission` for who can grant it; when the domain is confirmed to lack a required business object, field or relationship, follow `ontoplato-query` and hand off to `ontoplato-model-builder` (or the domain's modeling owner if the user lacks modeling rights). Never invent or estimate missing data.
- Empty data, restricted access and one-off errors are not missing platform capabilities and do not warrant product feedback; turn to `ontoplato-feedback` only for a confirmed platform gap or a reproducible product defect verified per `ontoplato-feedback`.

## A. Deliver in Chat

- Answer the objective in one sentence first, then give findings by angle, each with its figure and scope; follow with anomalies and risks, recommended actions with their target and expected effect, and the data still to add or verify.
- Chart comparisons, shares, rankings and changes over time with `ontoplato-chart`, placing each chart right after the finding it shows; embed the backing dataset where exact values matter.
- Follow "Answer and Evidence Citation Rules" in `ontoplato-analyst`: embed only the datasets and charts the answer relies on, never retype dataset rows as tables, and never link a path that no tool returned.

## B. Write a Formal Report

Markdown reports use ordinary file and shell tools without server credentials.

- **Paths**: Write the report to `outputs/reports/<name>/report.md`; keep drafts and working records in `work/`.
- **Structure**: Open with a short decision summary (key finding, scope, material limit and actionable next step). Organize the body by analysis angle, never one section per queried field; then cover anomalies and risks, recommended actions with their target and expected effect, and the data still to add or verify. An optional final evidence list may link sources actually used, never every retrieved file.
- **Charts**: Readers need to grasp a pattern quickly and act on it. Chart comparisons, shares, rankings and changes over time with `ontoplato-chart`, placing each chart next to the finding it shows; keep a table where exact values matter.
- **Evidence embedding**: Cite only verified datasets and charts that directly support the conclusions, preserving units and truncation warnings, embedded via Markdown image syntax `![title](outputs/...)` using workspace-relative `outputs/` paths. Never embed unused files, never place data file paths inside inline code or table text, and never invent facts.

### Pre-Delivery Self-Review (`work/report-review.json`)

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
2. **Evidence strength**: `supported` describes your own self-review, not an independent certification; any host `unverified` diagnostic remains unverified. Do not introduce unsupported generalizations (such as "this is typical of universities" or "all ratios are distorted"); describe only the observed difference and the specific comparison it does not support.
3. **Semantic and causal claims**: When evidence is insufficient, mark the claim `qualified` or `removed` rather than discarding the entire report. Never fabricate data, invent comparisons, or rerun a query merely to make a claim look verified.
4. **Links and consistency**: Verify that every source link resolves to a real workspace file and that chat summary and report body report identical figures and limitations. Never describe this self-review in the final reply as a verified audit, independent validation or proof of correctness.

### Revising the Same Objective

For follow-ups or edits targeting the same analysis objective (including shorter summaries or added dimensions):

- **Read first, keep the same path**: Read the existing report and its cited sources before editing. Keep the exact same report path for the same objective, and record the requested change and preserved scope in `work/report-review.json`.
- **Minimal retrieval**: Wording-only revisions require no new retrieval. Scope changes reuse existing data only when it can genuinely select the target population—never relabel all-record counts as current-active figures. Retrieve only the missing subset or dimension while carrying forward unchanged conditions.
- **Maintain coherence**: Keep supported sections, replace superseded claims, and remove obsolete or unused source links; never append a contradictory second conclusion. If a requested addition is unavailable, explain that specific gap and preserve the existing supported report.
- **Existing PPT**: Do not regenerate a PPT on a report revision unless explicitly requested; any previous PPT was built from the earlier report, does not auto-refresh, and must not be described as updated.

### Editable Presentation (PPTX, on Request)

Run only when the user requests creating or regenerating a PPT. Using the current conversation's complete report and existing datasets, write OOXML directly with the Python 3 standard library to produce a downloadable, editable `.pptx`—**skip `render.cjs`, do not install `pip` or `python-pptx`, and do not depend on Node.js, PptxGenJS, or the ECharts renderer**.

Before building, read the full report and the [presentation guide](references/presentation.md) (which specifies layout, palette, pagination rules, and a complete script example loading `<this-skill>/scripts/ooxml.py`). Compose the slides in `work/build_pptx.py` and run:

```sh
python3 work/build_pptx.py
```

- Preserve the report's statistical scope, sources, chart/dataset coverage, and material limitations. Read original values directly from existing data files without requerying, altering data to fit the layout, or rasterizing slides or charts to images.
- Save the deck beside the report under `outputs/`, keeping the original report path unchanged. Validate the OOXML package, charts, tables, and text layout before delivery, and preview every slide when preview tooling is available to fix overflow or overlap.

### Completion and Chat Reply

The task is complete once the report passes `work/report-review.json` review (and, when a PPT was requested, package validation and visual/layout inspection), every `outputs/` link resolves to a real file, and figures match between the report body and chat summary.

- When the `present` tool is available, call `present` with the requested `outputs/` deliverables to open the preview on the right before writing the final reply.
- In the final reply give only the main finding, one link to the report (plus the PPT if requested), at most three key takeaways and one material limitation. Rely on the report's source links rather than repeating the full report body or appending dataset cards in chat. After a revision, summarize what changed and the remaining limitations.
