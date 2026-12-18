import { z } from "zod";
import { panelObjectRefSchema } from "./panel-object-ref";
import { runtimeJsonObjectSchema, runtimeJsonValueSchema, type RuntimeJsonValue } from "./agent-runtime-values";
import { formFieldSchema, formFieldErrorSchema, formValuesSchema } from "./form-fields";

const text = z.string().min(1);

/** A selected object fills a metric parameter with its primary key, and a list keeps the order of its values. */
export function metricResultParameters(params: Readonly<Record<string, RuntimeJsonValue>>) {
  function parameterValue(value: RuntimeJsonValue): RuntimeJsonValue {
    if (Array.isArray(value)) return value.map(parameterValue);
    const object = panelObjectRefSchema.safeParse(value);
    return object.success ? object.data.primaryKey : value;
  }
  return Object.fromEntries(Object.entries(params).map(([name, value]) => [name, parameterValue(value)]));
}

/** One output column of a MetricView: its row key, display label and declared data type. */
export const metricColumnSchema = z.object({ key: text, label: z.string().nullable(), type: z.string().nullable() });
export type MetricColumn = z.infer<typeof metricColumnSchema>;

/** Present only when the MetricView returned a partial answer. */
export const metricTruncationSchema = z.object({
  truncated: z.literal(true), rowLimit: z.number(), truncationHint: z.string(),
}).strict();
export type MetricTruncation = z.infer<typeof metricTruncationSchema>;

/** `/ontology/query/metrics/describe`: the MetricView's identity, revision, parameters and output columns. */
export const metricDescriptionSchema = z.object({
  id: text, revision: text, status: text, name: z.string(),
  parameterDefs: z.array(z.record(z.unknown())), outputColumns: z.array(metricColumnSchema),
  sourceObjectTypes: z.array(z.string()).optional(),
});
export type MetricDescription = z.infer<typeof metricDescriptionSchema>;

/** `platform:MetricView/Output`: rows produced by evaluating a MetricView with the bound inputs as the reader. */
export const metricOutputSchema = z.object({
  columns: z.array(metricColumnSchema), rows: z.array(runtimeJsonObjectSchema),
  truncation: metricTruncationSchema.nullable(),
  /** Ontology object types read by this metric, used to invalidate metric projections after writes. */
  sourceObjectTypes: z.array(z.string()).optional(),
});
export type MetricOutput = z.infer<typeof metricOutputSchema>;
export type MetricRow = Record<string, z.infer<typeof runtimeJsonValueSchema>>;

/** `/ontology/query/metrics/parameter-form`: the MetricView's parameter form for the given saved parameters. */
export const metricParameterFormSchema = z.object({
  revision: text, fields: z.array(formFieldSchema), values: formValuesSchema, readOnly: z.array(text),
});
export type MetricParameterForm = z.infer<typeof metricParameterFormSchema>;

/** `/ontology/query/metrics/parse-parameters`: submitted form values parsed into metric parameters. */
export const metricParameterResultSchema = z.object({
  revision: text, parameters: runtimeJsonObjectSchema, errors: z.array(formFieldErrorSchema),
});
export type MetricParameterResult = z.infer<typeof metricParameterResultSchema>;
