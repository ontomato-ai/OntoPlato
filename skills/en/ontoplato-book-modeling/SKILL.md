---
name: ontoplato-book-modeling
description: "Use when the user wants a whole book (a novel, monograph, textbook, and so on) read in full and turned into a queryable, traceable structured model, for example \"model the characters, events, and relationships in this book\" or \"make this book queryable by character and plot\": precise properties, property-specific source evidence and meaningful analysis. Deliver an ontology Excel, a readable Markdown guide and, when requested, a matching OntoPlato import handoff package. Hand off table creation, loading and deployment to ontoplato-model-builder; not for ordinary book summaries or reviews."
---

# Book Modeling

Explain what makes this book distinctive through a sourced, queryable model. A standard full delivery produces **one ontology Excel, one readable Markdown design guide and one matching OntoPlato import package** from the same accepted version. This skill covers the path from source text to the accepted ontology and import handoff package; it ships no scripts, CLI or historical catalogues.

## Choose the requested scope

Match the requested milestone instead of forcing platform import or deployment steps on users who only want book modeling. Stop at the requested milestone and report ontology acceptance, import readiness and deployment separately.

| User goal | Action and completion basis |
| --- | --- |
| First backbone and samples | Complete the scoped read, derive the smallest useful model, populate a small connected set of real source-backed samples and demonstrate a central query, contrasting case and meaningful unknown. Continue automatically if full extraction is already authorized. |
| Deliver workbook and design guide | Complete coverage checks and default local analysis, then export the ontology Excel and Markdown guide using [Workbook, guide and final checks](references/deliverables.md). |
| Prepare an OntoPlato import handoff | Derive the synchronized `ontoplato/` handoff package from the same accepted version as the final Excel and run the bidirectional checks in [OntoPlato mapping and handoff package](references/import-handoff.md). Take target adapter rules from `ontoplato-model-builder`; if prerequisites are missing, leave import readiness pending. |
| Live import, schema changes and deployment | Hand off to `ontoplato-model-builder`. This skill does **not** connect data sources, create business tables, replace an ontomap, upload resources or run platform queries, does not vendor `ontomato.mjs` or `application.yml`, and never reports generated files as completed deployment. |
| Follow-up, new properties or local repairs | Reuse a reliable completed read and the immediately preceding published export, making minimal faithful edits while preserving stable IDs and user edits (§6). |

## OntoPlato: work through one ontology

OntoPlato is an ontology platform: it describes a domain and uses that shared meaning to connect data and answer questions.

| Concept | Meaning |
| --- | --- |
| Class and object | A class describes an object type; an object is one instance, identified by its primary-key value. |
| Attribute | A named property with a type and business meaning. Display names and descriptions explain a field; they do not replace its technical name. |
| Relationship | A directed connection with one meaning, such as Character **belongs to** Faction. Direction is part of the meaning. |
| ontomap | The machine-readable definition of classes, attributes, relationships and their data mappings. It describes the data; it is not the records themselves. |
| Evidence | Exact source passages and property-specific links identifying support, contradiction or context, with attribution and limits. |
| Analysis | A sourced judgment about a record: conclusion, reason, limits and method. It is data, not commentary kept outside the workbook. |

Maintain **one accepted ontology** across Excel, the guide and OntoPlato. The final Excel is the authoritative import specification: classes, properties, records, IDs, relationships, evidence, analysis and uncertainty must correspond 1:1. Explicit naming and lossless storage conversions may differ (see [OntoPlato mapping and handoff package](references/import-handoff.md)); import must not silently add, omit or change meaning.

## Prerequisites

- The authoritative book files and the requested milestone.
- One recording language for names and prose, confirmed once per project (reuse it directly when already clear from the request; reading can still start while the language choice is pending).
- Import preparation needs the target adapter's confirmed format and `ontoplato-model-builder` guidance; actual deployment also needs OntoPlato and an authorized data source. Reading and modeling can proceed independently; ask only for missing details needed to resolve sample mappings.

## 1. Establish scope and read

