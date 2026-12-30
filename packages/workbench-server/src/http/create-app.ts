import { APPLICATION_SHARE_API } from "@ontomato/contracts/application-share-links";
import { createApplicationShareRouter } from "../api/routes/application-share-links";
import { shareResponseHeaders } from "../utils/share-response-headers";
import { epistemePlaybackRouter } from "../api/routes/episteme-playback";
import { epistemeParserRouter } from "../api/routes/episteme-parser";
import { APPLICATION_ASSETS_API_PATH } from "@ontomato/contracts/application-assets";
import { applicationAssetsRouter } from "../api/routes/application-assets";
import { applicationFilesRouter, applicationFileResourcesRouter } from "../api/routes/application-files";
import { APPLICATION_FILES_PATH, APPLICATION_FILE_RESOURCES_PATH } from "@ontomato/contracts/application-files";
import { AGENT_SESSION_STATE_PATH } from "@ontomato/contracts/agent-session-state";
import { agentSessionStateRouter } from "../api/routes/agent-session-state";
import { DOMAIN_COMPONENTS_PATH } from "@ontomato/contracts/domain-components";
import { domainComponentsRouter } from "../api/routes/domain-components";
import { governanceStatusRouter, governanceWindowsRouter } from "../api/routes/governance";
import { agentChannelRouter } from "../api/routes/agent-channel";
import { createBuildInfoRouter, createHealthRouter } from "../api/routes/health";
import { createPraxisRouter } from "../api/routes/praxis";
import { epistemeRouter } from "../api/routes/episteme";
import { epistemeMcpRouter } from "../api/routes/episteme-mcp";
import { systemConfigRouter } from "../api/routes/system-config";
import { appBuilderRouter } from "../api/routes/app-builder";
import { COMPONENT_PACKAGES_PATH } from "@ontomato/contracts/component-packages";
import { COMPONENT_CATALOGUE_PATH } from "@ontomato/contracts/component-catalogue";
import { DOMAIN_COMPONENT_PACKAGES_PATH } from "@ontomato/contracts/domain-component-packages";
import { componentCatalogue, createComponentPackagesRouter, createDomainComponentPackagesRouter, mountComponentPackageAssets, requireDeploymentMaintenance } from "../api/routes/component-packages";
import { checkComponentPackageUpgrade } from "../services/component-packages/upgrade";
import { MARKET_PATH } from "@ontomato/contracts/market";
import { createMarketRouter } from "../api/routes/market";
import { marketApplicationsRouter } from "../api/routes/market-applications";
import { workspaceRouter } from "../api/routes/workspaces";
import { mountAppsSdkStatic } from "../api/routes/apps-sdk";
import { browserEventsPath } from "@ontomato/contracts/browser-events";
import { browserEventsRouter } from "../api/routes/browser-events";
import assistantRouter, { assistantInternalRouter, assistantQualityRouter } from "../api/routes/assistant";
import { createDatagovSourcesRouter } from "../api/routes/datagov-sources";
import { createDomainMembersRouter } from "../api/routes/domain-members";
import { scheduleApplicationsRouter, scheduleExecutionStatus } from "../api/routes/schedule-applications";
import { startAssistantReconciliation } from "../services/assistant/service";
import { startOwnerAppMigration } from "../services/app-builder/owner-app-migration";
import { registerAssistantSkills } from "../services/assistant/skills";
import {
  readAssistantTurnEvidence,
  verifyAssistantDomain,
} from "../services/assistant/evidence";
import { installAssistantEvidenceReader } from "../platform/diagnosis/observe/workspaces/assistant-source";
import { installDiagnosisEvidenceReader } from "../platform/diagnosis/observe/workspaces/diagnosis-source";
import { resolveDiagnosisEvidence } from "../services/ops-diagnosis/evidence";
import { credentialsFromRequest, type AuthenticatedRequest } from "../utils/request-identity";
import { assistantExecutionMountPath, assistantExecutionRouter, assistantOwnerCallbackPath } from "../api/routes/assistant-execution";
import { requireActiveRuntimeCallback, unwrapCallbackCredential } from "../services/agent-runtime/callback-credential";
import express, {
  Express,
  Request,
  Response,
  NextFunction,
} from "express";
import cors from "cors";
import path from "path";
import { normalizeSkillPackagePath } from "../core/skills/manifest";
import { skillManager } from "../services/skills/skill-manager";
import { asyncHandler } from "../api/utils/http";
import { getRequestId } from "../logging/log-context";
import { sendProblem } from "../utils/http-error-response";
import { config } from "../config/application";
import analysisTasksRouter from "../api/routes/analysis-tasks";
import dashboardsRouter from "../api/routes/dashboards";
import feedbackRouter from "../api/routes/feedback";
import memoriesRouter from "../api/routes/memories";
import mcpRouter from "../api/routes/mcp";
import analysisAgentMcpRouter from "../api/routes/analysis-agent-mcp";
import opsAgentMcpRouter from "../api/routes/ops-agent-mcp";
import preferencesRouter from "../api/routes/preferences";
import personalWorkspaceRouter from "../api/routes/personal-workspace";
import { objectDetailsRouter } from "../api/routes/object-details";
import {businessDefinitionsRouter,definitionTriggersRouter} from "../api/routes/business-definitions";
import { createChartProjectionsRouter, productPanelOpeningRouter, productPanelsRouter, productProjectionsRouter, panelOperationsRouter } from "../api/routes/product-panels";
import { createProductPanelReadRouter } from "../api/routes/product-panel-data";
import { dashboardChartSources } from "../services/dashboard/chart-sources";
import { installDashboardChartProjectionReferences } from "../services/dashboard/projection-references";
import { createChartProjectionService, deleteChartProjectionsForDashboards, findChartProjectionsForCards } from "../services/product-panels/chart-sources";
import { platformOntologyRouter } from "../api/routes/platform-ontology";
import { applicationsRouter } from "../api/routes/applications";
import {installPlatformObjectProviders} from '../services/product-assets/platform-object-builtins';
import platformHomeRouter from "../api/routes/platform-home";
import queryHistoryRouter from "../api/routes/query-history";
import skillsRouter from "../api/routes/skills";
import platformSkillsRouter from "../api/routes/platform-skills";
import autotestRouter from "../platform/diagnosis/autotest/routes";
import observeRouter from "../platform/diagnosis/observe/routes";
import artifactRetentionRouter from "../platform/diagnosis/artifact-retention-routes";
import opsDiagnosisRouter from "../api/routes/ops-diagnosis";
import { syncRuntimeDefaultResources } from "../platform/runtime-defaults";
import workbenchAppearanceRouter from "../api/routes/workbench-appearance";
import { syncDefaultPrompts } from "../core/prompts/loader";
import { createLogger } from "../logging/logger";
import { initializeWorkbenchLogging, getWorkbenchLogStore, closeWorkbenchLogging } from "../infrastructure/service-logs";
import { correlationId, withServiceLogContext } from "@ontomato/service-logging";
import serviceLogsRouter, { serviceLogAuthResponse } from "../api/routes/service-logs";
import {
  generateRequestId,
  runWithLogContext,
} from "../logging/log-context";
import { startArtifactCleanupScheduler } from "../platform/diagnosis/artifact-retention-cleanup";
import { initializeConnection } from "../infrastructure/connection";
import { requestLogger as accessLogger, errorHandler } from "../api/middleware";
import { auditTrailMiddleware } from "../api/middleware/audit-trail";
import auditTrailRouter from "../api/routes/audit-trail";
import auditEventsInternalRouter from "../api/routes/audit-events-internal";
import { startComplianceRetentionScheduler } from "../services/audit/retention";
import { getDefaultLocale, tApp } from "../i18n/index";
import { echartDir } from "../content/layout";
import { mountWebDist } from "./web-dist";
import { authenticate, resolveSkillResourceDomain } from "../identity";
import { MODEL_RUNTIME_TOKEN_ENV, modelKeySealKey } from "@ontomato/contracts/model-key-seal";

