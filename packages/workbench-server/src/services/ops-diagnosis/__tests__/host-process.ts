import path from "node:path";
import {
  configureI18n,
  installContentLayout,
  installRuntimeDefaults,
  installWorkbenchIdentity,
  installWorkbenchProduct,
  resolveDefaultSkillsRoot,
} from "../../../index";
import { workbenchServerResourceRoot } from "../../../content/resources";
import { appTextEn } from "../../../i18n/app-text-en";
import { en, enLocaleMeta } from "../../../i18n/locales/en";
import { installWorkspaceArtifactText } from "../../../platform/diagnosis/observe/workspace-artifact/artifact-text";
import type { AuthenticatedRequest } from "../../../utils/request-identity";

// Fixture assembly isolates API ownership checks from the production login system.
const runtimeRoot = process.env.OPS_TEST_ROOT!;
const shared = (...segments: string[]) => path.join(workbenchServerResourceRoot, ...segments);
installContentLayout({
  runtimeRoot,
  prompts: [{ from: shared("prompts"), to: "." }],
  skillsRoot: resolveDefaultSkillsRoot(runtimeRoot),
  knowledgeRoot: shared("data", "knowledge"),
  runtimeResources: [{ from: shared("data", "echart"), to: "echart" }],
});
installWorkbenchProduct({
  migrationLockKey: "ontomato:postgres-business-migrations",
  subgraphFence: "ontomato-subgraph",
  analysisMcpServerName: "ontomato-analysis-agents",
  opsMcpServerName: "ontomato-ops-agent",
  logDirEnvName: "ONTOMATO_LOG_DIR",
  logSource: "ontomato",
  appLogSourceType: "ontomato-app",
  logIdPatterns: {
    sessionId: /session[\s_-]*id\s*[=::-]\s*([a-zA-Z0-9_-]+)/i,
    backendNodeId: /backend[\s_-]*node[\s_-]*id\s*[=::-]\s*([a-zA-Z0-9_.:-]+)/i,
  },
  datasetClassPathPatterns: {
    line: /^(\/[^\s,,]+)/,
    tableCell: /^(\/[^\s,,|]+)/,
  },
  diagnosisWorkspaceNames: {
    rawLogs: "raw-logs",
    prompts: "prompts",
    diagnostics: "diagnostics",
    subTurns: "sub-turns",
    upstreamTurns: "upstream-turns",
    queryLogicFile: "query_logic.md",
  },
  serviceHealthNames: { backendGroup: "Backend", backendDefault: "backend" },
  groupColumnHeader: "group",
  primaryDimensionHeaders: {
    exact: ["district name", "district", "name"],
    contains: ["region", "district", "city", "province"],
  },
  userDataKeywords: { data: ["data", "value"], option: ["option"] },
  migrationCopy: {
    recordsMustBeObjects: (field) => `${field} must be an array of objects`,
    summaryTitle: "Comprehensive Summary",
    dimensionValueSeparator: ": ",
    conversionFailed: (message) => `Legacy process records could not be converted: ${message}`,
  },
});
installRuntimeDefaults({
  postgresFallback: "postgresql://ontomato:ontomato@localhost:5432/ontomato",
  requestLocaleFallback: "en",
});
configureI18n({
  defaultLocale: "en",
  languageSwitchEnabled: false,
  appTextLocale: "en",
  packs: { en: { messages: { ...en, ...appTextEn }, ...enLocaleMeta } },
});
installWorkspaceArtifactText({
  promptMarkers: {
    systemPrompt: "System Prompt",
    userPrompt: "User Prompt",
    reasoning: "Model Reasoning",
    llmOutput: "LLM Output",
    toolCall: "Tool Call",
    toolReturn: "Tool Return",
    message: "Message",
  },
  roundTitlePattern: /^##\s+Call\s+\d+(?:\s+\(original seq=[^)]+\))?\s*$/,
  subQueryFilenameWord: "subquery",
  roundTitle(round, originalRound) {
    if (originalRound === undefined) return `## Call ${round}`;
    return `## Call ${round} (original seq=${originalRound})`;
  },
  backendEvidence: {
    agentLlmEmpty: "agent-llm records are empty: no backend LLM call records found for this sessionId",
    agentLlmFailed: "Failed to fetch agent-llm records: ",
    diagnosticEventsEmpty:
      "diagnostic-events records are empty: no backend diagnostic events found for this sessionId",
    diagnosticEventsFailed: "Failed to fetch diagnostic-events: ",
    noSession: "No node located: the query record has no backend session",
    noLogWindow: "No backend runtime log time window found; backend.log slice skipped",
    logSliceFailed: "Failed to fetch the backend runtime log slice: ",
    logEmpty: "backend.log is empty: no backend runtime logs found within this time window",
    separator: "; ",
    failureMessagePattern: /failure|exception|failed|error/i,
  },
  foldedTableHint: { pattern: /,?click to expand and view all/g, replacement: "not written to snapshot" },
});
installWorkbenchIdentity({
  authenticate(req, res, next) {
    const token = req.header("tk") ?? "";
    const [userId, domainId] = token.split(":");
    if (!["alice", "bob", "denied"].includes(userId) || !["a", "b"].includes(domainId)) {
      res.status(401).json({ error: "Authentication required" });
      return;
    }
    Object.assign(req as AuthenticatedRequest, {
      userId,
      domainId,
      token,
      apiKey: "",
      locale: "en",
      userName: userId,
      roles: [],
    });
    next();
  },
  async resolveAutotestActor() {
    return { userId: "system", domainId: "1" };
  },
  async resolveMcpCaller(req) {
    const [userId, domainId] = (req.header("tk") ?? "").split(":");
    if (!["alice", "bob", "denied"].includes(userId) || !["a", "b"].includes(domainId)) {
      throw new Error("Authentication required");
    }
    return { userId, domainId, token: req.header("tk") };
  },
  async resolveSkillResourceDomain() {
    return { ok: true, domainId: "1" };
  },
  requireDeploymentMaintenance(_req, _res, next) {
    next();
  },
  requireDomainId(identity) {
    if (!identity.domainId) throw new Error("Domain required");
    return identity.domainId;
  },
});
const { initializeConnection, closeConnection } = await import("../../../infrastructure/connection");
const { syncDefaultPrompts } = await import("../../../core/prompts/loader");
const { createWorkbenchApp } = await import("../../../http/create-app");
const { initializeDomainPresetAgents } = await import("../../assistant/preset-initialization");
syncDefaultPrompts();
await initializeConnection();
await initializeDomainPresetAgents("a");
await initializeDomainPresetAgents("b");
const { initializeWorkbenchLogging, getWorkbenchLogStore, closeWorkbenchLogging } = await import("../../../infrastructure/service-logs");
initializeWorkbenchLogging();
const logStore = getWorkbenchLogStore();
for (let attempt = 0; ; attempt++) {
  try {
    await logStore.query({});
    break;
  } catch (error) {
    if (attempt >= 50) throw error;
    await new Promise((r) => setTimeout(r, 20));
  }
}
const server = createWorkbenchApp().listen(Number(process.env.PORT), "127.0.0.1", () => process.stdout.write("OPS_TEST_READY\n"));
process.once("SIGTERM", () => {
  server.closeAllConnections();
  server.close();
  void Promise.all([closeConnection(), closeWorkbenchLogging()]);
});
