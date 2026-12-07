<!--
Template: How-to (操作步骤 / Task)
Use for a goal-oriented procedure that helps an operator, administrator, or developer accomplish one specific task.
Assume the reader already knows basic concepts; keep theory brief and link to Concept pages for background.
Every section must be self-contained, and every UI action must be written in text (never rely on screenshots alone).
Delete all HTML comments before committing.
-->

# <Action-Oriented Task Title>

<!-- One-sentence scope and outcome: state when to use this procedure and what it achieves. -->
Use this procedure to <specific goal> in OntoPlato <optional scope or version condition>.

## Prerequisites

<!-- List permissions, backups, maintenance windows, and required files before touching the system. -->

- **Permissions**: <Exact role or management operation grant required, e.g., `superAdmin` or Domain administrator.>
- **Backup**: <What must be backed up before starting, if state is modified.>
- **Applies to**: <Versions, deployment modes, or conditions where this task applies (and where it does not).>

## Procedure

<!-- Use numbered steps. Put one concrete action per step. Use exact UI paths from docs/glossary.md and exact CLI commands. -->

1. **<Step summary>**: <Exact instruction.>

   ```bash
   <command>
   ```

2. **<Step summary>**: Open **<Application> → <Section> → <Page>**, fill in `<field>`, and click **<Button>**.
3. **<Step summary>**: <Exact instruction, including whether a container restart or `--force-recreate` is required.>

## Verify

<!-- State how to prove the change actually took effect (e.g., check UI state, test with a real target user account, inspect logs). -->

1. <First verification check and expected result.>
2. <Second verification check and expected result.>

## Rollback and troubleshooting

<!-- Include this section whenever the task modifies data, configuration, or deployment state. Omit only for purely read-only tasks. -->

- **Rollback**: <Exact steps to revert safely, plus any irreversible side effects.>
- **Troubleshooting**:
  - **<Failure symptom or error code>**: <Root cause and corrective action.>

## Related documentation

- [<Concept page>](<relative-path.md>) — <Background model or architecture.>
- [<Reference page>](<relative-path.md>) — <Full configuration keys, API fields, or error codes.>
