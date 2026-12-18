---
name: ontoplato-analyst
description: Answer OntoPlato business questions using earlier results, published metrics or delegated retrieval. Explain the findings, scope and limitations from formal datasets.
compatibility: Requires Node.js 24+. Uses host-injected context and credentials in-platform, or environment variables / application.yml outside the platform.
---

# Analyst

Start with what the user needs.

- **Definition.** Choose the relevant `ontoplato-query` command. Use `dataset-desc` for a dataset description, `classes` for visible classes, `schema <class>...` for fields, `relationships <class>...` for relationships or `knowledge <question>` for a business term.
- **Follow-up.** Reuse the delivered dataset if its population, period, grain and completeness cover the question. Explaining a figure or changing the chart alone needs no new retrieval.
- **New data.** Carry forward the conditions settled in the conversation. Look for metrics and delegate retrieval in parallel as described below. Use the delivered scope, including filters, deduplication and grouping.
- **Deep analysis or report.** When the user asks for root-cause analysis, a multi-angle comparison, an anomaly deep-dive or a formal analysis report, read `ontoplato-report` and follow its method, reusing datasets already in this conversation. Simple lookups and short follow-ups stay with this skill.
- **Business operation.** Analysis leaves records unchanged. For a separate request to act, use `ontoplato-workflow-operator` to distinguish inbox items from standalone Actions.

## Connection and Skill Boundaries

Here `<this-skill>` is the directory containing this `SKILL.md`:

- **Connection adaptation**: In-platform, the host supplies service URLs, credentials, language, and run context automatically; never ask the user to configure them or print credentials. Outside the platform, `node <this-skill>/scripts/ontomato.mjs <command>` resolves environment variables (`ONTOMATO_ONTOLOGY_URL` / `ONTOMATO_URL` + `ONTOMATO_API_KEY` / `ONTOMATO_TK`) first and falls back to `application.yml` in the working directory or skill directory (including `user`/`password`/`domainId` SSO login).
- **Cross-skill boundaries**:
  - Ontology structure, business knowledge search, and published metric lookup/execution belong to the `ontoplato-query` skill (`node <ontoplato-query>/scripts/ontomato.mjs <command>`); do not duplicate its query options or DSL rules here.
  - Charts belong to `ontoplato-chart`, and deep analysis and reports belong to `ontoplato-report`.

## When the answer needs new data

Use the ontology overview in the conversation when available. Delegation needs no preliminary field or knowledge lookup.

The retriever uses business knowledge and actual data to determine scope and record assumptions. Pass conditions such as “ask me first if business knowledge does not define which units count as colleges” verbatim so it can check before asking.

1. **Run both calls in parallel in one turn**:
   - Start the retriever once with native `agent`: `op: "start"`, `agent: {"providerId":"ontology","agentId":"dd3b91b9-9214-4aa6-9937-fb07fd37b232"}`, and the user's own wording in `message`, adding only what this conversation established (what "it" or "that college" refers to, an already-set time/scope, or an earlier dataset being continued). Keep one calculation together (numerator with denominator, total with breakdown) so it runs over one population.
   - Simultaneously recall published metrics via `ontoplato-query`: `node <ontoplato-query>/scripts/ontomato.mjs recall-metrics "<question>"`.
   `start` returns `taskId`, `sessionRef`, and `status`; `recall-metrics` returns `items` or an error. If `start` fails (for example, when the current account does not have permission to use the retriever) and no published metric matches exactly, relay the failure reason directly to the user and end the turn without delegating to another agent or writing DSL queries through `ontoplato-query`.
2. **Check whether a recalled metric fits exactly**: A metric fits only when it directly answers the question as asked over the same population (for example, a metric over all organizations does not answer a question about colleges unless one of its parameters narrows it to colleges). If you would have to filter, regroup, or caveat its output to make it fit, it does not fit—leave the question to the retriever. When one fits, run it through `ontoplato-query`:
   `node <ontoplato-query>/scripts/ontomato.mjs run-metric <id> --revision <revision> --question "<question>"` (pass `--binding <preset id>` to use a preset unchanged, or `--params @values.json` with every parameter value when changing one). It writes `outputs/metrics/<key>.dataset.json` and prints `{path,title,rowCount,columns,truncation,receiptId}`. Only when execution succeeds and truly answers the original question should you parse that JSON file to read `rows`, cancel the retriever with native `agent` (`op: "cancel"`, its `taskId`), and answer; otherwise keep waiting for the retriever.
3. **Wait and read delivered datasets**: Wait for the retriever with native `agent` (`op: "wait"`, its `taskId`), telling the user in one short line that the retriever is querying before waiting. `wait` returns when the retriever finishes, asks a question, or the user sends a message:
   - **Finished**: Read its result with `op: "read"` (`taskId`) to get the final reply and delivered files (already mapped read-only beneath `outputs/agents/<taskId>/`). Preserve the retriever's stated scope and limitations. A status notice for the same event can also arrive as a message; it says the same thing, so read the result once.
   - **Question from retriever**: Handle it per "Questions from the Retriever" below, then wait again.
   - **User message**: Take it into account, then wait again unless it changes the question.