- Identify the authoritative source, edition, volumes and requested milestone. Apply the confirmed recording language consistently while preserving original quotations and stable IDs.
- Preserve the original source and its hash. Check completeness, encoding/OCR, chapter order and meaningful material such as notes, tables and images. Record necessary normalization and unreadable content. Freeze the prepared text with stable chapter/paragraph locators; changed text requires affected span checks.
- Read the entire declared scope continuously from the beginning for an initial ontology, a redesign that replaces its central modeling questions, or an explicit fresh read or independent fresh verification. Collect provisional observations, then finalize the model. Summaries, search hits and old databases cannot substitute for this pass.
- Track reading separately from extraction; resume interruptions at the saved location. For follow-ups, new properties, local repairs and exports, reuse a reliable completed pass and existing data while reviewing affected source passages and dependencies. Read newly added source scope fully. For source changes, review changed passages and dependencies; reread the full scope when changes cannot be bounded reliably or prior reading coverage is unreliable. Never claim reused reading was newly performed.

## 2. Derive the smallest useful model

Start with a few book-specific questions and source-supported mechanisms, distinctions or transformations. Explain their centrality and how actual fields and directed joins answer the questions. For nonfiction, preserve the book's concepts, arguments, premises, objections, methods and reported observations. Do not impose a stock narrative catalogue or universal Event class.

Export only classes/properties that answer a book question, connect records, qualify an answer or verify evidence. Keep extraction decisions, review status, repair history and ID migration logs in the existing project review. Carry their substantive findings into the appropriate facts, relationships or judgments.

Keep one authoritative schema/dictionary:

- **Class:** name, plain definition, what one row represents, identity/boundary and membership rules, nearby exclusions, source examples and why this book needs it.
- **Property:** exact owner/key, question and meaning, value kind (fact, attributed claim, interpretation, derived or structural), type/cardinality, relevant vocabulary/unit, source cues, filling and missing-value rules, scope and evidence requirements. Check material rules on contrasting source cases; avoid generic boilerplate.
- **Reference:** endpoint classes/keys, direction, cardinality and qualifiers. Name the connection as a meaningful statement: source → relationship phrase → target. Define polymorphic discriminators and predicate-specific endpoint constraints.

Prefer properties or typed references on the correct scoped object. Create a separate relationship or assessment class only when independently varying occurrences, viewpoints, periods or methods require their own identity; explain what existing properties cannot preserve. Column count alone is not a reason.

Split parts or phases only when both a source-supported boundary and an independently useful distinction exist. Keep classification, composition, participation, ownership and membership distinct. Parent/subclass memberships share canonical identities and satisfy inherited rules; do not count them as separate occurrences. Apply consistent grain to comparable cases.

Make important filters, changes and joins structured; incidental context can remain supported prose. Preserve uncertainty, native quantities/units and time precision. Separate occurrence time from reporting time, attributed belief from established fact, intention from execution, capability from use, and immediate outcome from final objective. Later revelations do not give characters earlier knowledge. Do not invent reciprocal links, causal continuity, unnamed identities or considered alternatives.

Before bulk population, fix stable text primary keys; if the task includes an OntoPlato import package, check the connected sample against [OntoPlato mapping and handoff package](references/import-handoff.md) and resolve required structural adaptations in the workbook model before scaling.

## 3. Keep evidence inside the ontology

Every final workbook and imported ontology includes **Evidence Passage** and **Evidence Support** as actual classes, with localized display names allowed.

An Evidence Passage identifies a complete contextual paragraph or contiguous paragraph group in the source, reconstructed from segments when necessary. Preserve exact wording, punctuation, whitespace, paragraph boundaries, source identity and locators. Reuse the same span rather than duplicating it. Declare its content as `vector`, while storing the complete original text in Excel; this does not generate or upload embeddings. Never substitute a summary, clipped quote or invented text. Split oversized spans at paragraph boundaries; if a single paragraph still exceeds cell capacity, use ordered, nonoverlapping segments retaining its source/paragraph ID and character offsets. Link supports to the complete logical passage, keep all segments in Excel, and verify their reassembly from exported cells exactly matches the source.

