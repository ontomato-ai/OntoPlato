# Actions and workflows

Read this page to write to business objects, orchestrate approvals or business processes, or schedule tasks to run automatically on a timetable.

## How the three execution capabilities differ

| Capability | What it is for |
| --- | --- |
| Action | Performs one permission-controlled business operation on a specified business object (such as create, update, change status, or upload attachments) |
| Workflow | Chains a set of actions into a process with steps and handling roles, and manages drafts and the currently active version |
| Task triggers | Automatically runs actions, starts workflows, or invokes platform application capabilities such as agents, operations diagnosis, and knowledge governance on a schedule (unifying legacy scheduled tasks and triggers) |

Under **Ontology manager → Capabilities → Capability Map**, you can view the full relationship graph across principals, roles, actions, workflows, task triggers, MetricViews, Functions, and skills on a single screen.

## Run an existing action

Before starting a write, confirm the target domain and the specific object to operate on. An external Agent can use `skills/en/ontoplato-workflow-operator/SKILL.md` in this repository to find the actions the current identity may execute and the submission entry point. Always submit as the caller's own identity; never borrow someone else's credentials to bypass authorization.

- **Read/write authorization boundary**: an action code package (unified multi-file structure with `main.py` entry point, supporting `TYPE_FILE` file parameters) locks its write scope through code interpretation upon publishing; at execution time, reads follow the executor's own data permissions, while writes are authorized by the published write scope and action execution permission.
- **Verify the write result**: after a successful submission, open **Object browser**, locate the target object, and verify that the fields or status were actually updated.

## Define and handle workflows

- **Orchestration and activation (process administrator)**: inspect drafts and the currently active version under **Ontology manager → Capabilities → Workflows**. Workflow editing and activation are separated—saving keeps only a draft without affecting the active snapshot or action grants; click reactivate to roll out a new version, or click **Deactivate** to stop the current version. When creating or modifying a workflow, follow `skills/en/ontoplato-workflow-admin/SKILL.md` in this repository to define steps and activate it, then verify role and step grants item by item.
- **Auto-generated inbox and record-detail metrics**: when a workflow defines a `runContract`, every activation (including reactivation) automatically generates or refreshes two system MetricViews—`我的待办 · <workflow name>` (my to-do items) and `单据详情 · <workflow name>` (record detail), which display with Chinese prefixes even in the English UI—and opens their `USE` permission to domain members (actual visible records and fields remain constrained by data permissions and step roles; to tighten access, adjust data permissions or workflow roles rather than manually revoking `USE` on these two MetricViews). Generation requires the domain's embedding model to be ready; if generation cannot complete (for example because no embedding model is configured), the workflow still activates and lists the exact reason in the activation notice.
- **Day-to-day handling (business operator)**: operators sign in with their own accounts and follow `skills/en/ontoplato-workflow-operator/SKILL.md` in this repository to open their to-do list or inspect running process instances.
- **Workflow execution plane (Praxis) prerequisites and current boundaries**:
  - Running real workflow executions requires enabling the optional **Praxis** service on the site (set `COMPOSE_PROFILES=praxis` in `.env`; a single instance serves all provisioned domains on the site; when disabled, triggers that start workflows record the failure reason in execution history without affecting other features).
  - All business read/write APIs on the execution plane enforce caller credentials (`tk` or `X-API-Key`) and domain membership. Currently supported step types are **automatic (`fixed`)** and **human (`human`)**: an automatic step executes immediately when the current caller is the executing principal, or otherwise waits in `waiting` until the executing principal advances it with their own credentials (`tick`). **Model decision steps (`decider: "model"`)** are accepted by the compiler, but in the current version any run reaching such a step is marked failed immediately—use only `fixed` or `human` steps before activating.
  - Human approvals, inbox items, and assignments are currently handled through execution-plane APIs (`/inbox`, `/steps/:id/decide`, etc.) with no built-in approval UI yet; running instances cannot be canceled yet. Although a running instance records the workflow snapshot from launch time, invoking an action step later still requires **the original workflow version to remain active**—if the workflow is reactivated to a new version or deactivated, in-flight older instances may be rejected when advancing to an action step.

<a name="schedule-work"></a>

## Schedule task triggers

Click **Task triggers** in the sidebar, or open **Ontology manager → Capabilities → Task triggers** (both open the same page).

1. **Check four key settings**: the target to run (action, workflow, agent, operations diagnosis, or knowledge governance), the time zone used to calculate trigger times, the execution identity, and the next run time computed by the system.
2. **Publish and enable**: when an author runs under their own identity and holds the target permission, they can save and enable directly; specifying another execution identity requires the corresponding administrative operation grant and records a reviewer. Draft and disabled definitions do not fire on schedule.
3. **Manual trial runs and history**: users with trigger `USE` permission and target permission can trigger a manual run once (the run record logs the actual clicking user). After a trigger fires, check the run result and failure reason in that trigger's execution history; result emails are best-effort, and execution history is the authoritative final status.

If you are upgrading from an older release with existing schedules, complete the offline conversion before upgrading—see [Upgrade existing schedules to unified task triggers](../deployment/platform-schedules-upgrade.md).
