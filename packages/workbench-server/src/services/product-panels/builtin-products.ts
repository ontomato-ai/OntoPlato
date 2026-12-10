import { readFile } from "node:fs/promises";
import path from "node:path";
import { z } from "zod";
import type { AffectedEntryRoot } from "@ontomato/contracts/entry-dependencies";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringInlineMemberSchema, panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { panelModuleImports } from "@ontomato/contracts/panel-module";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { builtinProductIdSchema, isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import {
  builtinProductPanelInputSchema, builtinProductProjectionInputSchema,
  productPanelInputSchema,
  type BuiltinProductPanelInput, type BuiltinProductProjectionInput,
} from "@ontomato/contracts/product-panels";
import { runtimeRoot } from "../../content/layout";
import {
  getBuiltinProduct,
  getBuiltinProducts,
  hasBuiltinProduct,
  isBuiltinProductRegistered,
  listBuiltinProducts,
  readBuiltinProductsRegistry,
  setBuiltinProductsRegistry,
  type BuiltinProductRow,
  type BuiltinProductsRegistry,
} from "../../infrastructure/builtin-product-registry";
import { transaction } from "../../infrastructure/postgres-transaction";
import { listStoredProducts } from "../../infrastructure/product-storage-client";
import { lockProducts } from "../../infrastructure/product-write-lock";
import { runWithLogContext } from "../../logging/log-context";
import { createLogger } from "../../logging/logger";
import { HttpError } from "../../utils/errors";
import { readPanelComponentCatalogue, validateProjectionComponent } from "./component-catalogue";
import { validateBuiltinProductReferences } from "./references";
import { platformTypeEntries } from "./type-table";
import { declaredProjectionAgents, entryDependencyCompiler } from "./entry-dependency-compiler";
import {
  compileRegisteredPanelRoots, deleteBoundEntryDependencies,
  removePanelDependencies, saveBoundEntryDependencies,
} from "./entry-dependency-store";
import { deliverPendingEntryDependencyPublications, readAffectedEntryRoots } from "./entry-dependency-publication";

export {
  getBuiltinProduct,
  getBuiltinProducts,
  hasBuiltinProduct,
  isBuiltinProductRegistered,
  listBuiltinProducts,
  readBuiltinProductsRegistry,
  type BuiltinProductRow,
  type BuiltinProductsRegistry,
};

const logger = createLogger("builtin-products");
const STARTUP_DEPENDENCY_ACTOR_ID = "system:workbench-startup";

const workspaceIdentity = z.object({
  panels: z.array(z.object({
    id: builtinProductIdSchema,
    input: productPanelInputSchema.pick({ name: true, description: true }).strip(),
  })).length(1),
});
const indexSchema = z.array(z.string().min(1).refine(directory =>
  !path.isAbsolute(directory) && !directory.split(/[\\/]/u).some(segment => segment === ".." || segment === "." || !segment),
"Expected a relative directory in the platform panel bundle"));
const projectionFileSchema = z.array(z.object({
  id: builtinProductIdSchema,
  input: z.union([builtinProductProjectionInputSchema, panelAuthoringInlineMemberSchema]),
}).strict());

async function optionalText(file: string) {
  try { return await readFile(file, "utf8"); }
  catch (error) {
    if (error instanceof Error && "code" in error && error.code === "ENOENT") return undefined;
    throw error;
  }
}

export async function readBuiltinProducts(root: string) {
  const index = await optionalText(path.join(root, "index.json"));
  const directories = index === undefined ? [] : indexSchema.parse(JSON.parse(index));
  const panels = new Map<string, BuiltinProductPanelInput>();
  const projections = new Map<string, BuiltinProductProjectionInput>();
  if (!directories.length) return { panels, projections };
  const catalogue = await readPanelComponentCatalogue();
  const readCatalogue = async () => catalogue;
  const components = [...catalogue.components.values()];
  const typeTable = { objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(platformTypeEntries())) };

  for (const relative of directories) {
    const directory = path.join(root, relative);
    try {
      const [registration, descriptor, html, module, recipes, projectionFile] = await Promise.all([
        readFile(path.join(directory, "registration.json"), "utf8"),
        readFile(path.join(directory, "panel.json"), "utf8"),
        readFile(path.join(directory, "panel.html"), "utf8"),
        optionalText(path.join(directory, "panel.mjs")),
        optionalText(path.join(directory, "recipes.md")),
        optionalText(path.join(directory, "projections.json")),
      ]);
      const { panels: [identity] } = workspaceIdentity.parse(JSON.parse(registration));
      const { content, manifest, ...metadata } = z.object({
        manifest: panelAuthoringManifestSchema,
        content: productPanelInputSchema.shape.content.pick({ messages: true }).strict().optional(),
        template: productPanelInputSchema.shape.template,
        theme: productPanelInputSchema.shape.theme,
      }).strict().parse(JSON.parse(descriptor));
      const { state, members, ...declaration } = manifest;
      if (module !== undefined) await panelModuleImports(module);
      const addProjection = (id: string, input: BuiltinProductProjectionInput) => {
        if (projections.has(id)) throw new Error(`Duplicate platform projection '${id}'`);
        projections.set(id, input);
      };
      const expandProjection = (name: string, definition: z.infer<typeof panelAuthoringInlineMemberSchema>) => {
        const { projection, placement } = expandPanelAuthoringMember(name, definition, { state, components, typeTable });
        const input = builtinProductProjectionInputSchema.parse({
          ...projection, visibility: "platform", name: definition.name ?? name, description: definition.description ?? name,
        });
        return { input, placement };
      };
      if (projectionFile !== undefined) {
        for (const { id, input } of projectionFileSchema.parse(JSON.parse(projectionFile))) {
          addProjection(id, "component" in input ? expandProjection(id, input).input : input);
        }
      }
      const placements = Object.fromEntries(Object.entries(members).map(([member, definition]) => {
        if (!("component" in definition)) return [member, definition];
        const id = builtinProductIdSchema.parse(definition.id);
        const { input, placement } = expandProjection(member, definition);
        addProjection(id, input);
        return [member, { ...placement, target: { projectionId: id } }];
      }));
      const { id, input } = identity!;
      if (panels.has(id)) throw new Error(`Duplicate platform panel '${id}'`);
      panels.set(id, builtinProductPanelInputSchema.parse({
        ...input, ...metadata, visibility: "platform", manifest: { ...declaration, state, members: placements },
        content: { ...content, html, ...(module === undefined ? {} : { module }), ...(recipes === undefined ? {} : { recipes }) },
      }));
    } catch (cause) {
      throw new Error(`Cannot register platform panel directory '${relative}': ${cause instanceof Error ? cause.message : String(cause)}`, { cause });
    }
  }
  for (const [id, projection] of projections) {
    if (panels.has(id)) throw new Error(`Platform product ID '${id}' is declared as a panel and a projection`);
    for (const { target, field } of declaredProjectionAgents(projection)) {
      if (target.kind === "id") {
        throw new Error(`Platform projection '${id}' cannot bind a domain object: ${field}.id`);
      }
    }
    await validateProjectionComponent(id, projection, readCatalogue);
  }
  await validateBuiltinProductReferences(panels, projections, readCatalogue);
  return { panels, projections };
}