Each Evidence Support row identifies its own ID, target class/record, exact target property, passage, support role and necessary qualification (such as time, claimant or particular value). Leave the property blank only for a genuinely whole-record assertion. Distinguish support, contradiction and context: a record-level passage link does not prove every property, and context is not positive support.

Review each material value against full passages for identity, attribution, timing, scope and meaning. Evidence that someone made a claim does not establish the claim's truth. Where speech is modeled, preserve speaker continuity, nested quotation and speech/thought distinctions; account for relevant expression candidates without inventing turns at each paragraph break. Noncontiguous spans need an explicit assembly rule.

Preserve this many-to-many evidence model through import: a property may have multiple support rows, and a passage may support multiple targets. Keep each support's ID, target property/value, passage, role and qualifiers. Never replace these classes with one `evidence_id` per object; table or upload limits require a faithful mapping or unresolved import status.

## 4. Include meaningful analysis by default

Ontology creation and full extraction include source-grounded local analysis unless the user requests factual-only work. Do not wait for another analysis prompt. Explain choices, mechanisms, tradeoffs or limits beyond paraphrasing facts; general class-design explanations do not substitute for analysis of actual records.

For each substantive class, identify useful analytical questions and their eligible scope. If analysis adds no value or lacks support, give a class-specific reason. If the question is handled elsewhere, identify the owning class/property and a demonstrated record or query. A repeated blanket exclusion is insufficient; separate analysis columns are not compulsory for every class.

Each accepted judgment must retain its **conclusion, case-specific reason, material assumptions/limits, precise target/property, applicable method and qualified evidence** in the workbook. Document shared methods once in visible property metadata; retain record-level method distinctions only when they affect interpretation. Keep multiple dimensions' reasons distinguishable and use the appropriate time/viewpoint. Preserve disagreement and unknowns; do not turn an attributed interpretation into an unqualified fact.

Numerical scores are optional. Use them only when degrees answer a meaningful question and evidence supports that precision. Analytical scores use the full **0–100** range, with every integer available rather than a few permitted anchors. Define the construct, comparison scope, endpoints, intermediate guidance, source cues and unknown handling; justify each value. Unknown is null, not zero or 50. Preserve source numbers in native units. Derived results declare inputs, formula, counting unit, denominator and missing-value handling; do not average incompatible dimensions or force a distribution.

## 5. Review coverage and completion

Use one compact project review, linked to definitions and evidence. For each central question or pattern, record the representation, query path, tested records, findings and limits. Distinguish **schema expressibility, sample population, extraction coverage and analytical coverage**. Record semantic verdicts from full-context source review; never infer “reviewed”, “supported” or zero pending from field presence, evidence existence, valid IDs or default flags. Unreviewed values remain pending.

**First backbone:** after full reading and before bulk population, present the scoped questions, classes/properties and connected source-backed examples to the user. Demonstrate a central query, a contrasting case and a meaningful unknown when available, using saved sample rows. Normally include 3–4 real instances per included class and the evidence/targets needed for closed joins; explain genuine scarcity, never invent or split records for a quota. Report **full first read / sample-populated backbone**; additional population may remain pending, but missing central demonstrations, unsupported values, essential missing analysis and broken joins block acceptance. Continue automatically if full extraction is authorized unless the user requests a review pause.

**Full extraction:** revisit the source systematically under the accepted model. In the project review, record reviewed/excluded/pending dispositions and corresponding records for every paragraph, including reviewed paragraphs that yield no records.

Apply these checks to the declared milestone:

