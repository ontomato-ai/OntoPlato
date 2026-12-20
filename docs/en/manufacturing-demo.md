# From business data to trusted action: an OntoPlato introduction

The sample data, ontology labels, capabilities, and generated reference files are in English. Monetary amounts use USD. The fictional values are defined in dollars without an exchange-rate conversion.

Use a manufacturing business question to learn how to organize data into an ontology, reach evidence-backed conclusions and preserve definitions and actions as reusable capabilities. Manufacturing is the exercise context; the same path applies to other businesses.

## What you will accomplish

The experience follows one question: **Is growth healthy, and which issues need attention first?** Finish with an answer whose sources you can inspect and a metric or business entry point you can use again. Complete the five steps first, then extend into reports, applications or automation as needed. You do not need to visit every module.

OntoPlato makes one business model available to people, agents and applications, with centrally managed definitions and permissions. Look for these four ideas rather than memorizing menus:

| Core idea | Evidence to observe |
| --- | --- |
| Understand data through business objects and relationships | Orders connect to customers, lines and products; work orders connect to devices and alerts |
| Make answers verifiable | Formal datasets, sources, execution records, scope and limitations |
| Preserve experience as capabilities | Business knowledge captures terminology and definitions, metrics capture repeatable calculations, and actions capture controlled writes |
| Serve different entry points with the same rules | Chat, object details, personal boards and applications reuse the ontology and capabilities under the current identity's permissions |

## Choose your starting point

**Explorers with an existing sample domain**: obtain its account from an administrator and start with step one below. Allow roughly 15–20 minutes for a first walkthrough, plus model execution time. Start read-only, then decide whether to perform writes or publish an application.

**Administrators preparing the environment**: first complete “Administrator setup: before you start,” “Prepare an isolated sample domain” and “Install capabilities and verify” later on this page. The package supplies exercise data, ontology, knowledge, metrics and actions so explorers can observe how they work together. These are not automatic conclusions the platform produces for arbitrary businesses. Real modeling and governance still require review.

All sample data is fictional, with snapshot date **2026-12-06**. “This year” means 2026, and full-month comparisons cover January–November. Confirm the current domain after signing in to avoid applying sample definitions to another project.

## Experience step 1: Understand data through business objects

Open **Ontology manager → Facts** and inspect the attributes and relationships of `sales_order`, `customer`, `order_line` and `product`. Then open **Object browser**, select an order and inspect its details and related objects.

Observe which object owns the order date, status and amount, why one order has several lines, and why customer region cannot stand for plant region. Read the definitions of valid orders, gross margin and order-line deduplication in **Facts → Business knowledge**.

**Done when**: you can distinguish counting orders from counting order lines and locate the relevant definition. Relationships support tracing and business understanding; a relationship alone does not establish causation. Modeling defines semantics over existing data without automatically changing source tables.

<a id="step-4-explore-with-natural-questions"></a>

## Experience step 2: Ask a question and inspect its evidence

Open **Agent platform**, select the manufacturing sample assistant and ask:

> How were sales and gross margin in the first 11 months of 2026?

Open the formal dataset cited in the answer. Check order scope, units, rows, columns and sources, and inspect available execution records. The baseline is **2,035 valid orders**, net amount **USD 382,568,129.80**, gross profit **USD 122,784,267.37**, and aggregate gross margin around **32.09%**.

Continue in the same session:

> East region sales grew. Did profit keep up?

Check whether the answer separates observed changes in the business mix from unproven causes. Sales growth and lower gross margin can coexist without proving that discounts or supplier delays caused the change.

**Done when**: you can trace the answer back to actual data and explain the period, denominator and limitations. The platform can reuse published metrics or formally rerun an ad hoc retrieval recipe under the current identity. Model prose can still misread data; execution receipts and asynchronous quality checks do not guarantee a correct conclusion.

## Experience step 3: Understand how an answer becomes a lasting capability

Open **Ontology manager → Capabilities → Metric Views** and locate the DEMO core business metric for January–November. Inspect its referenced function, code explanation, output fields and publication status, then compare its definition with the dataset. This metric was supplied by the installer, not automatically created by the question you just asked.

**Done when**: you understand that the next question with the same scope can execute a published metric instead of reinventing the calculation. Business knowledge explains meaning, functions implement calculations, and MetricViews provide business context and reusable entry points. Inspect references before changing a shared function.

