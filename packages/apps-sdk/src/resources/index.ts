import { FUNCTION, METRIC_VIEW } from "@ontomato/contracts/panel-client-requests";
import {
  ACTION, AGENT_DEFINITION, DASHBOARD_CARD, ATTRIBUTE, EXTERNAL_MCP_SERVICE, OBJECT_TYPE, ONTOLOGY_RELATION_KIND,
  ONTOLOGY_TYPE, RELATIONSHIP, USER,
} from "@ontomato/contracts/platform-object-types";
import type { PlatformResources } from "@ontomato/panel-runtime/core/platform-objects";

/*
 * The resource modules of this SDK version (design 2.3), by the type or operation a projection binds: one module per
 * owner, each written against `PlatformObjectAdapter` and sending only the requests `contracts/panel-client-requests.ts`
 * declares for its binding. A module is fetched the first time a projection of the panel binds one of its types; a
 * type not listed here is one no projection of this version can bind.
 */
const ontologyMetadata = () => import("@ontomato/panel-runtime/core/ontology-metadata").then((module) => module.ontologyMetadataAdapters);
const platformOntology = () => import("@ontomato/panel-runtime/core/platform-ontology").then((module) => module.platformOntologyAdapters);

export const platformResources: PlatformResources = {
  objects: {
    [AGENT_DEFINITION]: () => import("@ontomato/panel-runtime/core/agent-definition").then((module) => module.agentDefinitionAdapters),
    [EXTERNAL_MCP_SERVICE]: () => import("@ontomato/panel-runtime/core/external-mcp-service").then((module) => module.externalMcpServiceAdapters),
    [USER]: () => import("@ontomato/panel-runtime/core/user").then((module) => module.userAdapters),
    // Classes, attributes and relationships come from one metadata read, so one module answers all three.
    [OBJECT_TYPE]: ontologyMetadata,
    [ATTRIBUTE]: ontologyMetadata,
    [RELATIONSHIP]: ontologyMetadata,
    [ONTOLOGY_TYPE]: platformOntology,
    [ONTOLOGY_RELATION_KIND]: platformOntology,
    [METRIC_VIEW]: () => import("@ontomato/panel-runtime/core/metric-view").then((module) => module.metricViewAdapters),
    [FUNCTION]: () => import("@ontomato/panel-runtime/core/function").then((module) => module.functionAdapters),
    [ACTION]: () => import("@ontomato/panel-runtime/core/action").then((module) => module.actionAdapters),
    // A chart's source card: its drawing and its MetricView's output, fetched only by a panel that draws a chart.
    [DASHBOARD_CARD]: () => import("@ontomato/panel-runtime/core/metric-chart").then((module) => module.dashboardCardAdapters),
  },
  // A person's action runs through the platform's coordinator, as an agent's does; none runs in the frame.
  operations: {},
};
