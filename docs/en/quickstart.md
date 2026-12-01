# Quickstart

You already have a running OntoPlato instance and want to confirm that an Agent can connect to the platform, read the ontology structure, and query business data. Follow this page to complete one read-only verification.

<a name="before-you-start"></a>

## Prepare the skill package and access credentials

1. **Confirm three things with the deployment or implementation team**: the gateway URL including the deployment path prefix, the target domain to access (the domain must already have an ontology and data source configured), and the Ontomato tag or commit paired with the current OntoPlato version. If there is no instance yet, deploy one first per [Install](deployment/install.md).
2. **Get the skill package for the paired version**: open the [Ontology Query skill directory in the Ontomato repository](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md), switch to the version tag or commit paired with the current instance, click **Code → Download ZIP** at the repository root, or check out the source for that version directly. Keep the entire `agent-skills/ontology-query/` directory (do not copy only a single script), and set its absolute path as the `ONTOLOGY_QUERY_SKILL_DIR` environment variable. Node.js 18 or later is required. Run the commands below from the root of the Agent's workspace.
3. **Prepare the target domain credentials and gateway URL**: ask the domain administrator of the target domain to open **Permissions → Members** and find a member with read access to the target classes and fields. If that member has no API key yet, open the member details, issue one under **More → Generate API key**, and store the key in `ONTOMATO_API_KEY` in the Agent environment. If you already have a valid sign-in token for this domain, you can use `ONTOMATO_TK` instead. Then set `ONTOMATO_URL` to the full gateway URL including the deployment path prefix. Note: the `--public-host` value entered during installation is only the IP address or domain name used by browsers; `ONTOMATO_URL` must include the full protocol and deployment prefix. To bypass the gateway and point directly at the ontology service, see the [Ontology Query configuration notes](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontology-query/SKILL.md#configuration).

<a name="discover-a-class-and-read-a-value"></a>

## Discover a class and read sample values

First list the object classes that the current identity can query in the target domain:

```sh
node "$ONTOLOGY_QUERY_SKILL_DIR/scripts/ontomato.mjs" classes
```

The command returns a JSON array with one entry per object class. Pick a class you want to query, set its `name` as the `CLASS_NAME` environment variable, then query the class structure:

```sh
node "$ONTOLOGY_QUERY_SKILL_DIR/scripts/ontomato.mjs" schema "$CLASS_NAME"
```

The result contains `classes` (class and attribute definitions) and `relationships` (relationship definitions). From the class's `attrs` list, use `type` to pick a scalar attribute the current account can read, set its `name` as the `FIELD_NAME` environment variable, and read up to 5 distinct sample values:

```sh
node "$ONTOLOGY_QUERY_SKILL_DIR/scripts/ontomato.mjs" distinct-values "$CLASS_NAME" "$FIELD_NAME" --limit 5
```

## Confirm the result and troubleshoot

- **Expected result**: all three commands exit with code `0`. The last step returns `values` (the list of sample values; it can be empty, which means no matching records exist within the current permission scope), `displayedCount` (the number of returned rows), and `truncation` (whether the result was truncated). When delivering results to others, state clearly that these are sample values, keep the truncation flag from the response, and do not present the sample as the full dataset.
- **Troubleshooting**: start with the command's error output. For connection or authentication failures, check whether `ONTOMATO_URL` is missing the deployment prefix, whether the credentials have expired, and whether they belong to the target domain. If a class or field is reported as not found, check that the right domain is selected, that the ontology structure is configured, and that the member used has read access to that class and field.

Once the verification passes, continue with conditional queries, natural-language data questions, or published metrics in [Query and metrics](capabilities/query-and-metrics.md).
