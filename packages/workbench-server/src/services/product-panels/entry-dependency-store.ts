import type { BoundPanelRoot, EntryDependency } from "@ontomato/contracts/entry-dependencies";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import type { PoolClient } from "pg";
import { qualifiedTable as t } from "../../infrastructure/postgres";
import type { CurrentProductKind } from "../../infrastructure/product-current";
import { dependencyKey, entryDependencyCompiler, type CompiledEntryDependencies } from "./entry-dependency-compiler";

const table = () => t("product_panel_entry_dependencies");
const boundTable = () => t("product_bound_entry_panel_dependencies");
type QueryClient = Pick<PoolClient, "query">;
export type DependencyMap = Map<string, CompiledEntryDependencies>;
export const emptyEntryDependencies: CompiledEntryDependencies = { dependencies: [] };
type BoundInputRoot = Pick<BoundPanelRoot, "panelId" | "inputs">;
type BoundEntryDependencies = BoundInputRoot & { entryId: string } & CompiledEntryDependencies;

export function sameDependencies(before: EntryDependency[], after: EntryDependency[]): boolean {
  return before.length === after.length && before.every((item, index) => dependencyKey(item) === dependencyKey(after[index]));
}

function changed(before: CompiledEntryDependencies, after: CompiledEntryDependencies) {
  return !sameDependencies(before.dependencies, after.dependencies);
}

function saveDependencies(client: QueryClient, domainId: string, panelId: string, facts: CompiledEntryDependencies) {
  return client.query(`INSERT INTO ${table()} (domain_id,panel_id,dependencies) VALUES ($1,$2,$3::jsonb)
    ON CONFLICT (domain_id,panel_id) DO UPDATE SET dependencies=EXCLUDED.dependencies`,
  [domainId, panelId, JSON.stringify(facts.dependencies)]);
}

export async function readCompiledPanelDependencies(client: QueryClient, domainId: string, panelIds: string[]): Promise<DependencyMap> {
  if (!panelIds.length) return new Map();
  const { rows } = await client.query<{ panel_id: string } & CompiledEntryDependencies>(
    `SELECT panel_id,dependencies FROM ${table()}
     WHERE domain_id IN ($1,'') AND panel_id=ANY($2::text[])
     ORDER BY CASE WHEN domain_id='' THEN 1 ELSE 0 END ASC`, [domainId, panelIds],
  );
  return new Map(rows.map(({ panel_id, ...facts }) => [panel_id, facts]));
}

export async function readPanelDependencies(client: QueryClient, domainId: string, panelIds: string[]) {
  const rows = await readCompiledPanelDependencies(client, domainId, panelIds);
  return new Map([...rows].map(([id, { dependencies }]) => [id, dependencies]));
}

export async function readBoundEntryDependencies(client: QueryClient, domainId: string, entryIds: string[]) {
  if (!entryIds.length) return new Map<string, BoundEntryDependencies>();
  const { rows } = await client.query<BoundEntryDependencies>(
    `SELECT entry_id AS "entryId",panel_id AS "panelId",inputs,dependencies FROM ${boundTable()}
     WHERE domain_id IN ($1,'') AND entry_id=ANY($2::text[])
     ORDER BY CASE WHEN domain_id='' THEN 1 ELSE 0 END ASC`, [domainId, entryIds],
  );
  return new Map(rows.map(row => [row.entryId, row]));
}

export async function saveBoundEntryDependencies(
  client: QueryClient, domainId: string, entryId: string, root: BoundInputRoot, facts: CompiledEntryDependencies,
) {
  await client.query(`INSERT INTO ${boundTable()} (domain_id,entry_id,panel_id,inputs,dependencies)
    VALUES ($1,$2,$3,$4::jsonb,$5::jsonb) ON CONFLICT (domain_id,entry_id)
    DO UPDATE SET panel_id=EXCLUDED.panel_id,inputs=EXCLUDED.inputs,dependencies=EXCLUDED.dependencies`,
  [domainId, entryId, root.panelId, JSON.stringify(root.inputs), JSON.stringify(facts.dependencies)]);
}

export async function deleteBoundEntryDependencies(client: QueryClient, domainId: string, entryId: string) {
  await client.query(`DELETE FROM ${boundTable()} WHERE domain_id=$1 AND entry_id=$2`, [domainId, entryId]);
}

export async function updatePanelDependencies(
  client: PoolClient, domainId: string, kind: CurrentProductKind, id: string,
) {
  const reference = { objectType: kind === "panel" ? "PANEL" : "PROJECTION", objectKey: id };
  const match = JSON.stringify([reference]);
  const { rows } = await client.query<{ panel_id: string } & CompiledEntryDependencies>(
    `SELECT panel_id,dependencies FROM ${table()} WHERE domain_id=$1 AND dependencies @> $2::jsonb`,
    [domainId, match],
  );
  const { rows: boundRows } = await client.query<BoundEntryDependencies>(
    `SELECT entry_id AS "entryId",panel_id AS "panelId",inputs,dependencies FROM ${boundTable()}
     WHERE domain_id=$1 AND dependencies @> $2::jsonb`, [domainId, match],
  );
  const previous = new Map(rows.map(({ panel_id, ...facts }) => [panel_id, facts]));
  if (kind === "panel" && !previous.has(id)) previous.set(id, emptyEntryDependencies);
  const compile = entryDependencyCompiler(client, domainId);
  for (const [panelId, before] of previous) {
    const after = await compile(panelId);
    if (!changed(before, after)) continue;
    await saveDependencies(client, domainId, panelId, after);
  }
  for (const { entryId, panelId, inputs, ...before } of boundRows) {
    const after = await compile(panelId, inputs);
    if (!changed(before, after)) continue;
    await saveBoundEntryDependencies(client, domainId, entryId, { panelId, inputs }, after);
  }
}

export async function removePanelDependencies(client: PoolClient, domainId: string, panelId: string) {
  await client.query(`DELETE FROM ${table()} WHERE domain_id=$1 AND panel_id=$2`, [domainId, panelId]);
  await client.query(
    `DELETE FROM ${boundTable()} WHERE domain_id=$1 AND dependencies @> $2::jsonb`,
    [domainId, JSON.stringify([{ objectType: "PANEL", objectKey: panelId }])],
  );
}

export async function compileRegisteredPanelRoots(client: PoolClient, domainId: string | null, panelIds: Iterable<string>) {
  const compile = entryDependencyCompiler(client, domainId);
  for (const id of panelIds) {
    if (isBuiltinProductId(id) && domainId !== null) continue;
    await saveDependencies(client, domainId ?? "", id, await compile(id));
  }
}

export async function installBuiltinPanelDependencies(client: PoolClient, panelIds: string[]) {
  await compileRegisteredPanelRoots(client, null, panelIds);
  await client.query(`DELETE FROM ${table()} WHERE domain_id='' AND NOT (panel_id=ANY($1::text[]))`, [panelIds]);
}
