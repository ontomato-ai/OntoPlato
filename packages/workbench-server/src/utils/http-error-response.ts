import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { HttpErrorResponse } from "@ontomato/contracts/http";
import type { Response } from "express";
import { toErrorMessage } from "./errors";
import { normalizeErrorBody } from "./error-normalizer";

export interface SendProblemOptions {
  fallbackError?: string;
  details?: unknown;
}

/** Writes one unified Workbench HTTP error envelope carrying the normalized `problem` contract. */
export function sendProblem(
  res: Response,
  status: number,
  problem: PlatformErrorBody,
  options: SendProblemOptions = {},
): void {
  const body: HttpErrorResponse = {
    success: false,
    error: problem.message ?? options.fallbackError ?? problem.detail ?? problem.code,
    code: problem.code,
    ...(problem.params ? { params: problem.params } : {}),
    ...(problem.correlationId ? { correlationId: problem.correlationId } : {}),
    ...(problem.detail ? { detail: problem.detail } : {}),
    problem,
  };

  if (options.details && typeof options.details === "object") {
    body.details = options.details;
  }

  res.status(status).json(body);
}

export function sendError(res: Response, error: unknown, status?: number) {
  const providedStatus = (error as { status?: unknown } | null)?.status;
  const fallbackStatus = typeof providedStatus === "number" ? providedStatus : 500;
  const finalStatus = status ?? fallbackStatus;
  const message = toErrorMessage(error);
  const problem = normalizeErrorBody(error, { status: finalStatus, source: "workbench" });
  const details = (error as { details?: unknown } | null)?.details;
  sendProblem(res, finalStatus, problem, { fallbackError: message, details });
}
