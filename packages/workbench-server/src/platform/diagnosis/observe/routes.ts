import { workbenchManagement, workbenchRoutePath, type WorkbenchManagementOperation } from "@ontomato/contracts/workbench-management";
import { requireManagement } from "../../../identity/management";
import type {
  HttpResponse,
  HttpAcknowledgement,
} from "@ontomato/contracts/http";
import type {
  ArtifactFilePreview,
  ArtifactFileTreeNode,
  ErrorSummary,
  Flowchart,
  LogParseResult,
  LogSource,
  LogSourceConfig,
  LogSourceProbeResult,
  ParsedLogRecord,
  RetainedWorkspaceManifest,
  TimelineEvent,
  WorkspaceManifest,
  LogSourceType,
} from "@ontomato/contracts/observe";
import {
  requireDomainId,
  type AuthenticatedRequest,
} from "../../../utils/request-identity";
import { assistantEvidenceReader } from "./workspaces/assistant-source";
import { parseTurnKey } from "../../../logging/log-context";
import { HttpError } from "../../../utils/errors";
import { sendError } from "../../../utils/http-error-response";
import type {
  BackendLogQueryParams,
} from "./types";
/**
 * Observe API routes.
 *
 * Mounted at /api/observe in server.ts.
 */

import { Request, Response, NextFunction, Router } from "express";
import { createLogger } from "../../../logging/logger";

import { getLogSourceConfig, setLogSourceConfig } from "./config";
import { listLogSources, probeLogSource } from "./log-sources/manager";
import {
  queryAppLogs,
  queryBackendLogs,
  getErrorSummary,
} from "./query";
import { buildTurnWorkspace } from "./workspaces/builder";
import {
  listWorkspaces,
  loadManifest,
  deleteWorkspace,
} from "./workspaces/store";
import {
  getFileTree,
  readWorkspaceFile,
  readWorkspaceFilePreview,
  createWorkspaceZip,
} from "./workspaces/artifact-file";
import { refreshLiveLogSources } from "./live-logs";
import {
  clearArtifactRetentionBestEffort,
  getArtifactRetentionSnapshot,
} from "./artifact-retention/store";
import { hasArtifactRetention } from "./artifact-retention/types";
import { WORKSPACE_DIRS } from "./workspaces/store";
import { tApp } from "../../../i18n";

const router: ReturnType<typeof Router> = Router();
const logger = createLogger("observe:routes");

async function verifyTurnAccess(req: Request, turnKey: string): Promise<void> {
  const turn = parseTurnKey(turnKey);
  if (!turn) throw new HttpError(400, "Invalid turnKey");
  const identity = req as AuthenticatedRequest;
  const domainId = requireDomainId(identity);
  const manifest = loadManifest(turnKey);
  if (manifest) {
    if (manifest.domainId !== domainId)
      throw new HttpError(403, "Workspace access denied");
    if (req.method !== "POST") return;
  }
  await assistantEvidenceReader().verifyDomain(turn.threadId, domainId);
}

function verifyTurnRequest(req: Request, _res: Response, next: NextFunction): void {
  const turnKeys = [req.params.turnKey, req.query.turnKey, req.body?.turnKey]
    .filter(key => key !== undefined);
  void Promise.all(turnKeys.map(key => verifyTurnAccess(req, String(key))))
    .then(() => next(), next);
}

function admit(operation: WorkbenchManagementOperation | ((req: Request) => WorkbenchManagementOperation)) {
  return [requireManagement(operation), verifyTurnRequest];
}

const readLogs = admit(workbenchManagement.opsLogsRead);
const readLogSources = admit(workbenchManagement.opsLogSourcesRead);
const readTurn = admit(workbenchManagement.opsTurnEvidenceRead);


/* ================================================================== */
/*  Log Sources                                                       */
/* ================================================================== */