To explore discovery and reuse further, use a preset agent allowed to delegate to the Data retrieval agent and ask “Which products sold best?”, specifying ranking by product net sales. Observe whether it reuses a metric or creates an ad hoc recipe. Only qualifying results may produce a pending candidate asynchronously. **Candidate creation, review and publication are separate stages.** No candidate does not mean the query failed. See [Query and metrics](capabilities/query-and-metrics.md).

## Experience step 4: Act within permission and confirmation boundaries

In **Object browser**, inspect `work_order` and choose one awaiting assignment. In **Capabilities → Actions**, inspect the DEMO action that starts a maintenance work order: its target, preconditions and expected change. Understand the difference between recommending a device inspection and changing a work-order status.

To try a real write, give the assistant the actual selected work-order ID:

> Start handling this work order, but let me confirm the change first.

Review the target, current status, expected in-progress status and scope, then use the page's human confirmation flow. Return to the same object and refresh to verify its actual state. Cancel confirmation if you only want to observe the process. Writes change sample data and may invalidate the fixed baseline.

With the required viewing permission, open **Permission management → Members → current member details** to inspect effective permissions and their sources. Ask an administrator to help if this entry is unavailable. Successful administrator execution does not demonstrate ordinary-member access. To compare roles, have an administrator prepare a restricted explorer account using [Identity and access](capabilities/identity-and-access.md), then retest the same object or metric. The installer does not supply this permission comparison.

**Done when**: you can explain who executes, what they may access, when confirmation is needed and how to verify a write. Both agents and pages are subject to server-side authorization; hidden buttons and prompts are not access controls.

<a id="step-5-build-your-application"></a>

## Experience step 5: Bring capabilities into daily work

Choose a deliverable that fits your work: a personal board for recurring trend reviews, object details for device-specific work, an application for a team workflow, or a report or PPT for communicating findings. These reuse business capabilities and should not implement separate definitions.

For a first experience, continue from the existing answer:

> Chart these metrics as a business trend.

Press **Pin to board** on the chart result and create a new "Business trends" board tab; open that tab in Personal workspace, inspect its source metrics and current data, and reopen it to confirm reuse. An administrator can also run “Prepare observable deliverables” below to prepare observable results.

To try application building, open **App builder**, create an application and enter:

> Build a manufacturing workspace with business trends, stock risks and open work orders. Reuse the published metrics in this domain and finish the preview first.

Review metric sources, numbers, permissions, loading and empty states before deciding whether to publish through the page flow. The installer does not build or publish applications automatically. Changing the entry point should not change ontology definitions or authorization.

**Done when**: you can use the same business capability through a saved entry point after leaving the conversation. That is the end of this introduction; the number of files generated is not the success criterion.

## Explore further according to business needs

| Your next business need | Capability to explore | What to verify |
| --- | --- | --- |
| Communicate findings to colleagues | Ask “Turn this report into a presentation” in the same session | Reuse evidence and retain scope, limitations and sources |
| Detect stock or work-order risks periodically | Inspect a paused sample task and run it manually first | Execution identity, timezone and result records; a static snapshot does not gain new data daily |
| Turn handling steps into a business process | Explore [Actions and workflows](capabilities/actions-and-workflows.md) | Optional Praxis runtime, step permissions and human approvals; no workflow is preinstalled |
| Customize a device or order interface | Compose [Configurable Object Views](capabilities/object-views.md) | Reuse the current object, relationships, metrics and actions |
| Let external agents use the same business model | Connect through [Interfaces](reference/interfaces.md), API or MCP | Domain identity, capability grants and row/column permissions; external entry points do not bypass governance |
| Replace the sample with your own business data | Connect and map objects using [Model and data](capabilities/model-and-data.md) | Keys, relationships, missing coverage, real definitions and permissions; replace sample assumptions incrementally |

<a id="before-you-start"></a>

## Administrator setup: before you start

- Use a running instance matching this repository's version and complete [deployment](deployment/install.md).
- Run commands on the deployment server with Node.js 24+, Python 3 and a Docker CLI that can access PostgreSQL. Replace the container name; Data Engine connects through `postgres:5432` by default, or use `--db-host`.
- A platform super administrator creates the isolated domain. Configure working chat and embedding models in that domain afterward. Model credentials are not distributed.
- Installation state contains generated account credentials, database passwords and runtime IDs. Keep it outside the repository and do not share or commit it. Password input is hidden.

