# Actions and workflows

Read this page to write to business objects, orchestrate approvals or business processes, or schedule tasks to run automatically on a timetable.

## How the four execution capabilities differ

| Capability | What it is for |
| --- | --- |
| Action | Performs one permission-controlled business operation on a specified business object (for example create, update, or change status) |
| Workflow | Chains a set of actions into a process with steps and handling roles, and manages drafts and the currently active version |
| Task triggers | Start ontology actions, workflows, agents, and other tasks automatically when the configured time conditions are met |
| Platform scheduled task | Runs backend capabilities declared by platform applications on a schedule |

## Run an existing action

Before starting a write, confirm the target domain and the specific object to operate on. An external Agent can use [Acting on your own work](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-analyst/SKILL.md#acting-on-your-own-work) in the Ontomato Analyst skill to find the actions the current identity may run and the submission entry point. Always submit as the caller's own identity; never borrow someone else's credentials to bypass authorization.

After a successful submission, open the **Object browser**, find the target object, and verify that the field or status was actually updated.

## Define and handle workflows

- **Orchestration and publishing (process administrator)**: review drafts and the active version under **Ontology manager → Capabilities → Workflows**. To create or change a process, define steps and activate it per the Workflow stage in this repository's [Process Admin skill](../../../agent-skills/zh/ontomato-process-admin/SKILL.md), then verify role and step authorization item by item in the acceptance stage.
- **Day-to-day handling (business operator)**: operators sign in with their own accounts and use this repository's [Process Operator skill](../../../agent-skills/zh/ontomato-process-operator/SKILL.md) to open the to-do list or view running process instances.
- **End-to-end verification prerequisite**: to run a real process, the selected instance must have the process execution plane (Praxis) enabled and the domain provisioned.

<a name="schedule-work"></a>

## Schedule task triggers

Click **Task triggers** in the sidebar, or go through **Ontology manager → Capabilities → Task triggers** (both open the same page). When creating or checking a trigger definition, confirm four things: the target to run, the time zone used to calculate the trigger time, the identity used for execution, and the next run time computed by the system. When a trigger fires, check the run result and failure reason in the execution history of that trigger.
