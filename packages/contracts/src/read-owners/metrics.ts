import { metricOutputSchema, type MetricOutput } from "../metric-view";
import { objectPermissionDetailShape } from "../object-policy-access";
import { sdkGenericPanelReadResultShapes as sdkResults } from "../panel-operations";
import {
  DELETE_FUNCTION, DELETE_METRIC_VIEW, EXPLAIN_FUNCTION_DRAFT, FUNCTION, METRIC_VIEW, RE_EXPLAIN_FUNCTION,
  SET_METRIC_VIEW_STATUS, TEST_EXECUTE_METRIC_VIEW, TEST_METRIC_VIEW,
} from "../platform-object-identifiers";
import {
  countRead, describeType, modelReads, type OwnerObjectDeclaration, type OwnerReadDeclaration,
} from "../platform-read-declarations";
import { actionAnnotatedCodeShape } from "./actions";

const metricViewOutputShape = {
  id: "platform:MetricView/Output", schema: metricOutputSchema, replaces: ["metricOutput"],
  meaning: "columns identifies and types each key in rows. truncation describes a partial answer. An omitted sourceObjectTypes list means any changed object type can affect this metric; an empty list means none.",
  empty: (value: MetricOutput) => value.rows.length === 0 && !value.truncation,
} as const;

/** The metric result depends on the sources reported by the executed metric. */
const metricResultRead = {
  source: "object", parameterMode: "owner", parameter: "ontologyParameter", result: metricViewOutputShape,
  meaning: "Rows produced by evaluating this metric with the bound inputs and the reader’s data scope.",
  independent: true,
  rereadOnObjectTypes: true,
} as const satisfies OwnerReadDeclaration<typeof metricOutputSchema>;

export const metricViewTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [METRIC_VIEW]: {
    ...describeType("metricView", "capability"),
    reads: {
      count: countRead,
      list: {
        source: "type", parameterMode: "fixed",
        params: {
          search: "keyword",
          status: "metricViewStatus",
          origin: "metricViewOrigin",
        },
        result: sdkResults.panelRecordQuery,
      },
      query: {
        source: "type", parameterMode: "fixed",
        params: {
          search: "keyword",
          status: "metricViewStatus",
          origin: "metricViewOrigin",
          cursor: "cursor",
          size: "size",
        },
        result: sdkResults.panelRecordQuery,
      },
      record: modelReads.record,
      form: modelReads.form,
      objectPermissions: { source: "object", parameterMode: "fixed", params: {}, result: objectPermissionDetailShape },
      annotatedExplanation: { source: "object", parameterMode: "fixed", params: {}, result: actionAnnotatedCodeShape },
      result: { ...metricResultRead, shareable: true },
    },
    operations: [`${METRIC_VIEW}.save`, SET_METRIC_VIEW_STATUS, DELETE_METRIC_VIEW, TEST_METRIC_VIEW, TEST_EXECUTE_METRIC_VIEW],
  },
  [FUNCTION]: {
    ...describeType("function", "capability"),
    reads: {
      count: countRead,
      list: {
        source: "type", parameterMode: "fixed",
        params: { search: "keyword", operation: "functionOperation" },
        result: sdkResults.panelRecordQuery,
      },
      query: {
        source: "type", parameterMode: "fixed",
        params: { search: "keyword", operation: "functionOperation", cursor: "cursor", size: "size" },
        result: sdkResults.panelRecordQuery,
      },
      form: modelReads.form,
      record: {
        ...modelReads.record,
        outputs: {
          explanationStatus: { kind: "scalar", type: "string" },
          explanationError: { kind: "scalar", type: "string" },
        },
      },
      annotatedExplanation: { source: "object", parameterMode: "fixed", params: {}, result: actionAnnotatedCodeShape },
      objectPermissions: { source: "object", parameterMode: "fixed", params: {}, result: objectPermissionDetailShape },
    },
    operations: [`${FUNCTION}.save`, DELETE_FUNCTION, RE_EXPLAIN_FUNCTION, EXPLAIN_FUNCTION_DRAFT],
  },
};
