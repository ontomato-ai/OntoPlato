# Taxis

The Taxis team owns this independent organization service. A private caller submits versioned work commands and reads authorized projections. Taxis owns goals, plans, assignments, deliverable revisions, acceptance decisions and follow-up. External runtimes own their runs. Retire the service after a successor has taken over active obligations, confirmed external effects and preserved the decision history.

## Local Docker

Run from this directory with Docker Compose v2 and OpenSSL.

- `sh local.sh up` builds the Node 24 service, starts PostgreSQL 16, migrates the local domain and listens on loopback port 18710. Override TAXIS_PORT in the local .env when needed.
- `sh local.sh check` runs strict type checking and the Vitest suites in a container. Each suite provisions and drops a fresh, randomly named test domain in the Compose database. The mandatory adapter and autonomous workflow cases are checked individually in the JSON result. Test adapters provide deterministic results on the runner.
- `sh local.sh down` stops the local stack and preserves its database volume.

First use generates local credentials in the ignored .env file. Keep that file with the database volume. The one-shot migration container uses the database owner. The running service uses the scoped runtime role. The separate reader can select only the published Taxis views. Each deployment serves one configured domain, with an isolated schema and database roles.

## Private contract

`GET /health` checks database readiness. The versioned routes require a trusted service caller with the local bridge bearer key and `X-Taxis-Domain`. For project operations the caller must supply the verified member ID in `X-Taxis-Actor`. These headers are a service-to-service trust boundary. Give the caller a trusted host and keep the bridge key out of browsers. The development listener binds to loopback. The service rejects preview contexts.

| Route | Result |
| --- | --- |
| GET /v1/catalogue | Contract version, JSON Schemas for public command payloads, available readers, view fields and attribute-free relationships. Merge only the managed definitions into the domain catalogue. |
| GET /v1/projects | Projects visible to the current member, including current revision. |
| GET /v1/projects/:projectId/:reader | Project revision and rows. Readers include GoalProgress, PlanImpact, MyAssignments, WorkReadiness, ReviewQueue, DecisionHistory, CoordinationQueue and CoordinationItems. |
| POST /v1/commands | A committed command receipt. Include schemaVersion 1, a new UUID commandId, commandName and payload. Include projectId and expectedRevision after creation. Retry a lost response with the identical envelope and actor. |
| POST /v1/conversations | Run migrations through `015_project_conversation.sql`. List, read or append private project chat turns for the current member. Appending a suggestion leaves the project revision unchanged. A confirmed action uses the turn ID as its command ID. |
| POST /v1/details | Read a single `review`, `delivery`, `plan`, `issue` or `evidence` by project and record ID. The bridge checks both rows. Taxis checks current project membership and the role or assignment for that record. Current review text and digest use the governed review view. |
| POST /v1/executors | With `purpose: "delivery"`, check the SubmitDeliverable scope, current assignee, round and input validity. Return permitted inputs, outstanding outputs and feedback for rework. Draft generation has its own grant and uses only selected inline inputs. |

Start with CreateProject. Declare members, an objective and a unique projectKey. The creator holds the owner role. A PM saves a complete draft through SavePlanDraft, proposes its draftId and draftRevision, then the owner approves its planId and contentDigest. The full HTTP journey in [the integration test](backend/test/http-journey.test.ts) includes feedback, rework, review, delegation and close. An operation with a stale revision returns 409. Re-read the project and explicitly reconsider the change. An unavailable member or operation returns 403. Check the response code before displaying a result.

A task has one assignee and one independent reviewer. An input slot refers to a producer and item or a versioned evidence key. Each item has a single approved purpose. A replacement plan declares inherit, withdraw or replace for every previous work key. Inheritance requires an unchanged contract and inherited producers. Replacing a producer requires reconsidering its consumers. Newly introduced tasks use fresh keys.

## Execution resources

Run the migration service through `011_goal_control.sql` before upgrading. The private adapter registry preserves existing aliases, grants and bindings. Back up the domain alias and `TAXIS_BRIDGE_KEY` with the database. Credentials are encrypted per domain and bound to the endpoint or execution identity. After rotating the bridge key, enter external tokens again and resave native grants.

