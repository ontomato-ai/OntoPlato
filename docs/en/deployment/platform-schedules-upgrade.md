# Upgrade existing schedules to task triggers

Use this cutover once, before starting the first release that uses unified task triggers. It applies to the application-form `platform_task` / `platform_task_run` schema and the former `trigger_def` schema. Fresh deployments need no conversion. Data engine, workbench, and browser images must be switched together.

## Prepare before replacing any application

- Obtain the matching target images and retain the previous image digests. Save `.env`, Compose files, and deployment data, including backups of both the data-engine (`DATA_ENGINE_DB`) and platform (`POSTGRES_DB`) databases and the runtime files. Preserve the existing runtime secrets: the converter does not decrypt or reseal members' background credentials.
- Check predecessor storage. A source with T4 `platform_task.target` needs its application-form conversion first. `scheduled_tasks` / `scheduled_task_runs`, `write_task` / `write_task_result`, and `analysis_schedule_rules` are predecessor formats. Complete their separate import/retirement using the approved source-version procedure before this cutover. The tool reports unresolved source rows; it does not treat unsupported data as a fresh site. In particular, the 4.x `analysis_schedule_rules` conversion is a prerequisite of the release migration, not an operation of this tool.
- Suspend automatic updates and prevent new requests in the maintenance window. Let dispatched runs finish, including writes in Java. Stop every old data-engine and workbench process while leaving PostgreSQL running. Stop this project's `watchtower` first if enabled. If a run is still reported as running, do not change its terminal state in SQL: restore the old services under the original configuration to let them settle, then stop them and repeat the check.

## Check and apply

From the deployment directory, select the target images without starting the applications. Use the target deployment Compose files and the same database settings as the applications (`DATA_ENGINE_DB` / `DATA_ENGINE_JDBC_URL` for `data-engine`; `POSTGRES_DB` or `DATABASE_URL` / `PG_CONNECTION_STRING` and `PG_SCHEMA` for workbench overrides). The command uses the deployed `TZ` for former Trigger definitions with no explicit time zone, so keep the old Java time zone during the conversion. Use the deployment's Compose project name. Do not print database credentials.

```sh
docker compose run --rm --no-deps --entrypoint java data-engine \
  -cp '/app/lib/*:/opt/datarag/lib/*' io.ontomato.dataengine.schedules.TriggerUpgrade check enterprise
```

`check` writes no data and lists expected definition and run counts by domain, along with `{domainId,oldTaskId,triggerId}` mappings. Resolve every reported row before running `apply`. In particular, an unmarked ontology task calling a function must have exactly one published wrapping Action in the same domain; a migration marker must resolve to an existing same-domain Trigger. An unrelated ID collision is an error, not a reason to overwrite a definition.

Run the same command with `apply` in place of `check`. Save its output with the cutover evidence. It repeats the checks, preserves both sources' identities, attaches marked tasks' runs to the marked Trigger, checks the resulting domain counts, and retires the old scheduler tables and markers. The workbench reference conversion uses the same domain-scoped mapping; older links to individual execution results retain the original run IDs. It does not rewrite chat or files. Running again on an already converted database does not reimport definitions or runs.

Only then start the new stack, keeping the old images and backups through acceptance. Verify the expected counts, representative prior records (including failure reason and result link), disabled and paused tasks, and that `/schedules` and `/ontology/assets/triggers` open the same definitions in their respective frames. Check that a marked task has one definition and its old history, not a second definition. Do not trigger a real business write merely to verify the upgrade.

## Cutover notes and rollback

- Coordinate the affected deployment: suspend automatic updates for the cutover, capture old images and database backups, run the check/apply sequence once per Compose project, and resume automatic updates only after verifying the new combination.
- Online deployments use the explicit Compose procedure above: Watchtower cannot perform this conversion. Cross-major release migrations must run predecessor conversions and invoke this tool before starting new services.
- If conversion fails, do not start the new services. Correct the reported source rows and repeat `check` and `apply`. To roll back instead, keep the new services stopped and restore the paired data-engine/platform database backups, matching runtime data, and old configuration and images. A schema rollback cannot undo writes that already occurred after cutover.
