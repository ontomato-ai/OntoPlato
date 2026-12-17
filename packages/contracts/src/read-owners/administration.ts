import { sdkGenericPanelReadResultShapes as sdkResults } from "../panel-operations";
import {
  ADD_MODEL_ENTRY, ADD_RAIL_DEFAULT, AUDIT_LOG, CHECK_DATA_ADAPTER_SANDBOX_PERMISSION, DATA_ADAPTER_CONFIG,
  DELETE_MODEL_CONNECTION, DELETE_MODEL_ENTRY, DISCOVER_MODEL_CONNECTION, GENERAL_SETTINGS,
  MODEL_CONNECTION, MODEL_ENTRY, MODEL_USAGE, MOVE_RAIL_DEFAULT, PAUSE_VECTOR_REBUILD, RAIL_DEFAULT, REBUILD_VECTORS,
  REMOVE_RAIL_DEFAULT, SANDBOX_EGRESS_POLICY, SANDBOX_EGRESS_RECORD, SAVE_DATA_ADAPTER_ROUTING,
  SAVE_GENERAL_SETTINGS, SAVE_SANDBOX_EGRESS_POLICY, TEST_DATA_ADAPTER_CONNECTION, TEST_MODEL_CONNECTION,
} from "../platform-object-identifiers";
import {
  describeType, metadataList, modelReads, type OwnerObjectDeclaration,
} from "../platform-read-declarations";

export const auditAndSettingsTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [AUDIT_LOG]: {
    ...describeType("auditLog"),
    reads: {
      query: {
        source: "type", parameterMode: "fixed",
        params: { business: "auditLogBusiness", operation: "auditLogOperation", page: "page" },
        result: sdkResults.panelRecordQuery,
        meaning: "Audit records in the reader’s domain, filtered by business and operation and ordered by operation time. total counts all matching rows.",
      },
      record: { ...modelReads.record, meaning: "The selected audit record, including the parameters captured when the operation was written." },
    },
  },
  [RAIL_DEFAULT]: {
    ...describeType("railDefaults"),
    reads: {
      list: {
        source: "type", parameterMode: "fixed", params: { targetGroup: "railDefaultTargetGroup" },
        requiredParams: ["targetGroup"], result: sdkResults.panelRecordList,
        meaning: "The domain’s effective rail defaults in display order, including unavailable items. Each row points to the referenced application or agent definition.",
      },
      candidates: {
        source: "type", parameterMode: "fixed",
        params: { category: "applicationGalleryCategory", search: "keyword" },
        result: sdkResults.panelRecordQuery,
        meaning: "Applications and agents the administrator can add to the rail defaults, using the application gallery’s candidates. Each row reports whether it is already a rail default.",
        outputs: {
          openPath: { kind: "scalar", type: "string" },
          railDefault: { kind: "scalar", type: "boolean" },
          railFixed: { kind: "scalar", type: "boolean" },
        },
      },
    },
    operations: [ADD_RAIL_DEFAULT, REMOVE_RAIL_DEFAULT, MOVE_RAIL_DEFAULT],
  },
  [GENERAL_SETTINGS]: {
    ...describeType("generalSettings"), reads: { ...metadataList, record: modelReads.record, form: modelReads.form },
    operations: [SAVE_GENERAL_SETTINGS],
  },
  [SANDBOX_EGRESS_POLICY]: {
    ...describeType("sandboxEgressPolicy"),
    reads: {
      record: {
        ...modelReads.record,
        outputs: {
          enabled: { kind: "scalar", type: "boolean" },
          locked: { kind: "scalar", type: "boolean" },
          defaultAction: { kind: "scalar", type: "string" },
          allowPrivateNetworks: { kind: "scalar", type: "boolean" },
          retentionDays: { kind: "scalar", type: "number" },
          deploymentRuleCount: { kind: "scalar", type: "number" },
        },
      },
      deploymentRules: { source: "object", parameterMode: "fixed", params: {}, result: sdkResults.panelRecordList },
      form: modelReads.form,
    },
    operations: [SAVE_SANDBOX_EGRESS_POLICY],
  },
  [SANDBOX_EGRESS_RECORD]: {
    ...describeType("sandboxEgressRecord"),
    reads: {
      query: {
        source: "type",
        parameterMode: "fixed",
        params: {
          decision: "egressDecision",
          sourceKind: "egressSourceKind",
          method: "egressMethod",
          keyword: "keyword",
          page: "page",
        },
        result: sdkResults.panelRecordQuery,
        meaning: "Sandbox outbound network request records in the reader’s domain, filtered by decision, source kind, HTTP method, and host keyword, ordered newest first.",
      },
      record: { ...modelReads.record, meaning: "Selected sandbox egress record without request headers, query parameters, or body." },
    },
  },
};

