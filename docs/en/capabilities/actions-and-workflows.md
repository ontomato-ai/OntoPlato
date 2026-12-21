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
- **File parameters (`TYPE_FILE`)**: write Actions default to a 500 MiB per-file limit (measured in raw file bytes), configurable at deployment level via `ACTION_FILE_MAX_MIB` and optional `ACTION_FILES_TOTAL_MAX_MIB` in `.env` by recreating `data-engine` (see [Configure OntoPlato](../deployment/configuration.md)). Uploaded files stream to the workspace relative path `_uploads/<paramName>/<sanitizedName>` for that execution only and are cleaned up when execution finishes; for large files, read in chunks in Python to stay within sandbox memory limits.
- **Upload to the ontology knowledge base**: a write Action can call `query_runtime.knowledge_upload(file_path, metadata, idempotency_key, wait=False)` to upload one `TYPE_FILE` input. The path must be the current execution's staged `_uploads/` path; metadata must include at least `space_id` and `title`, and `idempotency_key` should remain stable across retries. The host calls the knowledge upload service with the current caller's identity; knowledge-space contribution permission and upload limits still apply. Action code does not read or forward caller credentials. The helper returns the background processing result by default; pass `wait=True` to wait for ingestion to finish. Action sandbox trials do not expose this upload capability, preventing writes to a live knowledge space.
- **Read an existing attachment** with `query_runtime.readVectorFile(className, attrName, objectId, fileId)` in a Python Action or read Function. All four arguments are required. Choose the attachment in the vector attribute and use the last segment of its `path`, including the stored suffix, as `fileId`. The caller needs row visibility and detail access to the attribute. The file must still be attached to that object in the current domain or trial sandbox. The helper returns the original bytes through an internal channel without requiring egress approval. The file must fit in execution memory.
- **Outbound & private-network access boundary**: actions execute inside a network-isolated sandbox. Code calling external or private-network HTTP/HTTPS services must honor the runtime-injected proxy environment variables (`HTTP_PROXY` / `HTTPS_PROXY`) and be allowed by domain, IP, or CIDR rules under **System settings → Connections → Sandbox egress** (private IPs outside the deployment's own container subnets also require `allowPrivateNetworks: true` at deployment level; the deployment's own container subnets, loopback, link-local, cloud metadata addresses, and single-label internal hostnames remain permanently blocked). Do not explicitly disable proxies in action code (for example `urllib.request.ProxyHandler({})`, `requests` `trust_env = False`, or `proxies={}`), as the platform does not perform transparent interception for direct connections; rules without HTTP method filters forward HTTPS verbatim over `CONNECT`, preserving private CA certificate verification in action code.
- **Verify the write result**: after a successful submission, open **Object browser**, locate the target object, and verify that the fields or status were actually updated.

## Define and handle workflows

- **Orchestration and activation (process administrator)**: an Agent with the `process_admin` capability creates and changes `ontomato.workflow.v2` definitions through `skills/en/ontoplato-workflow-admin/SKILL.md`. **Ontology manager → Capabilities → Workflows** shows the published or draft directed graph, opens node and transition details, and publishes a draft; this release does not provide a full graph editor.
- **Flow structures**: sequence, conditional and default routing, parallel branches and joins, business rework and loops, timer waits, human WorkItem deadlines, subflow boundaries, one person, a role pool, all role members, input-row expansion, upstream-outcome expansion, and all/any/quorum/percentage completion. A business `rejected` result follows a backward transition in the same Run; it is not a failed Run; when a human WorkItem passes its node deadline, the system records `timed_out`, closes unhandled items, and continues along the timeout transition.
- **Work items instead of one assignee field**: a node declares eligibility and completion policy, while the runtime creates independent WorkItems. Each person, object row, or upstream outcome has its own submission, artifacts, assignment, and history, so a review node can wait until a set of WorkItems finishes.
- **One handling model for people, services, and Agents**: people handle WorkItems with their own credentials; service nodes use their declared execution identity; an Agent can select a human assignee, perform a WorkItem directly, or pause in `waiting_input` and resume from its original Agent session. Starting a workflow—whether manually or through a task trigger—uses one shared rule governed by the starting step's admission (including the implicit `domain_member` role); when advancing to the next node, role, principal, and any-member assignment all resolve candidates under Praxis service authentication without borrowing the current operator's member-directory permission.
- **Auto-generated inbox and record-detail metrics**: when a workflow defines a `runContract`, every activation (including reactivation) automatically generates or refreshes two system MetricViews—`我的待办 · <workflow name>` (my to-do items) and `单据详情 · <workflow name>` (record detail), which display with Chinese prefixes even in the English UI—for data Q&A and personal boards, and opens their `USE` permission to domain members (actual visible records and fields remain constrained by data permissions and step roles; to tighten access, adjust data permissions or workflow roles rather than manually revoking `USE` on these two MetricViews). Generation requires the domain's embedding model to be ready; if generation cannot complete (for example because no embedding model is configured), the workflow still activates and lists the exact reason in the activation notice.
- **Day-to-day handling (business operator)**: operators sign in with their own accounts to view to-do items and handle approvals directly in the default Assistant (external Agents follow `inbox` and `decide-item` in `skills/en/ontoplato-workflow-operator/SKILL.md`). To-do items are governed solely by Praxis WorkItems; the auto-generated "my to-do items" MetricView is for data Q&A and personal boards.
- **Workflow execution plane (Praxis) prerequisites and current boundaries**:
  - Running real workflow executions requires enabling the optional **Praxis** service on the site (set `COMPOSE_PROFILES=praxis` in `.env`; a single instance serves all provisioned domains on the site; when disabled, triggers that start workflows record the failure reason in execution history without affecting other features).
  - All business read/write APIs on the execution plane enforce caller credentials (`tk` or `X-API-Key`) and domain membership. Active WorkItems, node instances, transitions, artifacts, and Agent executions are recorded in a per-domain ledger; business-object status and assignee fields are optional projections, and ledger facts decide whether a Run continues.
  - Workflow and Trigger maintenance pages explain definitions and runs; they are not definition-writing surfaces. The Trigger page keeps read-only definitions, run history, and enable/disable. Creation, modification, and deletion use the `process_admin` Skill/API.
  - Unattended execution exchanges a domain and subject for an internal credential and never stores a platform user password. A temporarily unavailable downstream dependency does not terminate the whole Praxis service.

