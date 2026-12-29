import { readFile } from "node:fs/promises";
import path from "node:path";
import { z } from "zod";
import { expandPanelAuthoringMember } from "@ontomato/contracts/panel-authoring-expansion";
import { panelAuthoringInlineMemberSchema, panelAuthoringManifestSchema } from "@ontomato/contracts/panel-authoring";
import { validatePanelStagedReads } from "@ontomato/contracts/panel-projection";
import { panelModuleImports } from "@ontomato/contracts/panel-module";
import { builtinProductIdSchema } from "@ontomato/contracts/product-record-id";
import {
  builtinProductPanelInputSchema,
  builtinProductProjectionInputSchema,
  productPanelInputSchema,
  type BuiltinProductPanelInput,
  type BuiltinProductProjectionInput,
} from "@ontomato/contracts/product-panels";

const workspaceIdentitySchema = z.object({
  panels: z.array(z.object({
    id: builtinProductIdSchema,
    input: productPanelInputSchema.pick({ name: true, description: true }).strip(),
  })).length(1),
});

const descriptorSchema = z.object({
  manifest: panelAuthoringManifestSchema,
  content: productPanelInputSchema.shape.content.pick({ messages: true }).strict().optional(),
  template: productPanelInputSchema.shape.template,
  theme: productPanelInputSchema.shape.theme,
}).strict();

const projectionFileSchema = z.array(z.object({
  id: builtinProductIdSchema,
  input: z.union([builtinProductProjectionInputSchema, panelAuthoringInlineMemberSchema]),
}).strict());

type ExpansionContext = Parameters<typeof expandPanelAuthoringMember>[2];

export interface BuiltinPanelSourceEntry {
  dir: string;
  relative: string;
}

export async function optionalTextFile(file: string): Promise<string | undefined> {
  try {
    return (await readFile(file, "utf8")).replace(/\r\n/g, "\n");
  } catch (error) {
    if (error instanceof Error && "code" in error && error.code === "ENOENT") return undefined;
    throw error;
  }
}

/**
 * Parse and expand built-in panel directories (inline and external projections) using one shared pipeline
 * consumed by both the workbench runtime loader and the static Java catalog generator.
 */
export async function parseBuiltinPanelCollection(
  entries: readonly BuiltinPanelSourceEntry[],
  options: {
    components: ExpansionContext["components"];
    typeTable: ExpansionContext["typeTable"];
  },
): Promise<{
  panels: Map<string, BuiltinProductPanelInput>;
  projections: Map<string, BuiltinProductProjectionInput>;
}> {
  const panels = new Map<string, BuiltinProductPanelInput>();
  const projections = new Map<string, BuiltinProductProjectionInput>();

  for (const { dir, relative } of entries) {
    try {
      const [registration, descriptor, html, module, recipes, projectionFile] = await Promise.all([
        readFile(path.join(dir, "registration.json"), "utf8"),
        readFile(path.join(dir, "panel.json"), "utf8"),
        readFile(path.join(dir, "panel.html"), "utf8").then(text => text.replace(/\r\n/g, "\n")),
        optionalTextFile(path.join(dir, "panel.mjs")),
        optionalTextFile(path.join(dir, "recipes.md")),
        optionalTextFile(path.join(dir, "projections.json")),
      ]);
      const { panels: [identity] } = workspaceIdentitySchema.parse(JSON.parse(registration));
      const { content, manifest, ...metadata } = descriptorSchema.parse(JSON.parse(descriptor));
      const { state, members, ...declaration } = manifest;
      if (module !== undefined) await panelModuleImports(module);

      const addProjection = (id: string, input: BuiltinProductProjectionInput) => {
        if (projections.has(id)) throw new Error(`Duplicate platform projection '${id}'`);
        projections.set(id, input);
      };
      const expandProjection = (name: string, definition: z.infer<typeof panelAuthoringInlineMemberSchema>) => {
        const { projection, placement } = expandPanelAuthoringMember(name, definition, {
          state,
          components: options.components,
          typeTable: options.typeTable,
        });
        const input = builtinProductProjectionInputSchema.parse({
          ...projection,
          visibility: "platform",
          name: definition.name ?? name,
          description: definition.description ?? name,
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
        ...input,
        ...metadata,
        visibility: "platform",
        manifest: { ...declaration, state, members: placements },
        content: {
          ...content,
          html,
          ...(module === undefined ? {} : { module }),
          ...(recipes === undefined ? {} : { recipes }),
        },
      }));
    } catch (cause) {
      throw new Error(
        `Cannot parse platform panel directory '${relative}': ${cause instanceof Error ? cause.message : String(cause)}`,
        { cause },
      );
    }
  }

  for (const id of projections.keys()) {
    if (panels.has(id)) {
      throw new Error(`Platform product ID '${id}' is declared as a panel and a projection`);
    }
  }

  for (const panel of panels.values()) {
    validatePanelStagedReads(panel.manifest.members, member => {
      const target = panel.manifest.members[member]?.target;
      return target && "projectionId" in target ? projections.get(target.projectionId) : undefined;
    });
  }
  return { panels, projections };
}