- Each integrated domain exposes one built-in agent adapter and one built-in workflow adapter under **System settings → Connections → Execution adapters**, even with an empty `TAXIS_EXECUTORS`. Discovery uses the current operator’s platform permissions. On an explicit grant the data engine prepares a background credential for the chosen member. Taxis validates the resource through the trusted `TAXIS_PLATFORM_URL` and verifies the member and domain on dispatch. Each member can have separate resources under the same adapter.
- Administrators with `taxis.executors` can add multiple named HTTPS Hermes and gateway instances. Register resources and grant projects separately on each. A disabled instance blocks its resources. Keep endpoints stable for in-flight work and create a new instance to change destinations. Omit a token when editing to preserve it. Operator-defined profiles continue to work.
- The project resource directory checks the project scope of the relevant Action and requires owner or PM membership. The owner uses `SetRuntimeBinding` with `{actor,adapter,agentRef}` for a default or `{actor,mode:"manual"}` to clear it. Register new gateway refs first. Previously bound gateways keep working.
- Omit a task’s `execution` to inherit the member default. Use `{"mode":"manual"}` for human work or `{"adapter":"connection","agentRef":"alias"}` for a node override. A workflow also requires the matching `workflow` contract below. New workflow registrations are node-only. Legacy server-defined aliases can still serve old bindings. Changing a node requires replacing its contract and affected consumers. Overrides do not change the review or messaging identity.

## Agent gateway

To preconfigure gateways, set TAXIS_EXECUTORS to a JSON object keyed by adapter name in the service environment. Each value supplies a trusted gateway url and token. Bind an agent to an existing member with SetRuntimeBinding. An unbound member performs work manually. RequestPlan queues a planning request for the PM. The reviewer may use automatic rework up to the approved contract limit.

The gateway accepts POST /runs with a stable Idempotency-Key and the job defined in [worker.ts](backend/src/worker.ts). It returns state running with a ref, succeeded with a typed result, or failed with a reason. GET /runs/:ref must report the same operation. Gateways must deduplicate repeated submissions by operation key, including after a lost HTTP response. Supply a new gateway binding only through trusted operator configuration. Provider-specific authentication and session adaptation belong in that gateway.

Runtime inputs and outcomes use [contracts.ts](backend/src/contracts.ts). A manual planning request returns a draft. An autonomous planning request follows the current project policy. Work yields a controlled content reference and digest. A review applies only to its assigned revision. A database-backed worker polls accepted runs, recovers expired leases and tracks uncertain effects. A local revocation stops downstream authorization. Check external effects with the owning system before issuing replacements.

## Goal criteria and review

Choose a success criterion when creating or revising a goal. Use `delivery` for accepted work, `evidence` for a business fact, `quantity` for a target and unit, or `combined` for both evidence and quantity. For a contract signature submit `{"objective":"Sign contract","criterion":"evidence","evidenceKey":"signature"}`. A missing business evidence key keeps an explicit evidence goal unverified until the owner revises it. Older callers may omit `criterion`. The engine infers it from the evidence key, goal kind and quantity, preserving delivery semantics for a plain objective.

For deadlines set `dueAt` and choose `latePolicy`. The default `record` reports late success with `onTime=false`. The `strict` policy counts late fulfillment as unsatisfied. Quantities use the last upward threshold crossing, including reversals. Periodic and continuous goals use a distinct evidence key per period. Evidence must occur within the half-open interval `[startsAt, endsAt)`. Specify `occurredAt` for quantity contributions including late reports. Legacy untimed contributions use the explicitly selected period.

Migration 011 adds the read-only `taxis_goal_control_v1` projection. Re-run the domain installer to register it on existing sites. Apply project-scoped read grants and restrict review reasons to authorized managers. The built-in page loads optional review and period details according to available permissions.

## External operation reviews

Use an optional project-scoped `effectKey` on a work node for a particular business operation, for example `quote-42-send-v3`. Preserve it across plan changes and actor changes. Without an explicit key, Taxis uses the original work key. Each plan must use distinct operation keys. Marked tasks require zero automatic rework. A marked submission is recorded before network I/O. An expired lease or a missing admission receipt leads to verification instead of automatic resubmission. The gateway still receives a per-execution `operationKey` for transport deduplication and the task under `context.contract`.

Run migrations through `013_effect_decision.sql` before starting the new service. Reinstall the domain catalogue and grant project-filtered access to `taxis_effect_review_v1` for the project owner, PM and coordinator. Those roles can also read `EffectReviews` via the private API. Each open review refers to its original execution, assignment and work. The owner can escalate the review to a coordinator. The 24-hour review deadline never releases a hold. A cancellation outcome alone cannot establish what happened in the business system.