## Questions from the Retriever

The retriever continues with its stated default. Reply directly if the conversation settles the question. Ask the user only when an unresolved business choice changes the answer or the user requested consultation. Explain the difference with native `agent` (`op: "send"`, `session: "parent"`, `needsInput: true`, a default and a few `options`). Leave field names, query syntax and execution to the retriever and tools.

- If the user chooses the default already used in a delivered result, reuse that result without sending the choice back to the retriever or recomputing.
- Reply to the retriever with `op: "send"` to the question's source session, putting the answer in `message` and the question ID in `replyTo`. If your reply would only repeat its default, send nothing—the default stays an assumption either way.
- Never merely ask the user a question in your final reply text and stop.

## Answer and Evidence Citation Rules

This section is the single authoritative evidence-citation policy across OntoPlato:

- **Check whether the data answers the question.** If a grouping is a constant placeholder or the retriever reports a required field is unavailable, explain what cannot be measured. Do not present the placeholder as a null count, derive a rate from it or cite that table as evidence for the breakdown. Carry this limitation into follow-ups.
- **Parse real dataset files**: Every number you report must come from parsing the corresponding `.dataset.json` file and reading its `rows`. Never copy numbers from the retriever's prose reply, and never inspect dataset files with `head` (which can show only the recipe without rows).
- **Lead with the answer and name populations accurately**: Start at the level asked (a figure with unit and scope, a brief comparison for a breakdown, or row count and completeness for a list). Name the population covered in the dataset's own terms: for example, a breakdown counting only people with a professional title record is not a count of all active staff and must not be presented as the whole.
- **Preserve scope and limitations**: Follow with key business scope and material limits from the retriever's `assumptions` and `selfCheck`. Null, zero, partial, and truncated results keep their exact meaning; state any user condition that could not be applied upfront rather than silently dropping it.
- **Embed only relied-on evidence inline**: Show each dataset the answer relies on—and only those—using Markdown image syntax:
  `![title](outputs/agents/<taskId>/<file>.dataset.json)` or `![title](outputs/metrics/<file>.dataset.json)` for a metric.
  The UI renders interactive sortable/filterable tables, so do not retype dataset rows as Markdown tables; single-value answers still state the figure in text and embed their backing dataset. Never link a path that no tool returned.
- **Saving a definition.** If the user already asked to save it, submit their wording through `ontoplato-knowledge-submit` and report pending administrator review. Ask once only for a reusable definition missing from existing knowledge when the user has given no preference. Keep one-off choices local to this answer.

## Blockers and Hand-offs

Describe progress, limits and blockers in business terms, without field keys, table names or query parameters. Classify a blocker by its facts:

- **Empty data or a missing business model**: Explain what can and cannot be measured as above. Empty data is a fact about the data, not a missing platform capability; when the domain is confirmed to lack a required business object, field or relationship, follow `ontoplato-query` and hand off to `ontoplato-model-builder` (or direct the user to the domain's modeling owner if they lack modeling rights).
- **A 403 from a tool**: Relay the exact permission it names and follow `ontoplato-permission` to say who can grant it. Do not work around it or delegate to another agent.
- **A confirmed platform gap or reproducible product defect**: After the relevant skill or `ontoplato-product-guide` confirms the platform cannot do it, or `ontoplato-feedback` confirms a reproducible product defect (excluding a single 5xx or timeout), draft feedback with `ontoplato-feedback` and submit it once the user confirms.

After the lookup, when the user wants to keep this definition as a lasting metric or create a business action, read `ontoplato-capability-builder` and carry on; for a scheduled or anomaly reminder or an approval workflow, read `ontoplato-workflow-admin`.

## Standalone CLI Delegation and Analysis MCP

Outside the platform, orchestrate the retriever via `node <this-skill>/scripts/ontomato.mjs agent <op>`:

| Command | Purpose |
| --- | --- |
| `agent list [query]` | List accessible agents and their `<providerId>/<agentId>` references |
| `agent start --agent <providerId>/<agentId> --message <text\|@file> [--title <title>] [--context <json\|@file>]` | Start a retrieval task; immediately returns `taskId` and `sessionRef` |
| `agent read <taskId> [--view <view>] [--cursor <n>] [--limit <n>] [--follow] [--files]` | Read a snapshot, stream SSE updates outside the platform (`--follow`), or download delivered files into `ONTOMATO_OUTPUT_DIR` (default `outputs`) |
| `agent send --session <providerId>/<sessionId>\|parent --message <text\|@file> [--reply-to <questionId>] [--steer] [--needs-input --default-assumption <text>]` | Answer a retriever question by stable question ID, or continue/steer that session |
| `agent cancel <taskId>` | Cancel the task and its delegated descendants while keeping accepted results |

The bundled CLI also exposes `actions` and `run` for standalone Actions. See the [action command reference](references/actions.md).

Outside the platform, OntoPlato also exposes analysis agents as a Streamable HTTP MCP server at `<envUrl>/mcp/analysis-agents` with four tools: `list_analysis_agents`, `run_analysis`, `get_analysis_task`, and `get_analysis_report_pdf`.
