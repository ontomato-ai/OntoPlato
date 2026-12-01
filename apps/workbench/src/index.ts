import "./env";
import { installAssistantReportChartTheme, installChartTheme } from "@ontomato/workbench-server/services/chart-theme";
import { dataAgentReportChartTheme, enterpriseBrand } from "@enterprise/brand-enterprise";
installChartTheme({ color: [...enterpriseBrand.dataviz.light], textStyle: { color: enterpriseBrand.light.ink },
  visualMap: { inRange: { color: [enterpriseBrand.dataviz.light[7], enterpriseBrand.light.primary] } } });
installAssistantReportChartTheme(dataAgentReportChartTheme);
import {
  installContentLayout,
  installRuntimeDefaults,
  installWorkbenchIdentity,
  installWorkbenchProduct,
} from "@ontomato/workbench-server";
import { configureEnterpriseI18n } from "@enterprise/workbench-server/i18n";
import { enterpriseIdentity } from "@enterprise/workbench-server/identity";
import { registerEnterpriseDslMqlSection } from "@enterprise/workbench-server/dsl-mql-section";
import { enterpriseContentLayout } from "./content";
import { productRoot } from "./root";
import { enterpriseProduct } from "./product";
import { enterpriseModelAgents } from "./model-agents";
import { enterpriseWorkspaceArtifactText } from "./workspace-artifact-text";
import { enterpriseRuntimeDefaults } from "./runtime-defaults";
import { installModelAgentCatalog } from "@ontomato/workbench-server/logging/model-agents";
import { installWorkspaceArtifactText } from "@ontomato/workbench-server/platform/diagnosis/observe/workspace-artifact/artifact-text";

installContentLayout(enterpriseContentLayout(productRoot));
installWorkbenchProduct(enterpriseProduct);
installModelAgentCatalog(enterpriseModelAgents);
installRuntimeDefaults(enterpriseRuntimeDefaults);
installWorkbenchIdentity(enterpriseIdentity);
installWorkspaceArtifactText(enterpriseWorkspaceArtifactText);
configureEnterpriseI18n();
registerEnterpriseDslMqlSection();

const [{ createWorkbenchApp, startWorkbench }, { config }, { initializeWorkbenchPlatformIdentity }] = await Promise.all([
  import("@ontomato/workbench-server/http/create-app"),
  import("@ontomato/workbench-server/config/application"),
  import("./platform-identity"),
]);

const app = createWorkbenchApp();
await startWorkbench(app, config.port, initializeWorkbenchPlatformIdentity);
