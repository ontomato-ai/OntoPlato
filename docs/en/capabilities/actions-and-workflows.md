# Actions and workflows

Read this page to write to business objects, orchestrate approvals or business processes, or schedule tasks to run automatically on a timetable.

## How the three execution capabilities differ

| Capability | What it is for |
| --- | --- |
| Action | Performs one permission-controlled business operation on a specified business object (such as create, update, change status, or upload attachments) |
| Workflow | Uses nodes and transitions to express sequence, branches, rework, parallelism, per-item work, and human/service/Agent handling while managing drafts and the active version |
| Task triggers | Starts actions, workflows, application capabilities, or AgentMailbox from a timetable, a manual request, or an external event; external events use CloudEvents |

Under **Ontology manager → Capabilities → Capability Map**, you can view the full relationship graph across principals, roles, actions, workflows, task triggers, MetricViews, Functions, and skills on a single screen.

## Run an existing action

Before starting a write, confirm the target domain and the specific object to operate on. An external Agent can use `skills/en/ontoplato-workflow-operator/SKILL.md` in this repository to find the actions the current identity may execute and the submission entry point. Always submit as the caller's own identity; never borrow someone else's credentials to bypass authorization.

- **Read/write authorization boundary**: an action code package (unified multi-file structure with `main.py` entry point, supporting `TYPE_FILE` file parameters) locks its write scope through code interpretation upon publishing; at execution time, reads follow the executor's own data permissions, while writes are authorized by the published write scope and action execution permission.
- **Verify the write result**: after a successful submission, open **Object browser**, locate the target object, and verify that the fields or status were actually updated.

## Define and handle workflows

- **Orchestration and activation (process administrator)**: an Agent with the `process_admin` capability creates and changes `ontomato.workflow.v2` definitions through `skills/en/ontoplato-workflow-admin/SKILL.md`. **Ontology manager → Capabilities → Workflows** shows the published or draft directed graph, opens node and transition details, and publishes a draft; this release does not provide a full graph editor.
- **Flow structures**: sequence, conditional and default routing, parallel branches and joins, business rework and loops, timer waits, subflow boundaries, one person, a role pool, all role members, input-row expansion, upstream-outcome expansion, and all/any/quorum/percentage completion. A business `rejected` result follows a backward transition in the same Run; it is not a failed Run.
- **Work items instead of one assignee field**: a node declares eligibility and completion policy, while the runtime creates independent WorkItems. Each person, object row, or upstream outcome has its own submission, artifacts, assignment, and history, so a review node can wait until a set of WorkItems finishes.
- **One handling model for people, services, and Agents**: people handle WorkItems with their own credentials; service nodes use their declared execution identity; an Agent can select a human assignee, perform a WorkItem directly, or pause in `waiting_input` and resume from its original Agent session.
- **Auto-generated inbox and record-detail metrics**: when a workflow defines a `runContract`, every activation (including reactivation) automatically generates or refreshes two system MetricViews—`我的待办 · <workflow name>` (my to-do items) and `单据详情 · <workflow name>` (record detail), which display with Chinese prefixes even in the English UI—for data Q&A and dashboards, and opens their `USE` permission to domain members (actual visible records and fields remain constrained by data permissions and step roles; to tighten access, adjust data permissions or workflow roles rather than manually revoking `USE` on these two MetricViews). Generation requires the domain's embedding model to be ready; if generation cannot complete (for example because no embedding model is configured), the workflow still activates and lists the exact reason in the activation notice.
- **Day-to-day handling (business operator)**: operators sign in with their own accounts to view to-do items and handle approvals directly in the default Assistant (external Agents follow `inbox` and `decide-item` in `skills/en/ontoplato-workflow-operator/SKILL.md`). To-do items are governed solely by Praxis WorkItems; the auto-generated "my to-do items" MetricView is for data Q&A and dashboards.
- **Workflow execution plane (Praxis) prerequisites and current boundaries**:
  - Running real workflow executions requires enabling the optional **Praxis** service on the site (set `COMPOSE_PROFILES=praxis` in `.env`; a single instance serves all provisioned domains on the site; when disabled, triggers that start workflows record the failure reason in execution history without affecting other features).
  - All business read/write APIs on the execution plane enforce caller credentials (`tk` or `X-API-Key`) and domain membership. Active WorkItems, node instances, transitions, artifacts, and Agent executions are recorded in a per-domain ledger; business-object status and assignee fields are optional projections, and ledger facts decide whether a Run continues.
  - Workflow and Trigger maintenance pages explain definitions and runs; they are not definition-writing surfaces. The Trigger page keeps read-only definitions, run history, and enable/disable. Creation, modification, and deletion use the `process_admin` Skill/API.
  - Unattended execution exchanges a domain and subject for an internal credential and never stores a platform user password. A temporarily unavailable downstream dependency does not terminate the whole Praxis service.

<a name="schedule-work"></a>

## Schedule task triggers

Click **Task triggers** in the sidebar, or open **Ontology manager → Capabilities → Task triggers** (both show the same read-only definitions and run history).

1. **Check the source**: a Trigger can be schedule, manual, or event based. Event ingress supports HTTP, Kafka, RabbitMQ, ActiveMQ, and platform domain/Agent signals; HTTP and MQ use the same CloudEvents 1.0 message.
2. **Check the activation target**: it can be an action, workflow, application capability, or AgentMailbox. The Trigger executor and the workflow business requester may differ; the Workflow keeps the real requester and uses the Trigger executor credential for admission.
3. **Inspect and enable/disable**: the maintenance page shows the definition, source, target, parameters, execution identity, next run, and history. Published definitions can be enabled or disabled, but not created, edited, or deleted here. A `process_admin` Agent changes definitions through the Skill/API.
4. **Manual run and history**: users with trigger `USE` permission and target permission can run once manually, and the run records the actual caller. Use Trigger history and the corresponding Workflow Run ledger as the authoritative outcome; result email is best-effort.

MQ brokers and credentials belong to the user side and are configured under the Trigger's `ingress.kind`. The product supplies protocol adapters and does not deploy Kafka, RabbitMQ, or ActiveMQ brokers.

If you are upgrading from an older release with existing schedules, complete the offline conversion before upgrading—see [Upgrade existing schedules to unified task triggers](../deployment/platform-schedules-upgrade.md).