The `EffectDecisions` reader is owner-only. Apply the same project restriction to its `taxis_effect_decision_v1` view in the platform. The built-in Coordination page uses `ResolveIssue` to record the evidence reference and notes and `RetryExecution` to authorize a separate attempt. The engine rechecks the original assignment, inputs, current membership and resource on retry.

An unresolved review blocks repeat automated dispatch and delivery for that operation. A legacy unmarked run with a known reference can still be handed to a person for investigation. Continue polling an existing run with `RetryExecution` when it has an external reference and is uncertain. After independently checking the business system, the owner can use `ResolveIssue` with `issueId`, `resolution` and `effect: { outcome, evidenceRef }`. Use `occurred` to prevent another send and submit the original receipt for independent review on a valid assignment. Use `not_occurred` only after establishing that the old request cannot take effect. Retrying an active assignment then requires the owner's separate `RetryExecution` with `confirmedNoEffect: true` and a reason. Unmarked work retains the original owner confirmation path. Ordinary issues continue to use the existing resolution payload.

## Autonomous projects

1. Create members with `CreateProject`. Bind a PM, workers and reviewers with `SetRuntimeBinding`. A planning actor needs the project PM role and a configured executor.
2. Use `SetMemberProfile` as the owner to provide an actor's skills, availability, load percentage and concurrent assignment capacity. A draft can omit the assignee if it specifies `requiredSkills`. Taxis ranks qualified candidates by declared load and occupied capacity, then checks live capacity again before dispatch. An explicit reviewer is required. Supply `criteria` to tell the reviewer what to verify.
3. Enable supervision as owner with `SetAutonomy`. For example, a command payload of `{"enabled":true,"pm":"pm","instruction":"Plan and deliver the report","initialTaskLimit":3,"additionalTaskLimit":1,"allowReassign":true}` starts planning for a new project. When an active plan exists the PM reviews current progress instead. Set `enabled` to false with the same PM and instruction to revoke the grant.
4. Inspect `Autonomy`, `MemberProfiles`, `ExecutionQueue`, `PlanImpact`, `CoordinationQueue` and `DecisionHistory` with an owner or PM identity. Use the latest project revision when issuing commands. The owner decides proposed plans outside the delegated scope and closes the project when the goal is satisfied.

A policy ID fences old PM runs. Automatic plan approval defaults to zero tasks. The initial task limit applies to the first plan. The additional task allowance is cumulative per grant and only covers additions retaining every approved contract. Replacement, removal and changes to acceptance rules require owner approval. Delegated reassignment requires explicit permission, an active assignment with required skills, and an available, qualified replacement. Messages are enabled by default. Only the owner can change the goal, the policy or the runtime bindings. Project-level autonomy starts disabled.

Goal risk, timers, validity changes, resource settlement, blockers, exhausted rework and member feedback can wake the PM. Each grant permits 30 autonomous planning and steering calls by default. The deadline risk window defaults to one day. Evidence updates and expirations trigger reassessment of affected periods under supervision.

A `steer` response can wait, ask, reassign, request planning, escalate or investigate. Use `investigate` with a new `task` to append a follow-up with an independent reviewer. Normal plan approval limits apply. Waiting without `afterSeconds` schedules a review in 24 hours. A third consecutive wait on the same facts passes the decision to the owner. Inspect `Autonomy` for the review actor, condition, reason and timers. The worker and result handler recheck decision inputs against current goals, plans, evidence, quantities, work and outstanding obligations. Obsolete PM results are historical. Planning requests queued before migration lack a checkable snapshot and require fresh planning.

Use `AskMember` with the active assignment, round, recipient, topic and message. `ReplyMessage` addresses a pending message ID. A reply with `needsReply` continues the thread. A bound recipient gets a `message` run. A final answer resumes the requesting work agent with its conversation. The `Messages` reader is participant-scoped. Taxis escalates long automated conversations for human attention. If a work agent reports a blocker, resolving its issue resumes that assignment with the resolution, provided it is still active and its inputs are valid.

Submit inline text as `content` (up to 64,000 characters per item) for managed storage and a server-generated digest. The author can read `MyDeliverables`, the designated reviewer gets the submitted body, and downstream workers receive only their bound inputs. External references with a digest remain available for gateway-managed storage. See `GET /v1/catalogue` for all command and result schemas.

## Hermes API Server

Set a profile in `TAXIS_EXECUTORS` with `protocol` set to `hermes`, the server origin as `url`, a server-side `token` and an `agents` object keyed by the allowed `agentRef` values. Each entry provides role-specific `instructions` and optionally a server-configured `model` alias. The adapter submits the job and a result schema to `POST /v1/runs`, polls the returned run ID and requests `/stop` on revocation. Profiles with the default gateway protocol keep using `/runs`.

