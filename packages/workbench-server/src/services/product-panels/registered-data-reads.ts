import { applicationShareLinkDataRead } from "../applications/share-management-panel";
import { marketDataReads } from "../market/panel-capability";
import { dataAdapterDataReadRegistrations } from "../admin/data-adapters-panel";
import { feedbackDataReadRegistrations } from "../admin/feedback-panel-reads";
import { modelSettingsDataReadRegistrations } from "../admin/model-settings-panel";
import { sandboxEgressDataReadRegistrations } from "../admin/sandbox-egress-panel";
import { applicationBuilderPanelDataReadRegistrations } from "../app-builder/application-panel-reads";
import { applicationBuilderSourceDataReadRegistrations } from "../app-builder/registered-source-reads";
import { agentDefinitionDirectoryReadRegistrations } from "../assistant/definition-directory-reads";
import { agentDefinitionFormReadRegistrations } from "../assistant/definition-form-reads";
import { dashboardMetricDataReadRegistrations } from "../dashboard/panel-chart-read-plan";
import { dashboardDataReadRegistrations } from "../dashboard/panel-reads";
import { objectPermissionDataReadRegistrations } from "../governance/object-permission-reads";
import { governanceDataReadRegistrations } from "../governance/registered-data-reads";
import { externalMcpDataReadRegistrations } from "../mcp/external-mcp-panel";
import { publishedMcpDataReadRegistrations } from "../mcp/panel-reads";
import { ontologyModelDataReadRegistrations } from "../ontology-model/model-reads";
import { autotestCaseArtifactDataReadRegistrations, autotestRunDataReadRegistrations } from "../ops-diagnosis/autotest-panel-reads";
import { autotestCaseSetDataReadRegistrations } from "../ops-diagnosis/case-sets-panel";
import { liveLogDataReadRegistrations } from "../ops-diagnosis/live-log-reads";
import { opsDiagnosisDataReadRegistrations } from "../ops-diagnosis/panel-reads";
import { ontologyDataReadRegistrations } from "../platform-ontology/registered-reads";
import { homePanelDataReadRegistrations } from "../platform-home/panel-reads";
import { triggerDataReadRegistrations } from "../scheduling/registered-trigger-reads";
import { skillDataReadRegistrations } from "../skills/registered-library-reads";
import { workflowDataReadRegistrations } from "../workflow/panel-reads";
import { agentDefinitionDataReadRegistrations } from "./agent-definition-directory";
import { agentSessionDataReadRegistrations } from "./agent-session-panel";
import { gewuSourceOverviewRead } from "../gewu/overview";
import { dataSyncDataReadRegistrations } from "../data-sync/panel-reads";
import { applicationGalleryDataReadRegistration } from "../applications/gallery";
import {
  railDefaultCandidatesDataReadRegistration, railDefaultsDataReadRegistration,
} from "../applications/rail-defaults";
import { applicationCatalogueDataReadRegistrations } from "./application-catalogue";
import { assetGraphDataReadRegistrations } from "./asset-graph-read";
import { productCatalogueDataReadRegistrations } from "./catalog-reads";
import { sdkComponentDataReadRegistrations } from "./component-catalogue";
import { customerDataReadRegistrations } from "./customer-data-read-plan";
import { favoriteDataReadRegistrations } from "../platform-home/panel-reads";
import { objectDetailDataReadRegistrations } from "../ontology-model/object-detail-reads";
import { recentVisitDataReadRegistrations } from "../personal-workspace/recent-visits";
import type { RegisteredDataReadRegistration } from "./registered-data-read";

/** Each feature module contributes its own entries; this file only lists them. */
export const registeredDataReads: readonly RegisteredDataReadRegistration[] = [
  ...customerDataReadRegistrations,
  ...applicationCatalogueDataReadRegistrations,
  ...marketDataReads,
  applicationShareLinkDataRead,
  applicationGalleryDataReadRegistration,
  railDefaultsDataReadRegistration,
  railDefaultCandidatesDataReadRegistration,
  ...agentDefinitionDataReadRegistrations,
  ...agentDefinitionDirectoryReadRegistrations,
  ...agentDefinitionFormReadRegistrations,
  ...objectPermissionDataReadRegistrations,
  ...productCatalogueDataReadRegistrations,
  ...homePanelDataReadRegistrations,
  ...assetGraphDataReadRegistrations,
  ...favoriteDataReadRegistrations,
  ...recentVisitDataReadRegistrations,
  ...applicationBuilderPanelDataReadRegistrations,
  ...applicationBuilderSourceDataReadRegistrations,
  ...dashboardMetricDataReadRegistrations,
  ...dashboardDataReadRegistrations,
  ...publishedMcpDataReadRegistrations,
  ...externalMcpDataReadRegistrations,
  ...modelSettingsDataReadRegistrations,
  ...sandboxEgressDataReadRegistrations,
  ...workflowDataReadRegistrations,
  ...skillDataReadRegistrations,
  ...ontologyDataReadRegistrations,
  ...triggerDataReadRegistrations,
  ...dataAdapterDataReadRegistrations,
  ...ontologyModelDataReadRegistrations,
  ...objectDetailDataReadRegistrations,
  ...governanceDataReadRegistrations,
  ...feedbackDataReadRegistrations,
  ...opsDiagnosisDataReadRegistrations,
  ...autotestRunDataReadRegistrations,
  ...autotestCaseArtifactDataReadRegistrations,
  ...liveLogDataReadRegistrations,
  ...autotestCaseSetDataReadRegistrations,
  ...sdkComponentDataReadRegistrations,
  ...agentSessionDataReadRegistrations,
  ...dataSyncDataReadRegistrations,
  gewuSourceOverviewRead,
];
