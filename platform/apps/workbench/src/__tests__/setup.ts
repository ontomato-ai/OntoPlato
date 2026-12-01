import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll } from "vitest";
import {
  installContentLayout,
  installRuntimeDefaults,
  installWorkbenchProduct,
} from "@ontomato/workbench-server";
import { configureEnterpriseI18n } from "@enterprise/workbench-server/i18n";
import { installModelAgentCatalog } from "@ontomato/workbench-server/logging/model-agents";
import { installWorkspaceArtifactText } from "@ontomato/workbench-server/platform/diagnosis/observe/workspace-artifact/artifact-text";
import { enterpriseContentLayout } from "../content";
import { enterpriseProduct } from "../product";
import { enterpriseModelAgents } from "../model-agents";
import { enterpriseWorkspaceArtifactText } from "../workspace-artifact-text";

// 企业装配下的共享路由测试用：运行数据写到本文件自己的临时目录，结束后删除。
const runtimeRoot = fs.mkdtempSync(path.join(os.tmpdir(), "enterprise-workbench-test-"));
installContentLayout(enterpriseContentLayout(runtimeRoot));
installWorkbenchProduct(enterpriseProduct);
installModelAgentCatalog(enterpriseModelAgents);
installRuntimeDefaults({
  postgresFallback: "postgresql://test:test@127.0.0.1:5432/test",
  requestLocaleFallback: "zh-CN",
});
configureEnterpriseI18n();
installWorkspaceArtifactText(enterpriseWorkspaceArtifactText);

afterAll(() => fs.rmSync(runtimeRoot, { recursive: true, force: true }));
