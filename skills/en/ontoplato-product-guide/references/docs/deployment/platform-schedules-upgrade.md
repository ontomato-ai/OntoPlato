# Upgrade existing schedules to unified task triggers

Run this one-time cutover procedure before starting the first release that enables unified Task Triggers. It applies to the application-form `platform_task` / `platform_task_run` schema and the legacy `trigger_def` schema; fresh deployments require no conversion. Data engine, workbench, and frontend images must switch together.

## Prepare before replacing applications

- Prepare the matching target release images and record the old image digests. Capture complete backups of `.env`, Compose files, and deployment data (including database backups of both the data-engine database `DATA_ENGINE_DB` and the platform main database `POSTGRES_DB`, plus runtime files). Preserve existing runtime secrets: the conversion tool does not decrypt or reseal members' background credentials.
- Check earlier storage formats. Sources containing T4 `platform_task.target` columns or a `platform_task_credential` table missing the `creator_id` column in the data-engine database must complete application-form conversion first. In the workbench database, `scheduled_tasks` and `scheduled_task_credentials` block precheck as long as the tables still exist (even if empty) and must be retired first; `scheduled_task_runs` and `analysis_schedule_rules` in the workbench database, as well as `write_task` and `write_task_result` in the data-engine database, block precheck whenever existing rows remain and must be imported or cleaned up under the source version's approved procedure before this cutover. The conversion tool hard-rejects these unresolved source tables or rows during `check` rather than treating the site as fresh; 4.x `analysis_schedule_rules` conversion is a release-migration prerequisite and outside this tool's scope.
- Suspend automatic updates and block new incoming requests during the maintenance window, letting all dispatched runs (including Java writes) finish. Keep PostgreSQL running and stop all old data-engine and workbench processes (stop `watchtower` first if enabled). If any record is still reported as running, never rewrite its terminal state directly in SQL: bring the old services back up under their original configuration so they settle naturally, then stop them and recheck.

## Check and apply

In the deployment directory, select the target images without starting applications, using the target deployment's Compose files and the same database settings as the applications (`DATA_ENGINE_DB` / `DATA_ENGINE_JDBC_URL` for `data-engine`; `POSTGRES_DB` or `DATABASE_URL` / `PG_CONNECTION_STRING` and `PG_SCHEMA` for workbench overrides). For legacy Trigger definitions with no explicit time zone, the command uses the deployed `TZ`, so keep the original Java time zone and Compose project name during conversion. Do not print database credentials.

```sh
docker compose run --rm --no-deps --entrypoint java data-engine \
  -cp '/app/lib/*:/opt/datarag/lib/*' io.ontomato.dataengine.schedules.TriggerUpgrade check
```

> Compatibility note: legacy scripts passing `check enterprise` / `apply enterprise` remain supported and behave identically to `check` / `apply`.

`check` writes no data and outputs expected definition counts, run counts, and `{domainId,oldTaskId,triggerId}` mappings per domain. Every reported item must be resolved before running `apply`: in particular, an unmarked ontology task calling a function must have exactly one published wrapping Action in the same domain; a migration marker must resolve to an existing same-domain Trigger; unrelated ID collisions are errors and must not overwrite existing definitions.

Once verified, replace `check` with `apply`, rerun, and save the output as cutover evidence. `apply` reruns validation, preserves both sources' identities, merges marked tasks' run records onto the target Trigger, verifies resulting counts, and retires the old scheduler tables and markers. Workbench reference conversion reuses the same per-domain mapping; older execution result links retain their original run IDs without rewriting conversations or files. Rerunning on an already converted database does not duplicate definitions or runs.

Start the new service stack only after confirming conversion succeeded, and retain old images and backups until acceptance is complete. During acceptance, verify expected counts, representative historical records (including failure reasons and result links), disabled/paused task states, and that `/schedules` and `/ontology/assets/triggers` open the same definitions in their respective frames, confirming marked tasks have one definition with intact history. Never trigger a real business write solely to verify the upgrade.

## Cutover notes and rollback

- Coordinate affected deployments: suspend automatic updates before cutover, retain old images and database backups, run `check`/`apply` per Compose project, and resume automatic updates only after accepting the new release.
- Online deployments must execute this Compose procedure manually: Watchtower cannot perform data conversion. Cross-major upgrades must complete prerequisite conversions and invoke this tool before starting new services.
- If conversion fails, do not start the new services; fix the reported source rows and rerun `check` and `apply`. To roll back, keep the new services stopped and restore the paired data-engine and platform main database backups, matching runtime data, and old configuration and images. Schema rollback cannot undo business writes that occurred after cutover.