### Recover an interrupted human decision

If a human WorkItem remains `running` after its handler stops, an ordinary tick does not replay its Action: the downstream write may already have committed. First reconcile the business result and confirm that the Action can safely repeat with the same Run and WorkItem identifiers.

The original actor can then call `POST /runs/:runId/work-items/:workItemId/decide` with their own current domain credential and the saved decision, adding `retryInterrupted: true`:

```json
{"decider":"alice","verdict":"approve","comment":"accept original work","retryInterrupted":true}
```

The retry must preserve the saved decider, verdict, and comment exactly. Admission waits for the Run execution lock and rechecks the current actor and eligibility. An interrupted `running` human item returns to `submitted` in its active node, retaining its ID, input, and decision; `work-item.retry-requested` records the previous attempt. The next execution increments the attempt normally and uses the original caller-registration and Case authorization path. An already `submitted` decision resumes without another decision event; an already completed or rejected item returns unchanged without executing again. Failed or cancelled items and closed nodes cannot be reopened. No flag means the existing decision behavior is unchanged.

This is an explicit recovery operation for a repeat-safe Action, not a guarantee that arbitrary Actions execute exactly once. Do not repair a WorkItem by editing the ledger or executing its Action outside the workflow.

<a name="schedule-work"></a>

## Schedule task triggers

Click **Task triggers** in the sidebar, or open **Ontology manager → Capabilities → Task triggers** (both show the same read-only definitions and run history).

1. **Check the source**: a Trigger can be schedule, manual, or event based. Event ingress supports HTTP, Kafka, RabbitMQ, ActiveMQ, and platform domain/Agent signals; HTTP and MQ use the same CloudEvents 1.0 message.
2. **Check the activation target**: it can be an action, workflow, application capability, or AgentMailbox. The Trigger executor and the workflow business requester may differ; the Workflow keeps the real requester and checks the Trigger executor against the same starting-step admission rule used for manual starts.
3. **Inspect and enable/disable**: the maintenance page shows the definition, source, target, parameters, execution identity, next run, and history. Published definitions can be enabled or disabled, but not created, edited, or deleted here. A `process_admin` Agent changes definitions through the Skill/API.
4. **Manual run and history**: users with trigger `USE` permission and target permission can run once manually, and the run records the actual caller. Use Trigger history and the corresponding Workflow Run ledger as the authoritative outcome; result email is best-effort.

MQ brokers and credentials belong to the user side and are configured under the Trigger's `ingress.kind`. The product supplies protocol adapters and does not deploy Kafka, RabbitMQ, or ActiveMQ brokers.

The HTTP event ingress requires a login token or API Key by default, and the caller needs `USE` permission on the Trigger. After setting `ingress.access` to `public` and giving `ingress.maxPerMinute`, callers can deliver events to `POST /api/data-query/platform/triggers/{triggerId}/events` without signing in: the platform runs them as the Trigger executor, so they can do no more than the executor is permitted to, and the response contains only the run id `id` (equal to the CloudEvent `id`) and `status`. Exceeding the per-minute limit returns `429` (`RATE_LIMITED`), and a body exceeding this ingress limit (64 KiB by default, adjustable via `ingress.maxEventKiB` up to 65536 KiB) returns `413` (`EVENT_TOO_LARGE`). Publishing a Trigger without sign-in requires the trigger management change permission (`trigger.lifecycle.change`); create a dedicated executor member for the endpoint and grant it only the minimal permissions needed to start the target.

If you are upgrading from an older release with existing schedules, complete the offline conversion before upgrading—see [Upgrade existing schedules to unified task triggers](../deployment/platform-schedules-upgrade.md).
