import { presentedRegisteredDataRead, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { z } from "zod";
import {
  multiDataSourceType,
  sandboxCapabilitySchema,
  type DataAdapterConnection,
  type DataAdapterInfo,
  type DataSourceEntry,
  type MultiDataSourceDefinition,
} from "@ontomato/contracts/data-adapters";
import type { FormFieldError, PanelFormOption } from "@ontomato/contracts/form-fields";
import {
  type PanelFormDescription,
  type PanelFormField,
  type PanelFormRequest,
  type PanelFormSection,
  type PanelFormValues,
} from "@ontomato/contracts/panel-projection";
import { DATA_ADAPTER_CONFIG } from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { ownerOperationCatalog } from "../product-panels/owner-operation-catalog";
import { operationTextFor } from "../product-panels/owner-operation";

/*
 * Presents the Java configuration owner's form reads for the data adapters settings panel.
 * Saved connection secrets are represented as blank inputs.
 */

const DOMAIN_KEY = "domain";
const SECRET_MASK = "******";
const adapterText = operationTextFor(ownerOperationCatalog.locales);
const SECRET_NAME_RE = /(password|secret|token|private.?key|access.?key|api.?key)/i;
const FULL_WIDTH_FIELD_NAMES = new Set(["url", "jdbcUrl", "hosts", "httpPath", "privateKey", "serverHostname"]);

const KNOWN_FIELD_LABEL_KEYS: Readonly<Record<string, string>> = {
  url: "panels.dataAdapters.connectionFields.url",
  jdbcUrl: "panels.dataAdapters.connectionFields.url",
  company: "panels.dataAdapters.connectionFields.company",
  user: "panels.dataAdapters.connectionFields.user",
  password: "panels.dataAdapters.connectionFields.password",
  account: "panels.dataAdapters.connectionFields.account",
  warehouse: "panels.dataAdapters.connectionFields.warehouse",
  role: "panels.dataAdapters.connectionFields.role",
  database: "panels.dataAdapters.connectionFields.database",
  schema: "panels.dataAdapters.connectionFields.schema",
  catalog: "panels.dataAdapters.connectionFields.catalog",
  serverHostname: "panels.dataAdapters.connectionFields.serverHostname",
  host: "panels.dataAdapters.connectionFields.host",
  port: "panels.dataAdapters.connectionFields.port",
  httpPath: "panels.dataAdapters.connectionFields.httpPath",
  token: "panels.dataAdapters.connectionFields.accessToken",
  accessToken: "panels.dataAdapters.connectionFields.accessToken",
  privateKey: "panels.dataAdapters.connectionFields.privateKey",
  clientId: "panels.dataAdapters.connectionFields.clientId",
  clientSecret: "panels.dataAdapters.connectionFields.clientSecret",
  tenantId: "panels.dataAdapters.connectionFields.tenantId",
  project: "panels.dataAdapters.connectionFields.project",
  dataset: "panels.dataAdapters.connectionFields.dataset",
  region: "panels.dataAdapters.connectionFields.region",
};

const dataAdapterFieldInfoSchema = z.object({
  name: z.string().min(1),
  label: z.string().nullish(),
  required: z.boolean().optional(),
  secret: z.boolean().optional(),
  example: z.string().nullish(),
  fullWidth: z.boolean().optional(),
}).passthrough();

const dataAdapterInfoSchema = z.object({
  type: z.string().min(1),
  label: z.string().min(1),
  requiresJoinFields: z.boolean().optional().default(true),
  fields: z.array(z.string()).optional().default([]),
  examples: z.record(z.string(), z.string().nullish()).optional().default({}).transform((record) =>
    Object.fromEntries(
      Object.entries(record).flatMap(([k, v]) => (typeof v === "string" ? [[k, v]] : [])),
    ) as Partial<Record<string, string>>,
  ),
  fieldInfos: z.array(dataAdapterFieldInfoSchema).optional(),
}).passthrough();

const dataAdaptersPayloadSchema = z.object({
  currentType: z.string().nullish().transform((v) => v ?? ""),
  adapters: z.array(dataAdapterInfoSchema).default([]),
}).passthrough();

const connectionMapSchema = z.record(z.string(), z.string().nullish()).transform((record) =>
  Object.fromEntries(
    Object.entries(record).flatMap(([k, v]) => (typeof v === "string" ? [[k, v]] : [])),
  ) as DataAdapterConnection,
);

const dataSourceEntrySchema = z.object({
  id: z.string().default(""),
  label: z.string().nullish().transform((v) => v ?? ""),
  adapterType: z.string().default(""),
  readOnly: z.boolean().optional().default(false),
  builtin: z.boolean().optional(),
  connection: connectionMapSchema.nullish().transform((v) => v ?? {}),
}).passthrough();

const multiDataSourceSchema = z.object({
  dataSources: z.array(dataSourceEntrySchema).nullish().transform((v) => v ?? []),
  classes: z.array(z.object({ forOntoMap: z.string(), sourceId: z.string() }).passthrough()).nullish().transform((v) => v ?? []),
  relationships: z.array(z.object({ forOntoMap: z.string(), realEdge: z.string() }).passthrough()).nullish().transform((v) => v ?? []),
}).passthrough();

const businessConfigPayloadSchema = z.object({
  sandboxCapability: sandboxCapabilitySchema.optional(),
  dataAdapter: z.string().nullish().transform((v) => v ?? ""),
  dataAdapterConnections: z.record(z.string(), connectionMapSchema.nullish()).nullish().transform((map) => {
    const out: Record<string, DataAdapterConnection> = {};
    for (const [k, v] of Object.entries(map ?? {})) {
      if (v) out[k] = v;
    }
    return out;
  }),
  multiDataSource: multiDataSourceSchema.nullish().transform((v) => (v ?? null) as MultiDataSourceDefinition | null),
}).passthrough();

const ontologyOutlineSchema = z.object({
  classDefs: z.array(z.object({ name: z.string() }).passthrough()).nullish().transform((v) => v ?? []),
  relationshipDefs: z.record(z.string(), z.object({ fromClass: z.string(), toClass: z.string() }).passthrough()).nullish().transform((v) => v ?? {}),
}).passthrough().transform(({ classDefs, relationshipDefs }) => ({
  classNames: classDefs.map(({ name }) => name),
  relationships: Object.entries(relationshipDefs).map(([name, { fromClass, toClass }]) => ({
    name,
    fromClass,
    toClass,
  })),
}));

type BusinessConfigView = z.output<typeof businessConfigPayloadSchema>;
type OntologyOutline = z.output<typeof ontologyOutlineSchema>;

interface NormalizedFieldInfo {
  name: string;
  label: string | null;
  required: boolean;
  secret: boolean;
  example: string | null;
  fullWidth: boolean;
}

type MultiSourceRowDraft = {
  id: string;
  label: string;
  readOnly: boolean;
  adapter: {
    adapterType: string;
    connection: Record<string, string>;
  };
};

function escapeJsonPointer(token: string): string {
  return token.replaceAll("~", "~0").replaceAll("/", "~1");
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function requireDomainKey(primaryKey: string) {
  if (primaryKey !== DOMAIN_KEY) {
    throw new HttpError(404, "Data adapter configuration not found", "NOT_FOUND");
  }
}

function humanizeFieldName(name: string): string {
  return name
    .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^./, (ch) => ch.toUpperCase());
}

function normalizeAdapterFields(adapter: DataAdapterInfo): NormalizedFieldInfo[] {
  if (adapter.fieldInfos && adapter.fieldInfos.length > 0) {
    return adapter.fieldInfos.map((info) => ({
      name: info.name,
      label: info.label ?? null,
      required: Boolean(info.required),
      secret: Boolean(info.secret || SECRET_NAME_RE.test(info.name)),
      example: info.example ?? adapter.examples?.[info.name] ?? null,
      fullWidth: Boolean(info.fullWidth || FULL_WIDTH_FIELD_NAMES.has(info.name)),
    }));
  }
  return (adapter.fields ?? []).map((name) => ({
    name,
    label: null,
    required: false,
    secret: SECRET_NAME_RE.test(name),
    example: adapter.examples?.[name] ?? null,
    fullWidth: FULL_WIDTH_FIELD_NAMES.has(name),
  }));
}

function fieldLabel(field: NormalizedFieldInfo, locale?: string): string {
  if (field.label) return field.label;
  const key = KNOWN_FIELD_LABEL_KEYS[field.name];
  if (key) {
    return adapterText(locale, key);
  }
  return humanizeFieldName(field.name);
}

function hasSavedSecretValue(connection: DataAdapterConnection | undefined, fieldName: string): boolean {
  const stored = connection?.[fieldName];
  return typeof stored === "string" && stored.length > 0;
}

function storedConnectionToFormValues(
  adapter: DataAdapterInfo | undefined,
  stored: DataAdapterConnection | undefined,
): Record<string, string> {
  if (!adapter) return {};
  const result: Record<string, string> = {};
  for (const field of normalizeAdapterFields(adapter)) {
    if (field.secret) {
      // Never echo the backend's secret mask (`******`) into editable form values.
      result[field.name] = "";
    } else {
      result[field.name] = stored?.[field.name] ?? "";
    }
  }
  return result;
}

function sanitizeIncomingConnectionValues(
  adapter: DataAdapterInfo | undefined,
  incoming: Record<string, unknown> | undefined,
): Record<string, string> {
  if (!adapter) return {};
  const result: Record<string, string> = {};
  for (const field of normalizeAdapterFields(adapter)) {
    const raw = incoming?.[field.name];
    result[field.name] = typeof raw === "string" ? raw : "";
  }
  return result;
}

function buildConnectionField(
  field: NormalizedFieldInfo,
  path: string,
  hasSavedSecret: boolean,
  locale?: string,
  section?: string,
): PanelFormField {
  const label = fieldLabel(field, locale);
  const t = (key: string, params?: Record<string, unknown>) => tForLocale(locale, key, params);
  if (field.secret) {
    const required = hasSavedSecret ? false : field.required;
    return {
      path,
      ...(section ? { section } : {}),
      ...(field.fullWidth ? { fullWidth: true } : {}),
      label,
      ...(hasSavedSecret ? { help: t("panels.dataAdapters.secretSavedHelp") } : {}),
      required,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(required ? z.string().min(1) : z.string()),
      control: {
        kind: "text",
        secret: true,
        clearable: true,
        placeholder: hasSavedSecret ? SECRET_MASK : (field.example ?? SECRET_MASK),
      },
    };
  }
  return {
    path,
    ...(section ? { section } : {}),
    ...(field.fullWidth ? { fullWidth: true } : {}),
    label,
    required: field.required,
    readOnly: false,
    valueSchema: cachedZodToRuntimeJsonSchema(field.required ? z.string().min(1) : z.string()),
    control: {
      kind: "text",
      clearable: true,
      ...(field.example ? { placeholder: field.example } : {}),
    },
  };
}

/*
 * Built-in sources (`builtin: true`) are recognized and resolved by the data engine
 * (`BusinessConfigController.resolveBuiltInSources`). The panel displays them apart from the editable sources.
 */
function builtinSourcesOf(stored: MultiDataSourceDefinition | null): DataSourceEntry[] {
  return (stored?.dataSources ?? []).filter((entry) => entry.builtin === true);
}

function editableSourcesOf(stored: MultiDataSourceDefinition | null): DataSourceEntry[] {
  return (stored?.dataSources ?? []).filter((entry) => entry.builtin !== true);
}

type BuiltinSourceRow = { id: string; label: string; adapterType: string };

function builtinSourceRows(stored: MultiDataSourceDefinition | null): BuiltinSourceRow[] {
  return builtinSourcesOf(stored).map(({ id, label, adapterType }) => ({ id, label, adapterType }));
}

function normalizeMultiSourceRowsFromStored(
  stored: MultiDataSourceDefinition | null,
  sourceAdapters: readonly DataAdapterInfo[],
): MultiSourceRowDraft[] {
  const byType = new Map(sourceAdapters.map((a) => [a.type, a]));
  return editableSourcesOf(stored).map((entry) => ({
    id: entry.id ?? "",
    label: entry.label ?? "",
    readOnly: Boolean(entry.readOnly),
    adapter: {
      adapterType: entry.adapterType ?? "",
      connection: storedConnectionToFormValues(byType.get(entry.adapterType), entry.connection),
    },
  }));
}

function normalizeMultiSourceRowsFromIncoming(
  rawRows: unknown,
  sourceAdapters: readonly DataAdapterInfo[],
): MultiSourceRowDraft[] {
  if (!Array.isArray(rawRows)) return [];
  const byType = new Map(sourceAdapters.map((a) => [a.type, a]));
  return rawRows.map((row) => {
    const record = isPlainObject(row) ? row : {};
    const adapterObj = isPlainObject(record.adapter) ? record.adapter : {};
    const adapterType = typeof adapterObj.adapterType === "string"
      ? adapterObj.adapterType
      : (typeof record.adapterType === "string" ? record.adapterType : "");
    const rawConn = isPlainObject(adapterObj.connection)
      ? adapterObj.connection
      : (isPlainObject(record.connection) ? record.connection : {});
    const adapterInfo = byType.get(adapterType);
    const connection = adapterInfo
      ? sanitizeIncomingConnectionValues(adapterInfo, rawConn)
      : Object.fromEntries(
        Object.entries(rawConn).flatMap(([k, v]) => (typeof v === "string" ? [[k, v]] : [])),
      );
    return {
      id: typeof record.id === "string" ? record.id : "",
      label: typeof record.label === "string" ? record.label : "",
      readOnly: record.readOnly === true,
      adapter: {
        adapterType,
        connection,
      },
    };
  });
}

function extractIncomingClassRoutes(rawRoutes: unknown): Map<string, string> {
  const map = new Map<string, string>();
  if (!Array.isArray(rawRoutes)) return map;
  for (const row of rawRoutes) {
    if (!isPlainObject(row)) continue;
    const className = typeof row.className === "string" ? row.className : "";
    if (!className) continue;
    map.set(className, typeof row.sourceId === "string" ? row.sourceId : "");
  }
  return map;
}

function extractIncomingRealEdges(rawRoutes: unknown): Map<string, string> {
  const map = new Map<string, string>();
  if (!Array.isArray(rawRoutes)) return map;
  for (const row of rawRoutes) {
    if (!isPlainObject(row)) continue;
    const name = typeof row.relationship === "string" ? row.relationship : "";
    if (!name) continue;
    if (typeof row.realEdge === "string") {
      map.set(name, row.realEdge);
    }
  }
  return map;
}

type SourceCatalogEntry = {
  id: string;
  adapterType: string;
};

function normalizeSourceCatalogFromStored(
  stored: MultiDataSourceDefinition | null,
  sourceAdapters: readonly DataAdapterInfo[],
): SourceCatalogEntry[] {
  return normalizeMultiSourceRowsFromStored(stored, sourceAdapters).map((row) => ({
    id: row.id.trim(),
    adapterType: row.adapter.adapterType,
  }));
}

function normalizeSourceCatalogFromIncoming(raw: unknown): SourceCatalogEntry[] | null {
  if (!Array.isArray(raw)) return null;
  const entries: SourceCatalogEntry[] = [];
  for (const item of raw) {
    if (!isPlainObject(item)) continue;
    entries.push({
      id: typeof item.id === "string" ? item.id.trim() : "",
      adapterType: typeof item.adapterType === "string" ? item.adapterType.trim() : "",
    });
  }
  return entries;
}

function connectionErrors(
  adapter: DataAdapterInfo,
  draft: Record<string, string>,
  stored: DataAdapterConnection | undefined,
  locale?: string,
): FormFieldError[] {
  return normalizeAdapterFields(adapter).flatMap((field) => {
    const value = draft[field.name] ?? "";
    const missing = field.secret ? value === "" && !hasSavedSecretValue(stored, field.name) : value.trim() === "";
    return field.required && missing ? [{
      field: `/connection/${escapeJsonPointer(field.name)}`,
      code: "required",
      message: adapterText(locale, "panels.dataAdapters.errors.fieldRequired", { field: fieldLabel(field, locale) }),
    }] : [];
  });
}

const dataAdapterFactsSchema = z.object({ config: businessConfigPayloadSchema, catalogue: dataAdaptersPayloadSchema });
const routingFactsSchema = dataAdapterFactsSchema.extend({ ontology: ontologyOutlineSchema });

type DataAdapterFacts = z.output<typeof dataAdapterFactsSchema>;
type RoutingFacts = z.output<typeof routingFactsSchema>;
type DataAdapterFormInputs = Partial<Pick<PanelFormRequest, "values" | "changedField">>;
type SelectedDataAdapterFormInputs = DataAdapterFormInputs & { primaryKey: string };

function dataAdapterConfigPresentation(locale?: string) {
  const t = (key: string, params?: Record<string, unknown>) => tForLocale(locale, key, params);

  return {
    form({ config, catalogue: adaptersData }: DataAdapterFacts, inputs: DataAdapterFormInputs): PanelFormDescription {
      const adapters = adaptersData.adapters;
      const incoming = inputs.values;
      const switchedMode = inputs.changedField === "/adapterMode";

      const adapterMode = incoming && typeof incoming.adapterMode === "string"
        ? incoming.adapterMode
        : (config.dataAdapter || adaptersData.currentType || adapters[0]?.type || "");

      const modeOptions: PanelFormOption[] = adapters.map((adapter) => ({
        value: adapter.type,
        label: adapter.label,
        description: null,
        disabled: false,
        disabledReason: null,
      }));
      if (adapterMode && !adapters.some((a) => a.type === adapterMode)) {
        modeOptions.push({
          value: adapterMode,
          label: adapterMode,
          description: null,
          disabled: true,
          disabledReason: adapterText(locale, "panels.dataAdapters.errors.adapterNotInstalled", { type: adapterMode }),
        });
      }

      const modeField: PanelFormField = {
        path: "/adapterMode",
        section: "mode",
        fullWidth: true,
        label: t("panels.dataAdapters.fields.adapterMode"),
        required: true,
        readOnly: false,
        refreshOnChange: true,
        valueSchema: cachedZodToRuntimeJsonSchema(z.string().min(1)),
        control: {
          kind: "select",
          presentation: "radio",
          options: modeOptions,
        },
      };

      if (adapterMode === multiDataSourceType) {
        // Multi-source mode keeps data source editing independent from the ontology outline
        // (`/admin/getSchema`), which is lazy-loaded by `routingForm` so an outline error never
        // blocks editing or saving data sources.
        const sourceAdapters = adapters.filter((a) => a.type !== multiDataSourceType);
        const defaultSourceType = sourceAdapters[0]?.type ?? "";
        const storedMulti = config.multiDataSource;

        const dataSources = !incoming || switchedMode
          ? normalizeMultiSourceRowsFromStored(storedMulti, sourceAdapters)
          : normalizeMultiSourceRowsFromIncoming(incoming.dataSources, sourceAdapters);

        const adapterVariants: Record<string, PanelFormField[]> = {};
        for (const adapter of sourceAdapters) {
          const fields = normalizeAdapterFields(adapter);
          adapterVariants[adapter.type] = fields.map((field) => {
            const hasSaved = field.secret && (storedMulti?.dataSources ?? []).some(
              (entry) => entry.adapterType === adapter.type && hasSavedSecretValue(entry.connection, field.name),
            );
            return buildConnectionField(
              field,
              `/connection/${escapeJsonPointer(field.name)}`,
              hasSaved,
              locale,
            );
          });
        }

        const sourceAdapterOptions: PanelFormOption[] = sourceAdapters.map((adapter) => ({
          value: adapter.type,
          label: adapter.label,
          description: null,
          disabled: false,
          disabledReason: null,
        }));

        const dataSourcesField: PanelFormField = {
          path: "/dataSources",
          section: "dataSources",
          fullWidth: true,
          label: t("panels.dataAdapters.fields.dataSources"),
          help: dataSources.length === 0 ? t("panels.dataAdapters.multiSourceNoSources") : undefined,
          required: true,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.record(z.unknown()))),
          control: {
            kind: "object-array",
            columns: 2,
            reorderable: false,
            itemKeyPath: "/id",
            defaultItem: {
              id: "",
              label: "",
              readOnly: false,
              adapter: { adapterType: defaultSourceType, connection: {} },
            },
            itemFields: [
              {
                path: "/id",
                label: t("panels.dataAdapters.fields.sourceId"),
                required: true,
                readOnly: false,
                valueSchema: cachedZodToRuntimeJsonSchema(z.string().min(1)),
                control: { kind: "text", clearable: true, placeholder: t("panels.dataAdapters.fields.sourceIdPlaceholder") },
              },
              {
                path: "/label",
                label: t("panels.dataAdapters.fields.sourceLabel"),
                required: false,
                readOnly: false,
                valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
                control: { kind: "text", clearable: true },
              },
              {
                path: "/readOnly",
                label: t("panels.dataAdapters.fields.sourceReadOnly"),
                required: false,
                readOnly: false,
                valueSchema: cachedZodToRuntimeJsonSchema(z.boolean()),
                control: { kind: "switch" },
              },
              {
                path: "/adapter",
                fullWidth: true,
                label: t("panels.dataAdapters.fields.sourceConnection"),
                required: true,
                readOnly: false,
                valueSchema: cachedZodToRuntimeJsonSchema(z.record(z.unknown())),
                control: {
                  kind: "object",
                  columns: 2,
                  defaultObject: { adapterType: defaultSourceType, connection: {} },
                  variantBy: "/adapterType",
                  fields: [
                    {
                      path: "/adapterType",
                      fullWidth: true,
                      label: t("panels.dataAdapters.fields.sourceAdapterType"),
                      required: true,
                      readOnly: false,
                      valueSchema: cachedZodToRuntimeJsonSchema(z.string().min(1)),
                      control: { kind: "select", options: sourceAdapterOptions },
                    },
                  ],
                  variants: adapterVariants,
                },
              },
            ],
          },
        };

        const builtinSources = builtinSourceRows(storedMulti);
        const builtinSourcesField: PanelFormField = {
          path: "/builtinSources",
          section: "builtinSources",
          fullWidth: true,
          label: t("panels.dataAdapters.fields.builtinSources"),
          required: false,
          readOnly: true,
          valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.object({ id: z.string(), label: z.string(), adapterType: z.string() }))),
          control: {
            kind: "object-array",
            presentation: "table",
            fixedRows: true,
            reorderable: false,
            itemKeyPath: "/id",
            itemFields: [
              {
                path: "/id",
                label: t("panels.dataAdapters.fields.sourceId"),
                required: false,
                readOnly: true,
                valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
                control: { kind: "text" },
              },
              {
                path: "/label",
                label: t("panels.dataAdapters.fields.sourceLabel"),
                required: false,
                readOnly: true,
                valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
                control: { kind: "text" },
              },
              {
                path: "/adapterType",
                label: t("panels.dataAdapters.fields.sourceAdapterType"),
                required: false,
                readOnly: true,
                valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
                control: { kind: "select", options: sourceAdapterOptions },
              },
            ],
          },
        };

        const storedClassRoutes = (storedMulti?.classes ?? []).map((entry) => ({
          className: entry.forOntoMap,
          sourceId: entry.sourceId,
        }));
        const storedRelationshipRoutes = (storedMulti?.relationships ?? []).map((entry) => ({
          relationship: entry.forOntoMap,
          realEdge: entry.realEdge,
        }));
        const classRoutes = incoming && !switchedMode && Array.isArray(incoming.classRoutes)
          ? incoming.classRoutes
          : storedClassRoutes;
        const relationshipRoutes = incoming && !switchedMode && Array.isArray(incoming.relationshipRoutes)
          ? incoming.relationshipRoutes
          : storedRelationshipRoutes;

        const hiddenClassRoutesField: PanelFormField = {
          path: "/classRoutes",
          label: t("panels.dataAdapters.fields.classRoutes"),
          required: false,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.record(z.unknown()))),
          control: { kind: "hidden" },
        };
        const hiddenRelationshipRoutesField: PanelFormField = {
          path: "/relationshipRoutes",
          label: t("panels.dataAdapters.fields.relationshipRoutes"),
          required: false,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.record(z.unknown()))),
          control: { kind: "hidden" },
        };

        const hasBuiltinSources = builtinSources.length > 0;
        const sections: PanelFormSection[] = [
          { key: "mode", title: t("panels.dataAdapters.sections.mode") },
          ...(hasBuiltinSources
            ? [{
                key: "builtinSources",
                title: t("panels.dataAdapters.sections.builtinSources"),
                hint: t("panels.dataAdapters.sections.builtinSourcesHint"),
              }]
            : []),
          { key: "dataSources", title: t("panels.dataAdapters.sections.dataSources") },
        ];

        return {
          sections,
          fields: [
            modeField,
            ...(hasBuiltinSources ? [builtinSourcesField] : []),
            dataSourcesField,
            hiddenClassRoutesField,
            hiddenRelationshipRoutesField,
          ],
          values: {
            adapterMode: multiDataSourceType,
            ...(hasBuiltinSources ? { builtinSources } : {}),
            dataSources,
            classRoutes,
            relationshipRoutes,
          },
          errors: [],
          save: {
            method: "POST",
            path: "/api/data-query/businessConfig/useMultiDataSource",
            bodySchema: cachedZodToRuntimeJsonSchema(z.record(z.unknown())),
          },
        };
      }

      // Single-source mode: omit form sections so ObjectForm renders a continuous flow without extra headings or TOC.
      const selectedAdapter = adapters.find((a) => a.type === adapterMode);
      const storedConn = config.dataAdapterConnections[adapterMode];
      const connectionValues = !incoming || switchedMode
        ? storedConnectionToFormValues(selectedAdapter, storedConn)
        : sanitizeIncomingConnectionValues(
          selectedAdapter,
          isPlainObject(incoming.connection) ? incoming.connection : undefined,
        );

      const { section: _omittedModeSection, ...singleModeField } = modeField;
      const connectionFields = selectedAdapter
        ? normalizeAdapterFields(selectedAdapter).map((field) =>
          buildConnectionField(
            field,
            `/connection/${escapeJsonPointer(field.name)}`,
            field.secret && hasSavedSecretValue(storedConn, field.name),
            locale,
            undefined,
          ),
        )
        : [];

      const errors = incoming && !switchedMode && selectedAdapter
        ? connectionErrors(selectedAdapter, connectionValues, storedConn, locale)
        : [];

      return {
        fields: [singleModeField, ...connectionFields],
        values: {
          adapterMode,
          connection: connectionValues,
        },
        errors,
        save: {
          method: "POST",
          path: "/api/data-query/businessConfig/useDataAdapter",
          bodySchema: cachedZodToRuntimeJsonSchema(z.record(z.unknown())),
        },
      };
    },

    routingForm(
      { config, catalogue: adaptersData, ontology }: RoutingFacts,
      inputs: DataAdapterFormInputs,
    ): PanelFormDescription {
      const sourceAdapters = adaptersData.adapters.filter((a) => a.type !== multiDataSourceType);
      const storedMulti = config.multiDataSource;
      const incoming = inputs.values;
      const incomingSourceCatalog = incoming ? normalizeSourceCatalogFromIncoming(incoming.sourceCatalog) : null;
      const sourceCatalog = incomingSourceCatalog ?? normalizeSourceCatalogFromStored(storedMulti, sourceAdapters);
      const routableCatalog = [
        ...builtinSourcesOf(storedMulti).map(({ id, adapterType }) => ({ id, adapterType })),
        ...sourceCatalog,
      ];

      const routableIds = [...new Set(routableCatalog.map((s) => s.id).filter((id) => id.length > 0))];
      const routableOptions: PanelFormOption[] = routableIds.map((id) => ({
        value: id,
        label: id,
        description: null,
        disabled: false,
        disabledReason: null,
      }));
      const fallbackSource = sourceCatalog.length === 1 && sourceCatalog[0]!.id
        ? sourceCatalog[0]!
        : null;

      const storedClassMap = new Map((storedMulti?.classes ?? []).map((c) => [c.forOntoMap, c.sourceId]));
      const incomingClassRoutes = incoming && Array.isArray(incoming.classRoutes)
        ? extractIncomingClassRoutes(incoming.classRoutes)
        : undefined;
      const classRouteMap = new Map<string, string>();
      const classRoutes = ontology.classNames.map((className) => {
        const sourceId = incomingClassRoutes
          ? (incomingClassRoutes.get(className) ?? "")
          : (storedClassMap.get(className) ?? "");
        classRouteMap.set(className, sourceId);
        return { className, sourceId };
      });

      const classSourceOptions: PanelFormOption[] = [...routableOptions];
      const seenClassOptionIds = new Set(routableIds);
      for (const { sourceId } of classRoutes) {
        if (sourceId && !seenClassOptionIds.has(sourceId)) {
          seenClassOptionIds.add(sourceId);
          classSourceOptions.push({
            value: sourceId,
            label: sourceId,
            description: null,
            disabled: true,
            disabledReason: adapterText(locale, "panels.dataAdapters.errors.unknownSource", { id: sourceId }),
          });
        }
      }

      const storedRealEdges = new Map((storedMulti?.relationships ?? []).map((r) => [r.forOntoMap, r.realEdge]));
      const incomingRealEdges = incoming
        ? extractIncomingRealEdges(incoming.relationshipRoutes)
        : new Map<string, string>();

      const adapterByType = new Map(sourceAdapters.map((a) => [a.type, a]));
      const sourceAdapterTypeById = new Map<string, string>();
      for (const row of routableCatalog) {
        if (row.id && !sourceAdapterTypeById.has(row.id)) {
          sourceAdapterTypeById.set(row.id, row.adapterType);
        }
      }

      const relationshipRoutes = ontology.relationships.map((rel) => {
        const from = classRouteMap.get(rel.fromClass)?.trim() || fallbackSource?.id || undefined;
        const to = classRouteMap.get(rel.toClass)?.trim() || fallbackSource?.id || undefined;
        const sameSourceId = from !== undefined && from === to ? from : undefined;
        const crossSource = from !== undefined && to !== undefined && from !== to;
        const sourceType = sameSourceId ? sourceAdapterTypeById.get(sameSourceId) : undefined;
        const isGraph = Boolean(sourceType && adapterByType.get(sourceType)?.requiresJoinFields === false);
        const realEdge = incomingRealEdges.has(rel.name)
          ? incomingRealEdges.get(rel.name)!
          : (storedRealEdges.get(rel.name) ?? "");
        const edgeEditable = isGraph || realEdge.trim().length > 0;
        return {
          relationship: rel.name,
          ends: `${rel.fromClass} → ${rel.toClass}`,
          source: sameSourceId ?? "",
          fromSource: from ?? "",
          toSource: to ?? "",
          crossSource,
          edgeEditable,
          realEdge,
        };
      });
      const anyEdgeEditable = relationshipRoutes.some((row) => row.edgeEditable);

      const classRoutesField: PanelFormField = {
        path: "/classRoutes",
        section: "classRoutes",
        label: t("panels.dataAdapters.fields.classRoutes"),
        required: false,
        readOnly: routableIds.length === 0 || ontology.classNames.length === 0,
        valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.record(z.unknown()))),
        control: {
          kind: "object-array",
          presentation: "table",
          fixedRows: true,
          reorderable: false,
          itemKeyPath: "/className",
          emptyText: t("panels.dataAdapters.multiSourceNoClasses"),
          itemFields: [
            {
              path: "/className",
              label: t("panels.action.explanation.details.class"),
              required: false,
              readOnly: true,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: { kind: "text" },
            },
            {
              path: "/sourceId",
              label: t("panels.dataAdapters.test.dataSource"),
              required: false,
              readOnly: routableIds.length === 0,
              refreshOnChange: true,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: {
                kind: "select",
                options: classSourceOptions,
                clearable: true,
                placeholder: fallbackSource ? fallbackSource.id : t("panels.dataAdapters.multiSourceUnrouted"),
              },
            },
          ],
        },
      };

      const relationshipRoutesField: PanelFormField = {
        path: "/relationshipRoutes",
        section: "relationshipRoutes",
        label: t("panels.dataAdapters.fields.relationshipRoutes"),
        required: false,
        readOnly: !anyEdgeEditable || ontology.relationships.length === 0,
        valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.record(z.unknown()))),
        control: {
          kind: "object-array",
          presentation: "table",
          fixedRows: true,
          reorderable: false,
          itemKeyPath: "/relationship",
          emptyText: t("panels.dataAdapters.multiSourceNoRelationships"),
          itemFields: [
            {
              path: "/relationship",
              label: t("panels.dataAdapters.fields.relationship"),
              required: false,
              readOnly: true,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: { kind: "text" },
            },
            {
              path: "/ends",
              label: t("panels.dataAdapters.fields.relationshipEnds"),
              required: false,
              readOnly: true,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: { kind: "text" },
            },
            {
              path: "/source",
              label: t("panels.dataAdapters.test.dataSource"),
              required: false,
              readOnly: true,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: { kind: "text" },
            },
            {
              path: "/realEdge",
              label: t("panels.dataAdapters.fields.realEdge"),
              required: false,
              readOnly: false,
              valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
              control: {
                kind: "text",
                clearable: true,
                placeholder: t("panels.dataAdapters.fields.realEdgePlaceholder"),
              },
            },
          ],
        },
      };

      const sourceCatalogField: PanelFormField = {
        path: "/sourceCatalog",
        label: t("panels.dataAdapters.fields.dataSources"),
        required: false,
        readOnly: false,
        refreshOnChange: true,
        valueSchema: cachedZodToRuntimeJsonSchema(z.array(z.object({ id: z.string(), adapterType: z.string() }))),
        control: { kind: "hidden" },
      };

      const classRoutesHint = routableIds.length === 0
        ? t("panels.dataAdapters.multiSourceNoSources")
        : (fallbackSource
          ? t("panels.dataAdapters.multiSourceSingleFallback", { id: fallbackSource.id })
          : undefined);

      const sections: PanelFormSection[] = [
        {
          key: "classRoutes",
          title: t("panels.dataAdapters.sections.classRoutes"),
          ...(classRoutesHint ? { hint: classRoutesHint } : {}),
        },
        { key: "relationshipRoutes", title: t("panels.dataAdapters.sections.relationshipRoutes") },
      ];

      const values: PanelFormValues = {
        sourceCatalog,
        classRoutes,
        relationshipRoutes,
      };

      return {
        sections,
        fields: [sourceCatalogField, classRoutesField, relationshipRoutesField],
        values,
        errors: [],
        save: {
          method: "POST",
          path: "/api/data-query/businessConfig/useMultiDataSource",
          bodySchema: cachedZodToRuntimeJsonSchema(z.record(z.unknown())),
        },
      };
    },
  };
}

/** Presents the owner's response facts. Only routing forms consume the ontology outline. */
export function createDataAdapterConfigPanelReadPresenter(locale?: string) {
  const presentation = dataAdapterConfigPresentation(locale);
  return {
    form(payload: unknown, { primaryKey, ...inputs }: SelectedDataAdapterFormInputs) {
      requireDomainKey(primaryKey);
      return presentation.form(dataAdapterFactsSchema.parse(payload), inputs);
    },
    routingForm(payload: unknown, { primaryKey, ...inputs }: SelectedDataAdapterFormInputs) {
      requireDomainKey(primaryKey);
      return presentation.routingForm(routingFactsSchema.parse(payload), inputs);
    },
  };
}

export const dataAdapterDataReadRegistrations: RegisteredDataReadRegistration[] = [
  presentedRegisteredDataRead(DATA_ADAPTER_CONFIG, "form", createDataAdapterConfigPanelReadPresenter),
  presentedRegisteredDataRead(DATA_ADAPTER_CONFIG, "routingForm", createDataAdapterConfigPanelReadPresenter),
];
