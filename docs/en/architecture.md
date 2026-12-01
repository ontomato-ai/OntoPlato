# Architecture

Read this page to understand which part of the code owns a capability, which services a request passes through, or where to investigate a failure.

## How the two repositories work together

OntoPlato is built from two repositories. The public **Ontomato** repository provides the shared platform foundation and general-purpose skills; **OntoPlato** assembles multi-domain identity, fine-grained data permissions, and business-facing application and operations capabilities on top. Source builds and on-site deployments must use paired versions. For how the two repositories are paired and for release artifacts, see [Build and release](deployment/build-and-release.md). For the directory structure and development tooling of the shared foundation, see the [Ontomato development documentation](https://github.com/ontomato-ai/Ontomato/blob/develop/docs/development.md).

## What the system contains

| Component | Responsibility |
| --- | --- |
| Gateway | The single external entry point for the deployment; routes requests by path to the frontend or the corresponding backend service |
| Unified frontend | Hosts the sign-in state, application shell, and navigation; opens the application entries registered in the platform |
| Workbench service | Application hosting, agent configuration, session management, skill management, and operations diagnosis |
| Ontology service (data engine) | Semantic model, data source adapters, identity and access control, data queries, business actions, and the application catalog |
| Agent runtime | Runs model calls and tools; stores conversation messages, run events, workspace files, and artifacts |
| Skill package | A standard skill directory maintained by each capability provider, containing task instructions, execution scripts, and interface references |

## How a task runs

After a user starts a conversation or business task in the UI, the workbench service attaches the current user's identity and business context and hands the task to the Agent runtime to call models and tools. Any tool that reads business data or performs business writes must go through the ontology service, which authorizes the call strictly by the caller's domain identity and permission rules. When the run finishes, messages, event logs, and generated artifacts are stored in the runtime, and the workbench uses these records to present results or determine whether a business task succeeded.

To choose a call entry point for an Agent, see [Interfaces](reference/interfaces.md). When investigating a failed or incorrect run, record the run ID and request context, and gather evidence as described in [Agents and skills](capabilities/agents-and-skills.md#diagnose-a-run).