When admission is uncertain, Hermes submissions are held for reconciliation. Use `ExecutionQueue` to inspect the run and stop outcome. `RetryExecution` requires the owner, execution ID and reason. Follow [external operation reviews](#external-operation-reviews) before resubmitting work.

## Install in an OntoPlato domain

1. Start Taxis and run its migrations. Make the service and the reader database reachable over the private network from the data engine. The local Compose stack publishes only the HTTP listener. Use the database service name on a shared network or a loopback-only port mapping for a host engine.
2. Set `TAXIS_DOMAINS` in the data engine environment to a JSON map keyed by **platform domain ID**. The value below illustrates one entry. Inject the actual secrets at deployment. The reader URL is a PostgreSQL JDBC database URL without options. The installer supplies the schema and reader account. Give every domain a distinct deployment and schema.

```json
{
  "<domain-id>": {
    "url": "https://taxis.example.com",
    "domain": "sales",
    "bridgeKey": "<TAXIS_BRIDGE_KEY>",
    "readerUrl": "jdbc:postgresql://db.example.com:5432/taxis",
    "readerPassword": "<TAXIS_READER_PASSWORD>"
  }
}
```

3. Restart the data engine. As a live domain administrator with `taxis.install`, POST `{}` to `/api/data-query/taxis/install` through the platform gateway. Save the response object containing `version`, `domainId`, `classes`, `actions` and `metrics`. The installer preserves existing multi-source routes and promotes an existing single source to `primary`. It adds the read-only `taxis` source, view-backed classes, foreign-key relationships, pure DSL MetricViews and system Actions. Repeat installation reuses IDs and checks for conflicts. The permission dictionary is static. Installation and the native executor require configured domains.
4. Explicitly grant entry access, object visibility, row and column policies, MetricViews and individual Actions to the intended users. Scope projects by the active rows in `taxis_project_member_v1`, then scope related classes by `project_id`. Restrict messages to participants and review content to the designated reviewer. Taxis project roles apply at command time. Platform read grants are administered separately. Test with an ordinary member and an unrelated member. The installation receipt contains identifiers only.
5. Each Action accepts string parameters `command_id` (canonical UUID) and `payload` (JSON). After creation, include the target `project_id` and `expected_revision`. The data engine takes the domain and actor from the admitted session and checks the project target. Taxis checks current responsibilities and revision under lock. Multi-project commands stay on the private contract pending admission for every target. Removing a deployment setting disables its write bridge. Revoke existing read grants and remove source registrations separately when retiring a domain.

## Assemble OPC

Create a draft in the OntoPlato application builder. Use its allocated app ID and the installation receipt to generate an application source tree in an empty directory. Set `OPC_DRAFT_APP_ID` to the draft ID. Run from `services/taxis` with Node 24.

```sh
node opc/assemble.mjs install-receipt.json ./opc-output "$OPC_DRAFT_APP_ID"
```

Check the output using the builder's `panel check` command with the matching SDK and target domain type table. Publish the checked source through the application builder and grant its project entry. The app has no initial open entries. Its projections use authorized object queries, a goal-evaluation MetricView and platform Actions. The cross-project metric returns up to 200 rows. Project decisions use the service revision and authoritative commands.

Select a project, then a plan version. Drafts and proposals render directly from the saved specification. Activation creates durable work and assignments. Use the plan JSON form to submit a revised graph, supplying a disposition for each prior task. Use the displayed project revision, draft revision and content digest to submit and approve the version. A changed revision requires a fresh read. The diagram displays work dependencies and the list includes evidence inputs.

## Platform executors

Legacy platform profiles in `TAXIS_EXECUTORS` use platform member API keys. Keep them in server configuration. Set `url` to the platform gateway root, `platformDomain` to its domain ID, `actor` to the member ID and `projectIds` to the projects authorizing this delegation. The service checks the current member before dispatch and polling. Select the agent as a member default or override the executor on individual work nodes.

```json
{
  "research": {
    "protocol": "ontoplato", "url": "https://platform.example.com",
    "platformDomain": "<domain-id>", "actor": "<researcher-id>",
    "projectIds": ["<project-uuid>"], "token": "<researcher-api-key>",
    "agents": { "analyst": { "providerId": "workbench", "agentId": "<agent-id>" } }
  },
  "approvals": {
    "protocol": "praxis", "url": "https://platform.example.com",
    "platformDomain": "<domain-id>", "actor": "<requester-id>",
    "projectIds": ["<project-uuid>"], "token": "<requester-api-key>",
    "workflows": { "quote": {
      "workflowId": "<workflow-id>", "version": 3, "targetClass": "Order", "decisionNode": "sign"
    } }
  }
}
```

Agent Channel accepts a structured job with its result schema. Taxis waits for a settled response and validates the assistant's JSON. An uncertain admission requires reconciliation before a new attempt.

For assisted drafting, migrate through `014_assisted_drafts.sql` and reinstall the catalogue. Grant `RequestDraft` per project to the intended assignees. With `purpose: "draft"`, `projectId`, `assignmentId` and `round`, the platform's `/taxis/executors` endpoint checks this scope before returning the assignee's own available agents, inline inputs and suggestions. Keep `SubmitDeliverable` as a separate grant.

On acknowledged or started manual work, request a suggestion with `RequestDraft` using the assignment ID, round, item, adapter and agent ref. Optional `slots` select inline inputs and `instruction` adds drafting guidance. The worker starts Agent Channel in preview mode with the task title, item, criteria, rework feedback and selected material. It treats settled output as private text. The assignee confirms with `SubmitDeliverable` using `draftId` and edited `content`. A direct submission also retires that item's draft. Automatic work, external operation keys and workflows are excluded. The worker never uses the draft binding for automatic rework.

For a Praxis work node add a `workflow` object to the task. For example, use `{"workflowId":"<workflow-id>","version":3,"targetClass":"Order","targetId":"order-17","businessVersion":"7","inputs":{"sign":{"orderId":"order-17"}}}`. The workflow must have the configured human decision node. Use one output and zero automatic rework. The owner approves changes involving a new workflow. Praxis receives a stable request ID, a single target and a digest binding the task and its inputs. Taxis checks the returned request, target, inputs, template version and final decision round. The receipt enters independent Taxis review. A rejection or invalid result requires coordination. Verify business freshness in the workflow's own Action using the supplied object version.

The Workbench gateway supports Praxis start and read. For cancellation configure `praxisUrl` on the profile with the private Praxis service origin. In that mode Praxis requests go directly to the service with the platform member key and domain header. With gateway-only access a revoked assignment records remote cancellation as unsupported. Inspect `ExecutionQueue` and reconcile any outstanding external effects.

## Trigger events

Set `TAXIS_TRIGGERS` to a JSON array of routes. The default is empty. Use an authenticated event Trigger targeting a published workflow with a human decision. Its executor needs project owner or coordinator responsibility and access to both Trigger history and Praxis runs.

```json
[{
  "url": "https://platform.example.com", "platformDomain": "<domain-id>",
  "actor": "<executor-id>", "token": "<executor-api-key>", "projectId": "<project-uuid>",
  "triggerId": "<trigger-id>", "triggerVersion": 1,
  "workflowId": "<workflow-id>", "version": 3, "decisionNode": "sign",
  "source": "crm", "eventType": "sales.signed", "subject": "order-17", "evidenceKey": "signature"
}]
```

Send a CloudEvent 1.0 to the configured ingress, for example `POST /api/data-query/platform/triggers/<trigger-id>/events`. Use a UUID event ID, matching source, type and subject, and data such as `{"projectId":"<project-uuid>","version":1,"occurredAt":"2026-01-01T00:00:00Z","verdict":"satisfied"}`. Increment the version per project and evidence key. The alternative verdict is `unsatisfied`.

The service scans a page of Trigger history per route every 15 seconds and revisits pending runs on subsequent passes. It verifies the executor, domain, Trigger revision, event, workflow version and human decision. A successful observation and its provenance commit together. Repeated reads reuse the run receipt. The effective evidence version drives dependent work and goal evaluation. Check `taxis_platform_event_v1` for the originating run and evidence.

## Validation

`sh local.sh check` includes mandatory Agent Channel and Praxis/Trigger cases using controlled HTTP providers and PostgreSQL. The Java bridge tests also cover live target admission, disabled domains, conflicts and read-only routing. To exercise the optional Java integration test, use a disposable Taxis domain named `p1test` on loopback port 18713 and set `TAXIS_TEST_BRIDGE_KEY` in the Maven process. Use the actual platform installation receipt when publishing OPC.

Deployment checks include provider access and model quality, project row and column policies, attachment access and any IM integration. Periods and reservations continue to use explicit commands.
