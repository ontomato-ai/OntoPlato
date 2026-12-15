import { listBuiltinPanels } from "@ontomato/builtin-panels";
import { ADD_FAVORITE, RENAME_AGENT_SESSION } from "@ontomato/contracts/platform-object-types";
import { platformTypeTableEntrySchema } from "@ontomato/contracts/platform-type-table";
import { describe, expect, it, vi } from "vitest";
import { z } from "zod";
import { components } from "../../../../../apps-sdk/src/catalogue";
import { parseBuiltinPanelCollection } from "../builtin-panel-source";
import { readPanelComponentCatalogue } from "../component-catalogue";
import { describeServerOperation, registeredPanelOperation } from "../server-operations";
import { platformTypeEntries } from "../type-table";

vi.mock("../../app-builder/sdk", () => ({
  readCurrentAppSdkComponents: async () => ({
    version: "test",
    digest: "0".repeat(64),
    catalogue: {
      version: "test",
      components: components.map((component) => ({
        ...component,
        ports: { props: [], slots: [], events: [] },
      })),
    },
  }),
}));

const LOCALES = ["en", "zh-CN", "zh-TW", "ar", "de", "fr", "it", "ja"] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isNullBranch(branch: unknown): boolean {
  return isRecord(branch) && (branch.type === "null" || (Object.hasOwn(branch, "const") && branch.const === null));
}

function unwrapNullable(schema: Record<string, unknown>): Record<string, unknown> {
  for (const keyword of ["anyOf", "oneOf"] as const) {
    const branches = schema[keyword];
    if (!Array.isArray(branches)) continue;
    const nonNull = branches.filter((branch) => !isNullBranch(branch));
    const [inner] = nonNull;
    if (nonNull.length === 1 && isRecord(inner) && !Object.hasOwn(inner, "const")) {
      const { [keyword]: _drop, ...outer } = schema;
      return unwrapNullable({ ...inner, ...outer, type: inner.type ?? outer.type });
    }
  }
  return schema;
}

function primaryType(type: unknown): string | undefined {
  if (typeof type === "string") return type;
  if (Array.isArray(type)) return type.find((item): item is string => typeof item === "string" && item !== "null");
  return undefined;
}

function stripHtmlCommentsAndStyles(html: string): string {
  return html
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/<style\b[\s\S]*?<\/style>/gi, "");
}

interface RenderedSlotUsage {
  readonly renderedAsProjection: boolean;
  readonly templateParameterKeys: ReadonlySet<string>;
}

/** Finds `<projection slot="...">` usages in a panel template and extracts any inline `:values="{ parameters: { ... } }"` keys. */
function collectRenderedSlots(html: string): Map<string, RenderedSlotUsage> {
  const cleaned = stripHtmlCommentsAndStyles(html);
  const usages = new Map<string, { renderedAsProjection: boolean; templateParameterKeys: Set<string> }>();
  for (const match of cleaned.matchAll(/<projection\b([^>]*)>/gi)) {
    const attrs = match[1] ?? "";
    const slotMatch = /\bslot\s*=\s*["']([^"']+)["']/i.exec(attrs);
    if (!slotMatch) continue;
    const slot = slotMatch[1]!;
    const entry = usages.get(slot) ?? { renderedAsProjection: true, templateParameterKeys: new Set<string>() };
    const valuesMatch = /(?::|v-bind:)values\s*=\s*(?:"([^"]*)"|'([^']*)')/i.exec(attrs);
    const valuesExpr = valuesMatch?.[1] ?? valuesMatch?.[2] ?? "";
    const paramsMatch = /\bparameters\s*:\s*\{([^}]*)\}/.exec(valuesExpr);
    if (paramsMatch) {
      for (const keyMatch of paramsMatch[1]!.matchAll(/(?:["']([^"']+)["']|\b([A-Za-z_$][\w$]*))\s*(?::|,|$)/g)) {
        const key = keyMatch[1] ?? keyMatch[2];
        if (key) entry.templateParameterKeys.add(key);
      }
    }
    usages.set(slot, entry);
  }
  return usages;
}

interface ExtractedSchemaField {
  readonly name: string;
  readonly required: boolean;
  readonly schema: Record<string, unknown>;
}

/**
 * Mirrors `@ontomato/panel-runtime`'s `operationInputFields` traversal to identify every field
 * that `OperationInputDialog` would render for an owner's `inputSchema`.
 */