/**
 * GET /log-sources - List all log sources with availability status.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsLogSourcesRead.routes.sources, "/api/observe"),
  ...readLogSources,
  (_req: Request, res: Response<HttpResponse<LogSource[]>>) => {
    try {
      const sources = listLogSources();
      res.json({ success: true, data: sources });
    } catch (error) {
      logger.error("Failed to list log sources", error instanceof Error ? error : new Error(String(error)));
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /log-source-config - Get current log source configuration.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsLogSourcesRead.routes.config, "/api/observe"),
  ...readLogSources,
  (_req: Request, res: Response<HttpResponse<LogSourceConfig>>) => {
    try {
      const config = getLogSourceConfig();
      res.json({ success: true, data: config });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * PUT /log-source-config - Save log source configuration (runtime override).
 */
router.put(
  workbenchRoutePath(workbenchManagement.opsLogSourcesChange.routes.update, "/api/observe"),
  ...admit(workbenchManagement.opsLogSourcesChange),
  (req: Request, res: Response<HttpResponse<LogSourceConfig>>) => {
    try {
      const body = req.body as Partial<LogSourceConfig>;

      const config: LogSourceConfig = {
        backendNodes: Array.isArray(body.backendNodes)
          ? body.backendNodes
              .map((item) => ({
                nodeId: String(
                  (item as { nodeId?: unknown }).nodeId || "",
                ).trim(),
                baseUrl: String(
                  (item as { baseUrl?: unknown }).baseUrl || "",
                ).trim(),
              }))
              .filter((item) => item.nodeId && item.baseUrl)
          : [],
      };

      setLogSourceConfig(config);
      refreshLiveLogSources();
      logger.info(`Log source config updated backendNodeCount=${config.backendNodes.length}`);

      res.json({ success: true, data: config });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * POST /log-sources/probe - Test connectivity of a specific log source.
 *
 * Body: { sourceType: "data-agent-app" | "ontomato-app" | "agent-runtime" | "backend-node-api" }
 */
router.post(
  workbenchRoutePath(workbenchManagement.opsLogSourcesProbe.routes.probe, "/api/observe"),
  ...admit(workbenchManagement.opsLogSourcesProbe),
  async (req: Request, res: Response<HttpResponse<LogSourceProbeResult>>) => {
    try {
      const { sourceType } = req.body as { sourceType?: LogSourceType };

      if (!sourceType) {
        sendError(res, new HttpError(400, "sourceType is required"));
        return;
      }

      const result = await probeLogSource(sourceType, {
        token: (req as AuthenticatedRequest).token,
      });
      res.json({ success: true, data: result });
    } catch (error) {
      logger.error("Probe failed", error instanceof Error ? error : new Error(String(error)));
      sendError(res, error, 500);
    }
  },
);

/* ================================================================== */
/*  Parse & Errors                                                    */
/* ================================================================== */

/**
 * POST /parse - Trigger parsing by time range.
 *
 * Body: { startTime?: string, endTime?: string }
 */
router.post(
  workbenchRoutePath(workbenchManagement.opsLogsRead.routes.parse, "/api/observe"),
  ...readLogs,
  async (req: Request, res: Response<HttpResponse<LogParseResult>>) => {
    try {
      const { startTime, endTime } = req.body as {
        startTime?: string;
        endTime?: string;
      };

      if (!startTime) {
        sendError(res, new HttpError(400, "startTime is required"));
        return;
      }

      // Logs are environment-level evidence and their content is not filtered by domain; callers must still carry a business domain.
      requireDomainId(req as AuthenticatedRequest);
      const appLogs = await queryAppLogs({ startTime, endTime });
      res.json({
        success: true,
        data: { appLogCount: appLogs.length, llmLogCount: 0 },
      });
    } catch (error) {
      logger.error("Parse failed", error instanceof Error ? error : new Error(String(error)));
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /errors - Error summary across all log sources.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsLogsRead.routes.errors, "/api/observe"),
  ...readLogs,
  async (req: Request, res: Response<HttpResponse<ErrorSummary>>) => {
    try {
      const turnKey = req.query.turnKey as string | undefined;
      const startTime = req.query.startTime as string | undefined;
      const endTime = req.query.endTime as string | undefined;
      const limit = req.query.limit
        ? parseInt(req.query.limit as string, 10)
        : undefined;

      // Logs are environment-level evidence and their content is not filtered by domain; callers must still carry a business domain.
      requireDomainId(req as AuthenticatedRequest);
      const summary = await getErrorSummary(
        {
          turnKey,
          startTime,
          endTime,
          limit,
        },
        { token: (req as AuthenticatedRequest).token },
      );
      res.json({ success: true, data: summary });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/* ================================================================== */
/*  Turns                                                             */
/* ================================================================== */

/**
 * POST /turns - Create or on-demand build a Turn workspace.
 *
 * Body: { turnKey: string, force?: boolean }
 */
router.post(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceBuild.routes.build, "/api/observe"),
  ...admit(req => {
    const force: unknown = req.body?.force;
    if (force !== undefined && typeof force !== "boolean")
      throw new HttpError(400, "force must be a boolean", "INVALID_REQUEST");
    return force ? workbenchManagement.opsTurnEvidenceRefresh : workbenchManagement.opsTurnEvidenceBuild;
  }),
  async (req: Request, res: Response<HttpResponse<WorkspaceManifest>>) => {
    try {
      const { turnKey, force } = req.body as {
        turnKey?: string;
        force?: boolean;
      };

      if (!turnKey) {
        sendError(res, new HttpError(400, "turnKey is required"));
        return;
      }

      const sourceTurn = parseTurnKey(turnKey);
      if (!sourceTurn) throw new Error("Invalid turnKey");
      const domainId = requireDomainId(req as AuthenticatedRequest);
      await assistantEvidenceReader().verifyDomain(sourceTurn.threadId, domainId);
      const saved = loadManifest(turnKey);
      if (saved && saved.domainId !== domainId) throw new Error("Turn not found");
      if (force) {
        deleteWorkspace(turnKey);
      } else {
        const existing = loadManifest(turnKey);
        if (existing) {
          res.json({ success: true, data: existing });
          return;
        }
      }

      const manifest = await buildTurnWorkspace({
        turnKey,
        domainId: requireDomainId(req as AuthenticatedRequest),
        token: (req as AuthenticatedRequest).token,
        apiKey: (req as AuthenticatedRequest).apiKey,
        userId: (req as AuthenticatedRequest).userId,
      });
      res.status(201).json({ success: true, data: manifest });
    } catch (error) {
      logger.error("Failed to create turn workspace", error instanceof Error ? error : new Error(String(error)));
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /turns - List all Turn workspaces.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.list, "/api/observe"),
  ...readTurn,
  async (
    req: Request,
    res: Response<HttpResponse<RetainedWorkspaceManifest[]>>,
  ) => {
    try {
      const keptKeys = await getArtifactRetentionSnapshot();
      const domainId = requireDomainId(req as AuthenticatedRequest);
      const turns = listWorkspaces()
        .filter((manifest) => manifest.domainId === domainId)
        .filter((manifest) => manifest.turnKey)
        .map((manifest) => ({
          ...manifest,
          kept: hasArtifactRetention(
            keptKeys,
            "turn-workspace",
            manifest.turnKey || manifest.workspaceId,
          ),
        }));
      res.json({ success: true, data: turns });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /turns/:turnKey - Get stored Turn manifest only.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.record, "/api/observe"),
  ...readTurn,
  async (
    req: Request,
    res: Response<HttpResponse<RetainedWorkspaceManifest>>,
  ) => {
    try {
      const manifest = loadManifest(req.params.turnKey);

      if (!manifest) {
        sendError(res, new HttpError(404, "Turn workspace not found"));
        return;
      }

      const keptKeys = await getArtifactRetentionSnapshot();
      res.json({
        success: true,
        data: {
          ...manifest,
          kept: hasArtifactRetention(
            keptKeys,
            "turn-workspace",
            req.params.turnKey,
          ),
        },
      });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * DELETE /turns/:turnKey - Delete a Turn workspace.
 */
router.delete(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceDelete.routes.delete, "/api/observe"),
  ...admit(workbenchManagement.opsTurnEvidenceDelete),
  async (req: Request, res: Response<HttpAcknowledgement>) => {
    try {
      const deleted = deleteWorkspace(req.params.turnKey);
      if (!deleted) {
        sendError(res, new HttpError(404, "Turn workspace not found"));
        return;
      }
      await clearArtifactRetentionBestEffort(
        "turn-workspace",
        req.params.turnKey,
      );
      res.json({ success: true });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /turns/:turnKey/tree - File tree of Turn workspace.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.tree, "/api/observe"),
  ...readTurn,
  (req: Request, res: Response<HttpResponse<ArtifactFileTreeNode>>) => {
    try {
      const tree = getFileTree(req.params.turnKey);
      if (!tree) {
        sendError(res, new HttpError(404, "Turn workspace not found"));
        return;
      }
      res.json({ success: true, data: tree });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /turns/:turnKey/files/* - Preview a file from Turn workspace.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.files, "/api/observe"),
  ...readTurn,
  async (req: Request, res: Response<HttpResponse<ArtifactFilePreview>>) => {
    try {
      const turnKey = req.params.turnKey;
      const relativePath = req.params[0] || "";

      if (!relativePath) {
        sendError(res, new HttpError(400, "File path is required"));
        return;
      }

      const preview = await readWorkspaceFilePreview(turnKey, relativePath);
      if (preview === null) {
        sendError(res, new HttpError(404, "File not found"));
        return;
      }
      res.json({ success: true, data: preview });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /turns/:turnKey/download - Download Turn workspace as zip.
 */
router.get(workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.download, "/api/observe"), ...readTurn, (req: Request, res: Response) => {
  try {
    const turnKey = req.params.turnKey;
    const zipBuffer = createWorkspaceZip(turnKey);

    if (!zipBuffer) {
      sendError(res, new HttpError(404, "Turn workspace not found"));
      return;
    }

    res.setHeader("Content-Type", "application/zip");
    res.setHeader(
      "Content-Disposition",
      `attachment; filename="turn-${turnKey}.zip"`,
    );
    res.send(zipBuffer);
  } catch (error) {
    sendError(res, error, 500);
  }
});

/**
 * GET /turns/:turnKey/timeline - Get Turn timeline.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.timeline, "/api/observe"),
  ...readTurn,
  (req: Request, res: Response<HttpResponse<TimelineEvent[]>>) => {
    try {
      const stored = readWorkspaceFile(
        req.params.turnKey,
        `${WORKSPACE_DIRS.DIAGNOSTICS}/timeline.json`,
      );
      if (!stored) {
        sendError(res, new HttpError(404, "Stored timeline not found"));
        return;
      }

      res.json({ success: true, data: JSON.parse(stored) });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/**
 * GET /turns/:turnKey/flowchart - Get Turn flowchart.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRead.routes.flowchart, "/api/observe"),
  ...readTurn,
  (req: Request, res: Response<HttpResponse<Flowchart>>) => {
    try {
      const stored = readWorkspaceFile(
        req.params.turnKey,
        `${WORKSPACE_DIRS.DIAGNOSTICS}/flowchart.json`,
      );
      if (!stored) {
        sendError(res, new HttpError(404, "Stored flowchart not found"));
        return;
      }

      res.json({ success: true, data: JSON.parse(stored) });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

/* ================================================================== */
/*  Log Queries                                                       */
/* ================================================================== */

/**
 * GET /backend-logs - Query backend logs through turnKey -> query run -> sessions -> node windows.
 */
router.get(
  workbenchRoutePath(workbenchManagement.opsLogsRead.routes.backend, "/api/observe"),
  ...readLogs,
  async (req: Request, res: Response<HttpResponse<ParsedLogRecord[]>>) => {
    try {
      // Backend logs are environment-level evidence and their content is not filtered by domain; callers must still carry a business domain.
      requireDomainId(req as AuthenticatedRequest);
      const params: BackendLogQueryParams = {
        turnKey: req.query.turnKey as string | undefined,
        keyword: req.query.keyword as string | undefined,
        limit: req.query.limit
          ? parseInt(req.query.limit as string, 10)
          : undefined,
        offset: req.query.offset
          ? parseInt(req.query.offset as string, 10)
          : undefined,
      };

      if (!params.turnKey) {
        sendError(res, new HttpError(400, "turnKey is required"));
        return;
      }

      const logs = await queryBackendLogs(params, {
        token: (req as AuthenticatedRequest).token,
      });
      res.json({ success: true, data: logs });
    } catch (error) {
      sendError(res, error, 500);
    }
  },
);

export default router;
