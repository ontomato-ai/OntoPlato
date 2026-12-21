import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { HttpErrorResponse } from "@ontomato/contracts/http";
import type { Response } from "express";
import { normalizeErrorBody } from "./error-normalizer";

/** Writes the single unified Workbench HTTP error envelope `{ success: false, error: PlatformErrorBody }`. */
export function sendProblem(res: Response, status: number, problem: PlatformErrorBody): void {
  const body: HttpErrorResponse = {
    success: false,
    error: problem,
  };
  res.status(status).json(body);
}

export function sendError(res: Response, error: unknown, status?: number): void {
  const providedStatus = (error as { status?: unknown } | null)?.status;
  const fallbackStatus = typeof providedStatus === "number" ? providedStatus : 500;
  const finalStatus = status ?? fallbackStatus;
  const problem = normalizeErrorBody(error, { status: finalStatus, source: "workbench" });
  const { detail: _internalDetail, ...publicProblem } = problem;
  sendProblem(res, finalStatus, publicProblem);
}
