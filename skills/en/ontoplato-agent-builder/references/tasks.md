# Typical Procedures

Read `skills` and `models` before selecting catalog entries, and call `get <id>` before editing an existing agent. See [forms](forms.md) for field definitions, page operation IDs, and direct write commands, and follow `ontoplato-page-operator` for general live page tool rules. In platform background or delegated runs without page tools, return a structured proposal instead.

## Create an agent

1. Read `skills` and `models`, and ask the user for any undecided items (role, prompt, skills, model, and accessible object classes).
2. Live page inside the platform: open `/agents/settings/new`, fill `form`, and leave it visible for review; invoke `form.save` when asked to save. Keep `executionUserId` as `null` unless the user wants a default automation identity.
3. Outside the platform: write the complete definition (without `id`) to `work/agent.json`, run `create @work/agent.json`, and include the agent name and `/agents/settings/<id>` link in the reply.

## Change prompt, skills, or model

1. Call `get <id>`, and read `models` / `skills` whenever changing them.
2. Live page inside the platform: open `/agents/settings/<id>`, fill only the changed fields, and invoke `form.save` when asked to save.
3. Outside the platform: copy the definition into `work/agent.json` without `id`, keep `executionUserId` as returned, omit `skills` unless changing them, and run `update <id> @work/agent.json`.

### Change the skill selection

- Supply the complete desired skill array (or `[]` to clear); omit `skills` when leaving skills unchanged.
- Follow the protected-skill rule in [SKILL.md](../SKILL.md#protected-skills-and-execution-identity-rules): if an update is refused, report the owner's message verbatim and never work around it by sending back the visible subset returned by `get`.

## Change the default automation identity

1. Run `execution-users [keyword]`; if `canSetExecutionUser` is `false`, explain plainly that only a domain governance administrator may change this field and leave it untouched.
2. Otherwise pick the user `id` from the response, set `executionUserId` to that ID (or `null`), and submit through the edit flow above.
3. List results show only the stored user ID; never claim what data that user can access without running the agent as them.

## Delete an agent

On a live page inside the platform, pass the target ID as described in [forms](forms.md#live-page-targets-and-operations-inside-the-platform), confirm the snapshot selection matches, and invoke `remove.delete`; outside the platform, run `delete <id>`.

## Verify the result

After saving, run `get <id>` to verify every field, including `executionUserId`. Because `get` only returns skills visible to the caller, it does not prove that kept protected skills are active; verifying that the agent uses its skills as intended requires a real conversation opened from `/agents/settings/<id>`.
