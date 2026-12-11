import type { HttpResponse } from "@ontomato/contracts/http";
import type { ArtifactRetention, ArtifactType } from "@ontomato/contracts/observe";
import { workbenchManagement, workbenchRoutePath } from "@ontomato/contracts/workbench-management";
import { Request, Response, Router } from "express";
import { createLogger } from "../../logging/logger";
import { loadRunMeta } from "./autotest/results/store";
import { loadManifest } from "./observe/workspaces/store";
import { setArtifactKept } from "./observe/artifact-retention/store";
import { isArtifactType } from "./observe/artifact-retention/types";
import type { AuthenticatedRequest } from "../../utils/request-identity";
import { HttpError } from "../../utils/errors";
import { sendError } from "../../utils/http-error-response";
import { requireManagement } from "../../identity/management";

const router: ReturnType<typeof Router> = Router();
const logger = createLogger("artifact-retention:routes");
const retentionOperations = {
  "turn-workspace": workbenchManagement.opsTurnEvidenceRetention,
  "autotest-run": workbenchManagement.opsRunsRetention,
} satisfies Record<ArtifactType, unknown>;

router.put(
  workbenchRoutePath(workbenchManagement.opsTurnEvidenceRetention.routes.update, "/api/observe/retention"),
  requireManagement(req => {
    const { artifactType } = req.params;
    if (!isArtifactType(artifactType)) throw new HttpError(400, "Invalid artifact type");
    return retentionOperations[artifactType];
  }),
  async (req: Request, res: Response<HttpResponse<ArtifactRetention>>) => {
    const artifactType = req.params.artifactType as ArtifactType;
    const artifactId = req.params.artifactId;
    const kept = (req.body as { kept?: unknown })?.kept;

    if (!isValidArtifactId(artifactId)) {
      sendError(res, new HttpError(400, "Invalid artifact ID"));
      return;
    }
    if (typeof kept !== "boolean") {
      sendError(res, new HttpError(400, "kept must be a boolean"));
      return;
    }

    try {
      if (!artifactExists(artifactType, artifactId, (req as AuthenticatedRequest).domainId)) {
        sendError(res, new HttpError(404, "Artifact not found"));
        return;
      }

      await setArtifactKept(artifactType, artifactId, kept);
      logger.info(`Artifact retention updated artifactType=${artifactType} artifactId=${artifactId} kept=${kept}`);
      res.json({ success: true, data: { kept } });
    } catch (error) {
      logger.error(
        `Failed to update artifact retention artifactType=${artifactType} artifactId=${artifactId}`,
        error instanceof Error ? error : new Error(String(error)),
      );
      sendError(res, error, 500);
    }
  }
);

function artifactExists(
  artifactType: ArtifactType,
  artifactId: string,
  domainId?: string
): boolean {
  const artifact =
    artifactType === "turn-workspace" ? loadManifest(artifactId) : loadRunMeta(artifactId);
  return !!domainId && artifact?.domainId === domainId;
}

function isValidArtifactId(artifactId: string): boolean {
  return (
    !!artifactId &&
    !/[/\\:*?"<>|]/.test(artifactId) &&
    !artifactId.includes("\u0000") &&
    !artifactId.includes("..")
  );
}

export default router;
