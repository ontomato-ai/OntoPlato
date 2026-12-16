# Quickstart

You already have a running OntoPlato instance and want to confirm that an Agent can connect to the platform, read the ontology structure, and query business data. Follow this page to complete one read-only verification.

To understand ontology, traceable evidence, capability reuse and governance through a business question, start with the [guided introduction](manufacturing-demo.md). An administrator can prepare the sample data beforehand.

<a name="before-you-start"></a>

## Prepare the skill package and access credentials

1. **Confirm two things with the deployment or implementation team**: the gateway URL including the deployment path prefix, and the target domain to access (the domain must already have an ontology and data source configured). If there is no instance yet, deploy one first per [Install OntoPlato](deployment/install.md).
2. **Install the `ontoplato-query` skill**: install the English version with `npx skills add https://github.com/ontomato-ai/OntoPlato/tree/main/skills/en --skill ontoplato-query` (use `.../skills/zh` for Chinese), or export the complete `ontoplato-query` skill ZIP from **Ontology manager → Capabilities → Skill** on your running instance and extract it into a directory named `ontoplato-query` (do not copy only a single script). The skill version does not need to match the instance in advance: each time a script connects to the instance, it replaces every installed OntoPlato built-in skill whose version differs from the instance's with the instance's copy, keeping the `application.yml` you filled in inside the skill directory; when the skill used by the current command is replaced, the command stops and asks you to read that skill's `SKILL.md` again and rerun it. Set the absolute path of the skill directory as the `ONTOPLATO_QUERY_SKILL_DIR` environment variable. **Node.js 24 or later** is required. Run the commands below from the root of the Agent's workspace.
3. **Prepare the target domain credentials and gateway URL**: sign in to the target domain as a member with read access to the target classes and fields, click the avatar at the bottom left to open the account menu, choose **API keys → New API key**, enter a name for its purpose, and create it (the plaintext key is shown only once, at creation). Store it in `ONTOMATO_API_KEY` in the Agent environment. If that member cannot sign in, ask the **domain administrator** of the target domain to check the member under **Permissions → Members** and issue a key with **Batch generate & export API keys**. If you already have a valid sign-in token for this domain, you can use `ONTOMATO_TK` instead. Then set `ONTOMATO_URL` to the full gateway URL including the deployment path prefix—it must include the full protocol, port, and `PUBLIC_BASE_PATH` from `.env`, for example `http://<server-address>:3000` (the script automatically derives `<ONTOMATO_URL>/api/data-query`). To specify the ontology service URL directly (`ONTOMATO_ONTOLOGY_URL`), see `skills/en/ontoplato-query/SKILL.md` in this repository.

<a name="discover-a-class-and-read-a-value"></a>

## Discover a class and read sample values

First list the object classes that the current identity can query in the target domain:

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" classes
```

The command returns a JSON array with one entry per object class. Pick a class you want to query, set its `name` as the `CLASS_NAME` environment variable, then query the class structure:

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" schema "$CLASS_NAME"
```

The result contains `classes` (class and attribute definitions) and `relationships` (relationship definitions). From the class's `attrs` list, pick an **enabled attribute of type `varchar` or `text` for which the current account has `Detail` or `Group only` (can participate in group-by aggregation) column permission** (non-text columns such as dates or numbers, as well as unauthorized text columns, are rejected by `distinct-values`), set its `name` as the `FIELD_NAME` environment variable, and read up to 5 distinct sample values:

```sh
node "$ONTOPLATO_QUERY_SKILL_DIR/scripts/ontomato.mjs" distinct-values "$CLASS_NAME" "$FIELD_NAME" --limit 5
```

## Confirm the result and troubleshoot

- **Expected result**: all three commands exit with code `0`. The last step returns `values` (the list of sample values), `displayedCount` (the number of returned rows), and `truncation` (truncation metadata). Only when both `values` and `truncation` are empty does it mean no matching values exist within the current permission scope; if `truncation` is non-empty, even an empty `values` list is a truncated result and cannot be used to assert that no data exists. When delivering results to others, state clearly that these are sample values, preserve the truncation marker from the response, and do not present the sample as the full dataset.
- **Troubleshooting**: start with the command's error output. For connection or authentication failures, check whether `ONTOMATO_URL` is missing the deployment prefix, whether the credentials have expired, and whether they belong to the target domain. If a class or field is reported as not found or not enumerable, verify that the right domain is selected, that the ontology structure is configured, that the chosen field is an enabled `varchar`/`text` attribute, and that the member used has access to the class and `Detail` or `Group only` (can participate in group-by aggregation) permission on that field.

Once the verification passes, continue with conditional queries, natural-language data questions, or published metrics in [Query and metrics](capabilities/query-and-metrics.md).