function defaultBuiltinPanelsRoot() {
  return path.join(runtimeRoot(), "dist", "builtin-panels");
}

/** Validate and load the deployment's complete platform collection into the process-local read-only registry. */
export async function registerBuiltinProducts(root = defaultBuiltinPanelsRoot()): Promise<BuiltinProductsRegistry> {
  const { panels, projections } = await readBuiltinProducts(root);
  return setBuiltinProductsRegistry(panels, projections);
}

/** Return the active in-memory registry, loading it once from disk if not yet initialized (or reloading an explicit root). */
export async function loadBuiltinProductsRegistry(root?: string): Promise<BuiltinProductsRegistry> {
  const registry = readBuiltinProductsRegistry();
  if (root !== undefined || !registry.loaded) {
    return registerBuiltinProducts(root ?? defaultBuiltinPanelsRoot());
  }
  return registry;
}

/** Bootstrap the closure for existing entries. Read only identities until the owner selects the formal roots. */
export async function installRegisteredPanelDependencies() {
  const [storedPanels, storedDetails] = await Promise.all([
    listStoredProducts({ allDomains: true, kind: "PANEL", includeDefinition: false }),
    listStoredProducts({ allDomains: true, kind: "OBJECT_DETAIL", includeDefinition: true }),
  ]);

  const panelsByDomain = new Map<string, string[]>();
  const detailPanelsByDomain = new Map<string, Set<string>>();
  for (const item of storedPanels.items) {
    if (isBuiltinProductId(item.id)) continue;
    const ids = panelsByDomain.get(item.domainId) ?? [];
    ids.push(item.id);
    panelsByDomain.set(item.domainId, ids);
  }
  for (const item of storedDetails.items) {
    const panelId = typeof item.definition?.panelId === "string" ? item.definition.panelId : undefined;
    const ids = detailPanelsByDomain.get(item.domainId) ?? new Set<string>();
    if (panelId) ids.add(panelId);
    detailPanelsByDomain.set(item.domainId, ids);
  }
  const allDomainIds = [...new Set([...panelsByDomain.keys(), ...detailPanelsByDomain.keys()])].sort((a, b) => a.localeCompare(b));

  await transaction(async client => {
    const builtinPanelIds = listBuiltinProducts("panel").map(({ id }) => id);
    const knownPanels = [...new Set([...builtinPanelIds, ...[...panelsByDomain.values()].flat()])];
    const entries = knownPanels.length ? await readAffectedEntryRoots(null, knownPanels) : [];
    const scopes = new Map<string, AffectedEntryRoot[]>(allDomainIds.map(domainId => [domainId, []]));
    for (const entry of entries) {
      const scope = entry.domainId ?? "";
      const group = scopes.get(scope) ?? [];
      group.push(entry);
      scopes.set(scope, group);
    }
    for (const [scope, registeredRoots] of [...scopes].sort(([a], [b]) => a.localeCompare(b))) {
      const domainId = scope || null;
      await lockProducts(client, { domainId: scope });
      const roots = new Set([...(detailPanelsByDomain.get(scope) ?? []), ...registeredRoots.flatMap(({ roots }) => roots.panelIds)]);
      const failedPanels = new Set<string>();
      if (domainId !== null) {
        for (const panelId of roots) {
          if (isBuiltinProductId(panelId)) continue;
          await client.query("SAVEPOINT compile_registered_panel");
          try {
            await compileRegisteredPanelRoots(client, domainId, [panelId]);
            await client.query("RELEASE SAVEPOINT compile_registered_panel");
          } catch (error) {
            if (!(error instanceof HttpError)) throw error;
            await client.query("ROLLBACK TO SAVEPOINT compile_registered_panel");
            await client.query("RELEASE SAVEPOINT compile_registered_panel");
            failedPanels.add(panelId);
            await removePanelDependencies(client, domainId, STARTUP_DEPENDENCY_ACTOR_ID, panelId);
            runWithLogContext({ domainId }, () => {
              logger.warn(
                `Skipped registered panel '${panelId}' in domain '${domainId}' during startup dependency compilation: ${error.message}`,
                { name: error.name, code: error.code },
              );
            });
          }
        }
      }
      const compile = entryDependencyCompiler(client, domainId);
      for (const { entryId, roots: { boundPanelRoot } } of registeredRoots) {
        if (!boundPanelRoot || failedPanels.has(boundPanelRoot.panelId)) continue;
        if (domainId === null) {
          await saveBoundEntryDependencies(client, scope, entryId, boundPanelRoot,
            await compile(boundPanelRoot.panelId, boundPanelRoot.inputs));
          continue;
        }
        await client.query("SAVEPOINT compile_bound_panel");
        try {
          await saveBoundEntryDependencies(client, scope, entryId, boundPanelRoot,
            await compile(boundPanelRoot.panelId, boundPanelRoot.inputs));
          await client.query("RELEASE SAVEPOINT compile_bound_panel");
        } catch (error) {
          if (!(error instanceof HttpError)) throw error;
          await client.query("ROLLBACK TO SAVEPOINT compile_bound_panel");
          await client.query("RELEASE SAVEPOINT compile_bound_panel");
          await deleteBoundEntryDependencies(client, scope, entryId);
          runWithLogContext({ domainId }, () => {
            logger.warn(
              `Skipped bound registered panel '${boundPanelRoot.panelId}' for entry '${entryId}' in domain '${domainId}' during startup dependency compilation: ${error.message}`,
              { name: error.name, code: error.code },
            );
          });
        }
      }
    }
  });
  await deliverPendingEntryDependencyPublications();
}