## Step 1: Prepare an isolated sample domain

Run from the repository root. The installer creates a separate domain, database user and database, then imports 11 object types, 14 relationships and 8,400 records. Existing business domains are not overwritten.

```bash
export ONTOMATO_USERNAME=superAdmin
read -s ONTOMATO_PASSWORD
export ONTOMATO_PASSWORD
node examples/manufacturing/install.mjs --url http://127.0.0.1:3000 \
  --state "$HOME/ontoplato-sample/state.json" --create-domain \
  --db-container ontoplato-postgres-1 --prepare-only
```

Read `domainName`, `admin.username` and `admin.password` in the private `state.json`, sign in to that domain, and configure chat and embedding models in model settings. Do not paste these credentials into questions.

## Step 2: Install capabilities and verify

Continue after the sample domain models work. `--approve-knowledge` means you have read and approved the ten fictional rules in `examples/manufacturing/assets/knowledge.json`. Without it, knowledge remains pending review.

```bash
node examples/manufacturing/install.mjs --url http://127.0.0.1:3000 \
  --state "$HOME/ontoplato-sample/state.json" --db-container ontoplato-postgres-1 \
  --approve-knowledge
node examples/manufacturing/install.mjs --url http://127.0.0.1:3000 \
  --state "$HOME/ontoplato-sample/state.json" --verify
```

The installer publishes eight read-only metrics and two maintenance actions requiring human confirmation, and creates a sample assistant and three paused scheduled tasks. Reusing the same state file skips completed stages. Baseline for January–November 2026: 2,035 valid orders, net amount USD 382,568,129.80, gross profit USD 122,784,267.37, 29 low-stock items and 13 open work orders.

<a id="step-3-generate-and-preserve-real-deliverables"></a>

## Optional: Prepare observable deliverables

Run this command to have the configured model query actual data and generate a report, PPT and charts. After the run ends, the installer pins the charts and datasets to three personal boards using the artifact IDs registered by the platform. It can take several minutes and consumes model quota. Results and layout can vary by model; this is not a static import or a prerequisite for the core experience.

```bash
node examples/manufacturing/install.mjs --url http://127.0.0.1:3000 \
  --state "$HOME/ontoplato-sample/state.json" --experience
```

Open the session link printed by the command and review sources, scope and PPT. Open the three sample board tabs in Personal workspace and confirm that every card loads data. The personal workspace favorites include the sample assistant and relevant entry points, and the three sample boards come first among its tabs. The “From business data to trusted action” workspace entry shows the experience path again.

## Verification and recovery

`--verify` rereads data and capabilities and exits nonzero on failure. `--experience` checks real report/PPT artifacts, that every pin passed the platform's verification and that the three sample boards are available, but content and layout still require visual review. Successful model execution does not establish factual correctness.

Database import creates new tables in a transaction and does not clear existing tables. If this stage is interrupted, the installer refuses to overwrite the existing database. Ask an administrator to inspect the private state and database, or choose a new state path for a new domain. If domain creation was committed but its response was lost, or a schedule stage completed only partly, inspect server records before retrying. After a forced process termination, remove a leftover `.lock` only after confirming no installer is running.

Reset by installing into a new domain. Confirm the scope before deleting old domains, databases, accounts or artifacts; the installer performs no implicit cleanup. Preserve old sessions and results to compare model or version changes.

## Distribution and extension

The build command produces an offline directory containing data, installer, Skill, bilingual tutorials and reference report/PPT, plus a SHA-256 manifest. Reference files are explicitly labeled as offline references, not newly generated user results.

```bash
node examples/manufacturing/build.mjs /tmp/ontoplato-manufacturing
node --test examples/manufacturing/sample.node-test.mjs
```

Give the directory to the deployment administrator, or obtain matching source from GitHub. Inside the package, run `node install.mjs` with the same arguments above. Use the sample Skill through the [skills guide](capabilities/agents-and-skills.md) to explain the experience and business adaptation; it does not store credentials or replace installation and statistical verification.

When adapting to real business, recheck primary keys, joins, missing coverage, metric definitions and permissions. Customer region differs from plant region; inventory demand differences only support screening; work-order downtime can overlap; correlation does not prove causation.
