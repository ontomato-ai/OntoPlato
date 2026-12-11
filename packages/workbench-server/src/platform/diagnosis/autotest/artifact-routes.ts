import type { HttpResponse } from "@ontomato/contracts/http";
import type {
  ArtifactFilePreview,
  ArtifactFileTreeNode,
  Flowchart,
  TimelineEvent,
  WorkspaceManifest,
} from "@ontomato/contracts/observe";
/**
 * Case artifact API routes.
 *
 * Provides access to autotest case artifacts stored under:
 *   data/autotest/runs/{runId}/{caseId}/
 *
 * Mounted at /api/observe/autotest/runs/:runId/cases/:caseId/artifacts
 * in the autotest router.
 */

import path from "node:path";
import AdmZip from "adm-zip";
import { Request, Response, Router } from "express";
import { createLogger } from "../../../logging/logger";
import { HttpError } from "../../../utils/errors";
import { sendError } from "../../../utils/http-error-response";
import { autotestConfig } from "./config";
import { loadRunMeta } from "./results/store";
import type { AuthenticatedRequest } from "../../../utils/request-identity";
import {
  addDirToZip,
  buildArtifactFileTree,
  resolveCaseArtifactDir,
  loadManifestAtArtifactDir,
  readPhysicalFilePreview,
  readArtifactFile,
  resolveArtifactFilePath,
} from "../observe/workspaces/artifact-file";
import { WORKSPACE_DIRS } from "../observe/workspaces/store";

const router: ReturnType<typeof Router> = Router({ mergeParams: true });
const logger = createLogger("autotest:artifact-routes");

/* ================================================================== */
/*  Helpers                                                            */
/* ================================================================== */

/**
 * Middleware-style guard: validates the run exists and the case artifact
 * directory is present. Sends 404 on failure.
 *
 * Returns the resolved artifact directory path, or null if the response
 * was already sent.
 */
function guardArtifactDir(req: Request, res: Response): string | null {
  const { runId, caseId } = req.params;

  const meta = loadRunMeta(runId);
  const domainId = (req as AuthenticatedRequest).domainId;
  if (!domainId || meta?.domainId !== domainId) {
    sendError(res, new HttpError(404, "Run not found"));
    return null;
  }

  const artifactDir = resolveCaseArtifactDir(autotestConfig.dataDir, runId, caseId);
  if (!artifactDir) {
    sendError(res, new HttpError(404, "Case artifacts not found"));
    return null;
  }

  return artifactDir;
}

/* ================================================================== */
/*  Routes                                                             */
/* ================================================================== */

/**
 * GET / - Get manifest (meta information) for a case's artifacts.
 *
 * Returns the manifest.json content. 404 if artifacts do not exist.
 */
router.get("/", (req: Request, res: Response<HttpResponse<WorkspaceManifest>>) => {
  try {
    const artifactDir = guardArtifactDir(req, res);
    if (!artifactDir) return;

    const manifest = loadManifestAtArtifactDir(artifactDir, "");
    if (!manifest) {
      sendError(res, new HttpError(404, "Manifest not found"));
      return;
    }

    res.json({ success: true, data: manifest });
  } catch (error) {
    logger.error("Failed to get case manifest", error instanceof Error ? error : new Error(String(error)));
    sendError(res, error, 500);
  }
});

/**
 * GET /tree - File tree of case artifacts.
 */
router.get("/tree", (req: Request, res: Response<HttpResponse<ArtifactFileTreeNode[]>>) => {
  try {
    const artifactDir = guardArtifactDir(req, res);
    if (!artifactDir) return;

    const tree = buildArtifactFileTree(artifactDir);
    res.json({ success: true, data: tree });
  } catch (error) {
    logger.error("Failed to list case artifact tree", error instanceof Error ? error : new Error(String(error)));
    sendError(res, error, 500);
  }
});

/**
 * GET /files/* - Preview/download a file from case artifacts.
 */
router.get("/files/*", async (req: Request, res: Response<HttpResponse<ArtifactFilePreview>>) => {
  try {
    const artifactDir = guardArtifactDir(req, res);
    if (!artifactDir) return;

    const filePath = req.params[0];
    if (!filePath) {
      sendError(res, new HttpError(400, "File path is required"));
      return;
    }

    if (filePath.includes("..") || path.isAbsolute(filePath)) {
      sendError(res, new HttpError(400, "Invalid file path"));
      return;
    }

    const fullPath = resolveArtifactFilePath(artifactDir, filePath);

    // Security: ensure resolved path stays within artifact directory
    if (!fullPath) {
      sendError(res, new HttpError(400, "Invalid file path"));
      return;
    }

    const preview = await readPhysicalFilePreview(fullPath);
    if (!preview) {
      sendError(res, new HttpError(404, "File not found"));
      return;
    }

    res.json({ success: true, data: preview });
  } catch (error) {
    logger.error("Failed to serve case artifact file", error instanceof Error ? error : new Error(String(error)));
    sendError(res, error, 500);
  }
});

/**
 * GET /download - Download case artifacts as a ZIP archive.
 */
router.get("/download", (req: Request, res: Response) => {
  try {
    const artifactDir = guardArtifactDir(req, res);
    if (!artifactDir) return;

    const { runId, caseId } = req.params;

    const zip = new AdmZip();
    addDirToZip(zip, artifactDir, caseId);
    const zipBuffer = zip.toBuffer();

    const filename = `${runId}_${caseId}.zip`;
    res.setHeader("Content-Type", "application/zip");
    res.setHeader("Content-Disposition", `attachment; filename="${filename}"`);
    res.send(zipBuffer);
  } catch (error) {
    logger.error("Failed to create case artifact archive", error instanceof Error ? error : new Error(String(error)));
    if (!res.headersSent) {
      sendError(res, error, 500);
    }
  }
});

/**
 * GET /timeline - Get timeline for a case's artifacts.
 *
 * Reads from the stored diagnostics/timeline.json within the case artifact directory.
 */
router.get("/timeline", (req: Request, res: Response<HttpResponse<TimelineEvent[]>>) => {
  try {
    const artifactDir = guardArtifactDir(req, res);
    if (!artifactDir) return;

    const timelinePath = path.join(artifactDir, WORKSPACE_DIRS.DIAGNOSTICS, "timeline.json");
    const stored = readArtifactFile(timelinePath);
    if (stored === null) {
      sendError(res, new HttpError(404, "Timeline not found"));
      return;
    }

    const timeline = JSON.parse(stored);
    res.json({ success: true, data: timeline });
  } catch (error) {
    logger.error("Failed to get case timeline", error instanceof Error ? error : new Error(String(error)));
    sendError(res, error, 500);
  }
});

/**
 * GET /flowchart - Get flowchart for a case's artifacts.
 *
 * Reads from the stored diagnostics/flowchart.json within the case artifact directory.
 */
router.get("/flowchart", (req: Request, res: Response<HttpResponse<Flowchart>>) => {
  try {
    const artifactDir = guardArtifactDir(req, res);
    if (!artifactDir) return;

    const flowchartPath = path.join(artifactDir, WORKSPACE_DIRS.DIAGNOSTICS, "flowchart.json");
    const stored = readArtifactFile(flowchartPath);
    if (stored === null) {
      sendError(res, new HttpError(404, "Flowchart not found"));
      return;
    }

    const flowchart = JSON.parse(stored);
    res.json({ success: true, data: flowchart });
  } catch (error) {
    logger.error("Failed to get case flowchart", error instanceof Error ? error : new Error(String(error)));
    sendError(res, error, 500);
  }
});

export default router;
