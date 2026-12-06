# Manufacturing sample: from an empty domain to analysis deliverables

This tutorial helps administrators install reproducible fictional manufacturing data and guide users through queries, analysis, PPT, dashboards, controlled actions and application building.

## Before you start

- Use a running instance matching this repository's `develop` version and complete [deployment](deployment/install.md).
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

The installer publishes eight read-only metrics and two maintenance actions requiring human confirmation, and creates a sample assistant and three paused scheduled tasks. Reusing the same state file skips completed stages. Baseline for January–November 2026: 2,035 valid orders, net amount CNY 382,568,129.80, gross profit CNY 122,784,267.37, 29 low-stock items and 13 open work orders.

## Step 3: Generate and preserve real deliverables

Run this command to have the configured model query actual data and generate a report, PPT and charts. After the run ends, the installer saves three dashboards using the artifact IDs registered by the platform. It can take several minutes and consumes model quota. Results and layout can vary by model; this is not a static import.

```bash
node examples/manufacturing/install.mjs --url http://127.0.0.1:3000 \
  --state "$HOME/ontoplato-sample/state.json" --experience
```

Open the session link printed by the command and review sources, scope and PPT. Open all three dashboards and confirm that every card loads data. The personal workspace favorites include the sample assistant and relevant entry points, and follow the three dashboards. The manufacturing sample entry in the workspace shows the demonstration sequence again.

## Step 4: Explore with natural questions

All data is fictional with snapshot date 2026-12-06. “This year” means 2026. Full-month comparisons cover January–November; December is incomplete. Ask the sample assistant, then request charts, analysis or export in the same session to preserve evidence.

| Type | Question to ask |
| --- | --- |
| Query | How much did we sell in the first 11 months this year? |
| Query | What was the gross margin in the first 11 months this year? |
| Query | Which region had the highest sales? |
| Query | How much did we sell each month? |
| Query | Which products sold best? |
| Query | Which products are low on stock? |
| Query | Which supplier had the most delays? |
| Query | Which plant had the most high-temperature alerts? |
| Query | Which maintenance orders are still open? |
| Query | How many priority-one work orders are still open? |
| Analysis | East region sales grew. Did profit keep up? |
| Analysis | Which stock issues should we address first? |
| Analysis | Are supplier delays related to stock shortages? |
| Analysis | Which devices need inspection first? |
| Analysis | Summarize business performance and give three recommendations. |

After a report, ask “Turn this report into a presentation.” Check editable text, charts and source notes. After charts, ask “Save these charts as a business dashboard.” For maintenance actions, review the target work order, current values and expected changes. Confirm only when you intend to change sample data; changes invalidate the fixed baseline.

Scheduled tasks start paused. Run one manually on the scheduled tasks page and inspect its execution record and output. Check frequency, timezone and model cost before enabling recurring execution. The static sample does not generate new business data every day.

## Step 5: Build your application

Open application building, create an application and enter the following request. The configured model generates it, and you must validate its preview. The installer does not publish applications automatically.

> Using the published manufacturing sample metrics in this domain, create a Manufacturing Operations Workspace. Include Business Overview, Supply Chain Risk and Maintenance tabs. Show sales, gross margin, low-stock count and open work-order count, plus regional monthly trends, a stock risk table and an open work-order table. Reuse published metrics without recalculating business rules in the browser. Use white backgrounds, dark blue headings, compact cards, clear empty states and charts around 320 pixels tall. Finish the preview first; do not publish.

Check the three tabs, data permissions, loading and empty states, chart heights and consistency with the original metrics, then use the page's publishing flow. Favorite the application in the personal workspace. Keeping generation, review and publishing visible demonstrates application-building capabilities.

## Verification and recovery

`--verify` rereads data and capabilities and exits nonzero on failure. `--experience` checks real report/PPT artifacts and every dashboard card's data request, but content and layout still require visual review. Successful model execution does not establish factual correctness.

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