function extractDialogFields(
  inputSchema: Record<string, unknown>,
  excludeKeys: ReadonlySet<string>,
  uploadPointers: ReadonlySet<string>,
): ExtractedSchemaField[] {
  const properties = isRecord(inputSchema.properties) ? inputSchema.properties : null;
  if (!properties) return [];
  const keys = Object.keys(properties);
  const enveloped =
    keys.length === 1
    && keys[0] === "values"
    && isRecord(properties.values)
    && primaryType(properties.values.type) === "object"
    && isRecord(properties.values.properties);
  const root = enveloped ? (properties.values as Record<string, unknown>) : inputSchema;
  const rootProperties = root.properties as Record<string, unknown>;
  const required = new Set(
    Array.isArray(root.required) ? root.required.filter((item): item is string => typeof item === "string") : [],
  );
  const fields: ExtractedSchemaField[] = [];
  for (const [name, raw] of Object.entries(rootProperties)) {
    if (excludeKeys.has(name) || !isRecord(raw)) continue;
    const schema = unwrapNullable(raw);
    const pointer = `${enveloped ? "/values" : ""}/${name}`;
    if (uploadPointers.has(pointer)) {
      fields.push({ name, required: required.has(name), schema });
      continue;
    }
    if (!enveloped && primaryType(schema.type) === "object" && isRecord(schema.properties)) {
      const nestedRequired = new Set(
        Array.isArray(schema.required) ? schema.required.filter((item): item is string => typeof item === "string") : [],
      );
      for (const [childName, childRaw] of Object.entries(schema.properties)) {
        if (!isRecord(childRaw)) continue;
        const childPointer = `${pointer}/${childName}`;
        if (excludeKeys.has(childName) || excludeKeys.has(childPointer)) continue;
        fields.push({
          name: childPointer,
          required: required.has(name) && nestedRequired.has(childName),
          schema: unwrapNullable(childRaw),
        });
      }
      continue;
    }
    fields.push({ name, required: required.has(name), schema });
  }
  return fields;
}

function rowActionOperationNames(config: Record<string, unknown> | undefined): Set<string> {
  const names = new Set<string>();
  const rowActions = isRecord(config?.rowActions) ? config.rowActions : null;
  const items = Array.isArray(rowActions?.items) ? rowActions.items : [];
  for (const item of items) {
    if (isRecord(item) && item.kind === "operation" && typeof item.operation === "string") {
      names.add(item.operation);
    }
  }
  return names;
}

