# Agents and skills

Read this page to configure agents, choose skills and MCP tools, or investigate the results and error evidence of a run.

<a name="configure-the-task"></a>

## Configure agents, skills, and MCP

1. **Edit the agent definition**: in the target domain, open **Agent Builder** from the sidebar, create or modify an agent, and check the data scope, mounted capabilities, selected model, and system prompt item by item.
2. **Review skills available in the domain**: open **Ontology manager → Capabilities → Skill** to browse all **20 built-in `ontoplato-*` skills** (all 20/20 are visible, readable, and exportable as complete ZIP packages—including runtime dependencies for offline PPT rendering when needed) together with domain custom skills. All built-in skills are maintained centrally under the repository root [`skills/`](../../../skills/README.md) (`skills/zh/` and `skills/en/`), using the exact same source for both in-platform and external Agents; the invocation contract is defined by each package's `SKILL.md` and reference files. Skills can self-declare the platform callbacks they require (such as retrieval, knowledge submission, governance window, page control, or diagnosis evidence) and their selection scope via an optional `ontoplato.json` file inside the skill directory, avoiding hardcoded skill-name checks in platform code; agents simply select the skills they need in their own configuration.
3. **Distinguish the two kinds of MCP configuration**:
   - **Let platform agents call external tools**: ask an administrator to register the service address and test connectivity under **System settings → Connections → External MCP services**, then select that service in the capabilities section of the agent configuration.
   - **Let external clients call this platform**: check the address and tool list the platform publishes under **System settings → Connections → Published MCP services**; for connection details, see [Interfaces](../reference/interfaces.md).

## Read run results and artifacts

- **In-platform conversations**: open the corresponding session in the **Agent platform** to view the final reply and links to attached artifacts.
- **External delegation**: keep the task ID returned when you delegated the work, and retrieve the final output per the [`ontoplato-analyst` skill documentation](../../../skills/en/ontoplato-analyst/SKILL.md).

Before handing results over, do not rely on a single tool step returning success. Check against the original task requirements that the generated artifacts and dataset receipts are complete and that definitions are consistent.

<a name="diagnose-a-run"></a>

## Diagnose a run

When a run fails, the response is noticeably slow, or the result looks wrong, open **Operations diagnosis → Turn evidence**. Provide the turn number of the problematic round, the run ID (or correlation number), and the approximate time. Within your permissions, pull up the messages, logs, and artifacts from that time, identify the first deviation with clear evidence, then investigate the corresponding service. For service-level logs and version checks, see [Operations](../deployment/operations.md).
