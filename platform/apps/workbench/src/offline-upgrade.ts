import "./env";
import {
  installContentLayout,
  installRuntimeDefaults,
  installWorkbenchIdentity,
  installWorkbenchProduct,
} from "@ontomato/workbench-server";
import { configureEnterpriseI18n } from "@enterprise/workbench-server/i18n";
import { enterpriseIdentity } from "@enterprise/workbench-server/identity";
import { installModelAgentCatalog } from "@ontomato/workbench-server/logging/model-agents";
import { installWorkspaceArtifactText } from "@ontomato/workbench-server/platform/diagnosis/observe/workspace-artifact/artifact-text";
import { enterpriseContentLayout } from "./content";
import { enterpriseModelAgents } from "./model-agents";
import { enterpriseProduct } from "./product";
import { productRoot } from "./root";
import { enterpriseRuntimeDefaults } from "./runtime-defaults";
import { enterpriseWorkspaceArtifactText } from "./workspace-artifact-text";

installContentLayout(enterpriseContentLayout(productRoot));
installWorkbenchProduct(enterpriseProduct);
installModelAgentCatalog(enterpriseModelAgents);
installRuntimeDefaults(enterpriseRuntimeDefaults);
installWorkbenchIdentity(enterpriseIdentity);
installWorkspaceArtifactText(enterpriseWorkspaceArtifactText);
configureEnterpriseI18n();

const { runOfflineAgentsAndSkillsCli } = await import(
  "@ontomato/workbench-server/offline-upgrade/agents-and-skills"
);

await runOfflineAgentsAndSkillsCli(process.argv.slice(2));