1. **Verify blanks and their explanations.** Read relevant full passages, surrounding context, later clarifications and neighbouring fields. Check claims such as “not stated” or “no later occurrence” against the property's source/time scope, including aliases and related records. If prose supplies a missing structured value, reconcile it; create a supported target when necessary. Rejecting existing targets or writing an explanation does not prove absence. Source silence, inapplicability and genuine uncertainty may remain blank; retain concise, case-specific explanations of material blanks inside Excel. Document shared filling rules and blank conventions once in property metadata.
2. **Audit populated properties.** Reconcile material factual, attributed and analytical values by property as supported, qualified or unresolved, with counts and retrievable records in the existing review. Verify property-specific evidence supports the exact value, direction, role, time and attribution; valid IDs and exact quotations alone do not. Structural IDs and fixed metadata need no artificial citations; derived values require traceable inputs and methods.
3. **Reconcile records.** Compare structured fields, descriptions and related records, including repeated reports, later appearances, changed knowledge, outcomes and group/member counts. Check declared identity/grain and phase/viewpoint boundaries, not just unique IDs; check reference direction and target role, not just existence. Resolve contradictions or retain genuinely conflicting source claims with attribution.
4. **Test from source-derived expectations.** Select additional cases from every volume or substantive division, including a contradicting or near-miss case and legitimate unknowns. Independently establish expected values, targets, roles, state/time and claim boundaries from full source context before comparing with saved rows; never copy expected answers from the extraction. Execute property queries and actual joins against the delivered workbook; retrieving prepared prose does not demonstrate a join. Investigate unexpected agreement and uneven filling rates; counts are not proof.
5. **Close the affected scope.** For each defect, record the affected scope, correction and recheck result in the same review. Review the affected property/batch and downstream dependencies, then rerun earlier failed cases. Repairing one example or adding rows does not close the batch.

Check **analytical coverage independently**: selected questions, eligible records, completed/pending judgments and justified exclusions. Reconcile counts with retrievable records. Retrieve conclusions, reasons, limits, methods and source support; verify reasoning is case-specific and supported, rather than merely nonempty.

**Ontology acceptance gate (always):** record pass, pending, fail or justified not-applicable separately for **structure/export (see [Workbook, guide and final checks](references/deliverables.md)), source/extraction coverage and analytical coverage**, with checked scope, results and remaining issues. Declare the milestone complete only when every applicable gate passes. Known omissions, unsupported material claims and unchecked material blanks block completion; verified uncertainty does not. Sample acceptance is not full extraction, and extraction completion cannot close pending analysis. New defects reopen the affected gate.

**Report import readiness and deployment acceptance separately:** **Import readiness** holds only when the saved package passes the Excel correspondence checks in [OntoPlato mapping and handoff package](references/import-handoff.md) with no unresolved mappings. **Deployment acceptance** requires `ontoplato-model-builder` to complete the authorized import, read back the model/data/evidence for reconciliation and verify the declared central questions. Creating files alone cannot establish deployment.

## 6. Continue without rebuilding

For follow-ups, test the current model/data first. Distinguish missing population, missing query, schema limitation and source uncertainty; make the smallest faithful change. Compare retained IDs and assertion meanings with the **immediately preceding published export**, including IDs first issued there. Persist newly allocated IDs independently of row/sort order; retire changed identities with explicit mappings instead of reassigning or reusing IDs. Preserve user edits and history, documenting changed meanings or language. Recheck affected evidence, definitions, queries and guide examples together. Existing project layouts need no migration merely to follow this skill.

When an import package or deployed ontology exists, recheck correspondence in [OntoPlato mapping and handoff package](references/import-handoff.md) after affected changes, including name mappings, keys, relationship endpoints and evidence bindings. Record migrations explicitly; preserve stable object identities.

While work remains, keep a short `CONTINUE_HERE.md` with source/pass, accepted versus draft work, versions, next location, unresolved issues and latest checks. Reuse existing review files instead of creating parallel registries.

Invoking the skill does not authorize unrelated project changes, delegation, uploads or background work.

## On-demand references

- Read [Workbook, guide and final checks](references/deliverables.md) when exporting the ontology Excel, writing the readable Markdown design guide (includes the full guide template), or running final delivery checks.
- Read [OntoPlato mapping and handoff package](references/import-handoff.md) when generating the `ontoplato/` handoff package, running bidirectional 1:1 checks, or handing off to `ontoplato-model-builder`.