describe("builtin panel generic operation dialog field localization", () => {
  it("ensures every field collected by OperationInputDialog in shipped built-in panels has an owner-localized title in all 8 locales", async () => {
    const typeTable = {
      objectTypes: z.record(platformTypeTableEntrySchema).parse(Object.fromEntries(platformTypeEntries())),
    };
    const catalogue = await readPanelComponentCatalogue();
    const { panels, projections } = await parseBuiltinPanelCollection(listBuiltinPanels(), {
      components: [...catalogue.components.values()],
      typeTable,
    });

    const missingLabels: string[] = [];
    let checkedDialogBindings = 0;

    for (const [panelId, panel] of panels) {
      const renderedSlots = collectRenderedSlots(panel.content.html);
      const members = panel.manifest?.members ?? {};
      for (const [slotName, member] of Object.entries(members)) {
        const target = member.target as { projectionId?: string; candidates?: { projectionIds?: string[] } };
        const projIds = target.projectionId
          ? [target.projectionId]
          : target.candidates?.projectionIds ?? [];
        const slotUsage = renderedSlots.get(slotName);

        for (const projId of projIds) {
          const projection = projections.get(projId);
          if (!projection) continue;

          const componentId = projection.componentId;
          const isButton = componentId === "@ontomato/sdk:OperationButton";
          const isListOrGrid =
            componentId === "@ontomato/sdk:ObjectList" || componentId === "@ontomato/sdk:GroupedGrid";
          const isHeader = componentId === "@ontomato/sdk:ObjectHeader";
          if (!isButton && !isListOrGrid && !isHeader) continue;

          // Non-rendered OperationButton slots are script-driven via usePanelOperation or trigger-only wrappers.
          if (isButton && !slotUsage?.renderedAsProjection) continue;

          const configuredRowOps = isListOrGrid
            ? rowActionOperationNames(projection.config as Record<string, unknown> | undefined)
            : null;

          for (const [opName, binding] of Object.entries(projection.operations ?? {})) {
            if (isListOrGrid && !configuredRowOps!.has(opName) && !(binding.target && "row" in binding.target)) {
              continue;
            }
            const opId = binding.operation?.id;
            if (!opId) continue;
            const registered = registeredPanelOperation(opId);
            if (!registered) continue;

            const { handler, declaration } = registered;
            if (handler.kind === "form.save") continue;
            const hasDeclaredReadInputs = member.readOperationInputs?.[opName] !== undefined;
            if (handler.effect === "read" && (declaration.target.source === "draft" || hasDeclaredReadInputs)) continue;
            const hasDeclaredDraft = member.operationDrafts?.[opName] !== undefined;
            if (handler.effect === "write" && hasDeclaredDraft) continue;
            // Operations with dynamic owner inputForms build localized schemas at read time from owner facts.
            if (handler.inputForm && (handler.inputForm.reads.length > 0 || handler.inputForm.readsForTarget)) continue;

            const boundParams = new Set(Object.keys(binding.params ?? {}));
            const templateParams = isButton ? (slotUsage?.templateParameterKeys ?? new Set<string>()) : new Set<string>();
            checkedDialogBindings += 1;

            for (const locale of LOCALES) {
              const descriptor = await describeServerOperation(handler, locale, slotName);
              const uploadPointers = new Set((descriptor.uploads ?? []).map((upload) => upload.input));
              const fields = extractDialogFields(
                descriptor.inputSchema as Record<string, unknown>,
                boundParams,
                uploadPointers,
              );
              if (fields.length === 0) continue;

              // OperationButton skips OperationInputDialog when template `:values="{ parameters }"` provides all required fields.
              if (
                isButton
                && templateParams.size > 0
                && fields.every((field) => !field.required || templateParams.has(field.name))
              ) {
                continue;
              }

              for (const field of fields) {
                const title = typeof field.schema.title === "string" ? field.schema.title.trim() : "";
                if (!title) {
                  missingLabels.push(`${panelId}/${slotName}.${opName} (${opId}) [${locale}]: field '${field.name}' has no localized title`);
                }
                if (Array.isArray(field.schema.enum)) {
                  const branches = [
                    ...(Array.isArray(field.schema.oneOf) ? field.schema.oneOf : []),
                    ...(Array.isArray(field.schema.anyOf) ? field.schema.anyOf : []),
                  ];
                  for (const option of field.schema.enum) {
                    const hasOptionTitle = branches.some(
                      (branch) =>
                        isRecord(branch)
                        && Object.hasOwn(branch, "const")
                        && branch.const === option
                        && typeof branch.title === "string"
                        && branch.title.trim().length > 0,
                    );
                    if (!hasOptionTitle) {
                      missingLabels.push(
                        `${panelId}/${slotName}.${opName} (${opId}) [${locale}]: enum option '${String(option)}' of '${field.name}' has no localized title`,
                      );
                    }
                  }
                }
              }
            }
          }
        }
      }
    }

    expect(checkedDialogBindings).toBeGreaterThan(0);
    expect(missingLabels).toEqual([]);
  });

  it("keeps favorites.add free of input parameters and localizes agentSessions.rename in all 8 locales", async () => {
    const addFavorite = registeredPanelOperation(ADD_FAVORITE);
    expect(addFavorite).toBeDefined();
    expect(addFavorite!.handler.inputSchema.safeParse({}).success).toBe(true);
    expect(addFavorite!.handler.inputSchema.safeParse({ title: "Custom title" }).success).toBe(false);
    const addDesc = await describeServerOperation(addFavorite!.handler, "zh-CN");
    expect(extractDialogFields(addDesc.inputSchema as Record<string, unknown>, new Set(), new Set())).toEqual([]);

    const renameSession = registeredPanelOperation(RENAME_AGENT_SESSION);
    expect(renameSession).toBeDefined();
    for (const locale of LOCALES) {
      const desc = await describeServerOperation(renameSession!.handler, locale);
      const fields = extractDialogFields(desc.inputSchema as Record<string, unknown>, new Set(), new Set());
      expect(fields).toHaveLength(1);
      expect(fields[0]!.name).toBe("title");
      expect(typeof fields[0]!.schema.title).toBe("string");
      expect((fields[0]!.schema.title as string).trim().length, locale).toBeGreaterThan(0);
    }
  });
});