const logger = createLogger("server");
const SERVER_NOW_HEADER = "X-Server-Now";

let runtimeBound = false;

function bindRuntime(): void {
  if (runtimeBound) return;
  runtimeBound = true;
  installAssistantEvidenceReader({
    readTurn: readAssistantTurnEvidence,
    verifyDomain: verifyAssistantDomain,
  });
  installDiagnosisEvidenceReader({ resolve: resolveDiagnosisEvidence });
}

export function createWorkbenchApp(): Express {
  installPlatformObjectProviders();
  installDashboardChartProjectionReferences({ find: findChartProjectionsForCards, remove: deleteChartProjectionsForDashboards });
  bindRuntime();
  const app: Express = express();
  app.disable("x-powered-by");
  const isDev = config.nodeEnv !== "production";

  app.use((req: Request, res: Response, next: NextFunction) => {
    const correlation = correlationId(req.header("X-Correlation-Id"));
    res.setHeader("X-Correlation-Id", correlation);
    withServiceLogContext({ correlationId: correlation, runId: req.header("X-Ontomato-Run-Id"), sessionId: req.header("X-Ontomato-Session-Id") }, () =>
      runWithLogContext({ requestId: generateRequestId(), correlationId: correlation }, next));
  });
  app.use(APPLICATION_SHARE_API, (_req, res, next) => {
    res.set(shareResponseHeaders);
    next();
  });
  app.use(accessLogger);
  app.use(auditTrailMiddleware);
  const corsOrigins = new Set((process.env.ONTOMATO_CORS_ALLOWED_ORIGINS ?? "").split(",").map(origin => origin.trim())
    .filter(origin => /^https?:\/\/(?:[A-Za-z0-9.-]+|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?$/.test(origin)));
  if (corsOrigins.size) app.use("/api", (_req, res, next) => {
    res.vary("Origin");
    next();
  });
  app.use(cors((req, callback) => callback(null, {
    origin: corsOrigins.has(req.headers.origin ?? "") ? req.headers.origin : false,
    methods: ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allowedHeaders: ["Accept-Language", "Authorization", "Content-Type", "tk", "X-API-Key", "X-Client-Id", "X-Requested-With", "X-Correlation-Id", "X-Ontomato-Session-Activity"],
    maxAge: 600,
    exposedHeaders: [SERVER_NOW_HEADER, "X-Correlation-Id"],
    preflightContinue: req.headers["x-ontomato-callback-credential"] !== undefined,
  })));
  app.all(assistantExecutionMountPath + assistantOwnerCallbackPath, express.raw({ type: () => true, limit: "50mb" }));
  app.use("/internal/episteme/parse", epistemeParserRouter);
  const parseJsonBody = express.json({ limit: "50mb" });
  app.use(APPLICATION_SHARE_API, createApplicationShareRouter(parseJsonBody));
  app.use(parseJsonBody);
  app.use((_req: Request, res: Response, next: NextFunction) => {
    const originalJson = res.json.bind(res);
    res.json = ((body?: any) => {
      if (!res.headersSent)
        res.setHeader(SERVER_NOW_HEADER, String(Date.now()));
      return originalJson(body);
    }) as Response["json"];
    next();
  });

  app.use("/mcp/analysis-agents", analysisAgentMcpRouter);
  app.use("/mcp/episteme", epistemeMcpRouter);
  app.use("/mcp/ops-agent", opsAgentMcpRouter);
  app.use(
    "/api/echart",
    express.static(echartDir(), {
      fallthrough: false,
      index: false,
      maxAge: "1d",
      redirect: false,
    }),
  );

  app.use(
    "/api/skills/resources",
    asyncHandler(async (req: Request, res: Response) => {
      const verification = await resolveSkillResourceDomain(req);
      if (!verification.ok) {
        const correlationId = getRequestId()?.trim() || undefined;
        sendProblem(res, verification.status, {
          code: verification.code,
          message: verification.error,
          ...(correlationId ? { correlationId } : {}),
        });
        return;
      }
      const { domainId } = verification;
      res.setHeader("Cache-Control", "private, no-store, max-age=0");
      res.setHeader("Pragma", "no-cache");
      res.setHeader("Expires", "0");
      res.setHeader("Referrer-Policy", "no-referrer");
      const { token, apiKey } = verification;
      await runWithLogContext({ domainId, token, apiKey }, async () => {
        // Saved HTML still has two historical path segments before the skill name.
        const [, , , id, ...segments] = decodeURIComponent(req.path).split("/");
        const caller = Object.assign(req, { token, apiKey }) as AuthenticatedRequest;
        const skill = await skillManager.requireSkillResource(domainId, id, credentialsFromRequest(caller));
        const relative = normalizeSkillPackagePath(segments.join("/"));
        if (!relative) {
          res.sendStatus(404);
          return;
        }
        const file = (await skill.provide()).files.find(entry => entry.path === relative);
        if (!file) {
          res.sendStatus(404);
          return;
        }
        res.type(path.extname(relative) || "application/octet-stream");
        res.send(Buffer.from(file.content, "base64"));
      });
    }),
  );

  app.use("/api/health", createHealthRouter());
  // Machine-to-machine: the governance backend signs the domain, the platform never sees a browser session here.
  app.use("/api/domain-members", createDomainMembersRouter());

  app.get("/config.js", (_req: Request, res: Response) => {
    res.type("application/javascript");
    res.set("Cache-Control", "no-store");
    res.send(
      `window.__APP_CONFIG__ = ${JSON.stringify({
        DEFAULT_LOCALE: getDefaultLocale(),
        INITIAL_ROUTE: process.env.ONTOLOGY_INITIAL_ROUTE || "",
      })};\nwindow.__APP_CONFIG__.API_BASE = new URL("./api", document.currentScript.src).pathname;`,
    );
  });

  mountAppsSdkStatic(app);
  mountComponentPackageAssets(app);
  app.use(unwrapCallbackCredential);
  app.use(["/api/observe/logs", "/api/observe/runtime-logs"], serviceLogAuthResponse);
  app.use("/internal/assistant", governanceStatusRouter, assistantQualityRouter);
  app.use("/internal/audit", auditEventsInternalRouter);
  app.use("/internal/agent-channel", agentChannelRouter);
  app.post("/internal/schedule-applications/:appId/runs/status", scheduleExecutionStatus);
  app.use("/api/product-panels", productPanelOpeningRouter);
  app.use("/api", createProductPanelReadRouter(authenticate));
  app.use(APPLICATION_FILE_RESOURCES_PATH, applicationFileResourcesRouter);
  app.use("/api/episteme", epistemePlaybackRouter);
  app.use("/api", authenticate);
  app.use("/api/health/build", createBuildInfoRouter(requireDeploymentMaintenance));
  app.use("/api", (req, _res, next) => {
    const r = req as AuthenticatedRequest;
    runWithLogContext(
      {
        domainId: r.domainId,
        userId: r.userId,
        token: r.token,
        apiKey: r.apiKey,
      },
      next,
    );
  });
  app.use("/api", requireActiveRuntimeCallback);
  app.use("/api/praxis", createPraxisRouter());
  app.use("/api/episteme", epistemeRouter);
  app.use(`/api${browserEventsPath}`, browserEventsRouter);

  app.use("/api/assistant/sessions", governanceWindowsRouter);
  app.use("/api", appBuilderRouter);
  app.use("/api", systemConfigRouter);
  app.get(COMPONENT_CATALOGUE_PATH, componentCatalogue);
  app.use(DOMAIN_COMPONENT_PACKAGES_PATH, createDomainComponentPackagesRouter());
  app.use(COMPONENT_PACKAGES_PATH, createComponentPackagesRouter(requireDeploymentMaintenance, checkComponentPackageUpgrade));
  app.use(MARKET_PATH, marketApplicationsRouter, createMarketRouter());
  app.use("/api/workspaces", workspaceRouter);
  app.use("/api/analysis-tasks", analysisTasksRouter);
  app.use(assistantExecutionMountPath, assistantExecutionRouter);
  app.use("/api/datagov-sources", createDatagovSourcesRouter());
  app.use("/api/assistant", assistantRouter);
  app.use("/api/platform/applications", applicationsRouter);
  app.use("/api/platform/schedule-applications", scheduleApplicationsRouter);
  app.use("/api/platform/home", platformHomeRouter);
  app.use("/api/dashboards", dashboardsRouter);
  app.use("/api/feedback", feedbackRouter);
  app.use("/api/preferences", preferencesRouter);
  app.use("/api/personal-workspace", personalWorkspaceRouter);
  app.use("/api/business-definitions", businessDefinitionsRouter);
  app.use("/api/business-definition-triggers", definitionTriggersRouter);
  app.use("/api/object-details", objectDetailsRouter);
  app.use("/api", panelOperationsRouter);
  app.use(DOMAIN_COMPONENTS_PATH, domainComponentsRouter);
  app.use(APPLICATION_ASSETS_API_PATH, applicationAssetsRouter);
  app.use(APPLICATION_FILES_PATH, applicationFilesRouter);
  app.use(AGENT_SESSION_STATE_PATH, agentSessionStateRouter);
  app.use("/api/product-panels", productPanelsRouter);
  app.use("/api/product-projections", createChartProjectionsRouter(createChartProjectionService(dashboardChartSources)));
  app.use("/api/product-projections", productProjectionsRouter);
  app.use("/api/platform-ontology", platformOntologyRouter);
  app.use("/api/memories", memoriesRouter);

  app.use("/api/skills", skillsRouter);
  app.use("/api/platform-skills", platformSkillsRouter);
  app.use("/api/mcp", mcpRouter);
  app.use("/api/query-history", queryHistoryRouter);
  app.use("/api/audit-trail", auditTrailRouter);
  app.use("/api/observe/retention", artifactRetentionRouter);
  app.use("/api/observe/autotest", autotestRouter);
  app.use("/api/observe", opsDiagnosisRouter);
  app.use("/api/observe", serviceLogsRouter);
  app.use("/api/observe", observeRouter);
  app.use("/api/workbench-appearance", workbenchAppearanceRouter);
  app.use("/api", (_req, res) => sendProblem(res, 404, {
    code: "NOT_FOUND",
    correlationId: res.getHeader("X-Correlation-Id")?.toString(),
  }));
  app.use(errorHandler);

  if (!isDev) mountWebDist(app);

  return app;
}

export async function startWorkbench(
  app: Express,
  port: number,
): Promise<void> {
  const isDev = config.nodeEnv !== "production";
  // Checked first: without the shared value no model key can be opened, so the server does not start.
  modelKeySealKey(process.env[MODEL_RUNTIME_TOKEN_ENV]);
  initializeWorkbenchLogging();
  await syncRuntimeDefaultResources();
  syncDefaultPrompts();
  await initializeConnection();
  const { registerBuiltinProducts } = await import("../services/product-panels/builtin-products");
  await registerBuiltinProducts();
  // Production images carry the apps SDK next to the web pages; development serves neither from a build.
  getWorkbenchLogStore();
  const { startWorkbenchPlatformEvents } = await import("../services/admin/platform-event-consumer");
  const stopPlatformEvents = startWorkbenchPlatformEvents();
  const { startPanelUploadCleanup } = await import("../services/product-panels/upload-store");
  const stopPanelUploadCleanup = startPanelUploadCleanup();
  const shutdown = async () => {
    try {
      stopPanelUploadCleanup();
      await stopPlatformEvents();
    } finally { await closeWorkbenchLogging(); }
  };
  process.once("SIGTERM", () => { void shutdown().finally(() => process.exit(0)); });
  process.once("SIGINT", () => { void shutdown().finally(() => process.exit(0)); });
  await registerAssistantSkills();

  startArtifactCleanupScheduler();
  startComplianceRetentionScheduler();
  startAssistantReconciliation();
  startOwnerAppMigration();
  logger.info(tApp("foundation.log.boot.cleanupStarted"));
  const server = app.listen(port, () => {
    logger.info(`Server running on http://localhost:${port}`);
    try {
      const pgUrl = new URL(config.postgres.connectionString);
      logger.info(`${tApp("foundation.log.boot.dbConnected")} host=${pgUrl.hostname} port=${pgUrl.port || 5432}`);
    } catch {
      logger.info(tApp("foundation.log.boot.dbConfigured"));
    }
    if (isDev) logger.info(tApp("foundation.log.boot.devFrontend"));
  });
  // Long-running operations (such as async explanation jobs and SSE) own their own lifecycle.
  server.requestTimeout = 0;
}