export const modelSettingsTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [MODEL_CONNECTION]: {
    ...describeType("modelConnection"),
    reads: {
      ...metadataList,
      record: {
        ...modelReads.record,
        outputs: {
          provider: { kind: "scalar", type: "string" },
          supportsEmbeddings: { kind: "scalar", type: "boolean" },
          modelCount: { kind: "scalar", type: "number" },
          existingModelIds: { kind: "scalar", type: "string" },
        },
      },
      form: modelReads.form,
      createForm: modelReads.createForm,
      createModelForm: modelReads.form,
      models: { source: "object", parameterMode: "fixed", params: {}, result: sdkResults.panelRecordList, rowType: MODEL_ENTRY },
      usages: { source: "object", parameterMode: "fixed", params: {}, result: sdkResults.panelRecordList },
    },
    operations: [
      `${MODEL_CONNECTION}.save`,
      DELETE_MODEL_CONNECTION,
      DISCOVER_MODEL_CONNECTION,
      TEST_MODEL_CONNECTION,
      ADD_MODEL_ENTRY,
    ],
  },
  [MODEL_ENTRY]: {
    ...describeType("modelEntry"),
    reads: {
      record: modelReads.record,
      form: modelReads.form,
    },
    operations: [`${MODEL_ENTRY}.save`, DELETE_MODEL_ENTRY],
  },
  [MODEL_USAGE]: {
    ...describeType("modelUsage"),
    reads: {
      form: modelReads.form,
      vectorRebuild: {
        source: "object", parameterMode: "fixed", params: {}, result: sdkResults.panelRecord,
        outputs: {
          configured: { kind: "scalar", type: "boolean" },
          state: { kind: "scalar", type: "string" },
          tone: { kind: "scalar", type: "string" },
          alive: { kind: "scalar", type: "boolean" },
          canRebuild: { kind: "scalar", type: "boolean" },
          canResume: { kind: "scalar", type: "boolean" },
          canPause: { kind: "scalar", type: "boolean" },
        },
      },
    },
    operations: [`${MODEL_USAGE}.save`, REBUILD_VECTORS, PAUSE_VECTOR_REBUILD],
  },
};

export const dataAdapterConfigTypes: Readonly<Record<string, OwnerObjectDeclaration>> = {
  [DATA_ADAPTER_CONFIG]: {
    ...describeType("dataAdapterConfig"),
    reads: {
      record: {
        ...modelReads.record,
        outputs: {
          currentType: { kind: "scalar", type: "string" },
          mode: { kind: "scalar", type: "string" },
          configured: { kind: "scalar", type: "boolean" },
          sandboxStatus: { kind: "scalar", type: "string" },
          sandboxSupported: { kind: "scalar", type: "boolean" },
          sandboxCanCreateAndDrop: { kind: "scalar", type: "boolean" },
          sandboxReason: { kind: "scalar", type: "string" },
          sandboxProbeNote: { kind: "scalar", type: "string" },
        },
      },
      form: modelReads.form,
      routingForm: modelReads.form,
    },
    operations: [`${DATA_ADAPTER_CONFIG}.save`, SAVE_DATA_ADAPTER_ROUTING, TEST_DATA_ADAPTER_CONNECTION, CHECK_DATA_ADAPTER_SANDBOX_PERMISSION],
  },
};
