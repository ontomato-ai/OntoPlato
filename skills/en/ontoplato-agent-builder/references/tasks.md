# Typical Procedures

See [Choose the operation](../SKILL.md#choose-the-operation) for the choice between direct and live form edits and [forms](forms.md) for commands and payloads.

Pass inline JSON when convenient. In a hosted session put temporary payloads in `tmp/` relative to the workspace root, outside application source.

## Create an agent

Look for an existing agent that fits. Draft its role, prompt and conversation starters from the task. Consult `skills draft` and `models` as needed. Choose skills and data scope for the task. Leave `executionUserId` at its default unless the user requests an automation identity. Run `create @tmp/agent.json`.

## Change a prompt, conversation starters, skills, model or execution engine

Locate the agent from the [current page or list](pages.md). Use `get <id>` if you need the original content. Put only changed fields in `tmp/changes.json` and run `update <id> @tmp/changes.json`. To switch the execution engine write `{"engine":"<engine ID>"}`, or `{"engine":null}` to return to the runtime default; the IDs you can choose are under `engine` in the [form fields](forms.md). Verify a new engine in a new conversation.

### Change the skill selection

- Supply the complete desired skill array (or `[]` to clear); omit `skills` when leaving skills unchanged.
- Follow the protected-skill rule in [SKILL.md](../SKILL.md#protected-skills-and-execution-identity-rules): if an update is refused, report the owner's message verbatim and never work around it by sending back the visible subset returned by `get`.

## Change the default automation identity

1. Run `execution-users [keyword]`; if `canSetExecutionUser` is `false`, explain plainly that only a domain governance administrator may change this field and leave it untouched.
2. Otherwise pick the user `id` from the response, set `executionUserId` to that ID (or `null`), and submit through the edit flow above.
3. List results show only the stored user ID; never claim what data that user can access without running the agent as them.

## Delete an agent

For an explicit deletion request, identify the target and run `delete <id>`. For live page operations see [forms](forms.md#live-page-targets-and-operations-inside-the-platform).

## Verify the result

Check the changed fields in the save receipt. Open a conversation if actual behavior needs verification. A list of visible skills alone cannot establish whether protected skills are active.
