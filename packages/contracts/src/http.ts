import type { ErrorBodyParams, PlatformErrorBody } from "./error-body";

export interface HttpErrorResponse {
  success: false;
  error: string;
  code?: string;
  params?: ErrorBodyParams;
  correlationId?: string;
  detail?: string;
  details?: unknown;
  /** Unified error body contract (RFC 9457-inspired) for shared UI fallback rendering. */
  problem?: PlatformErrorBody;
}

export interface HttpSuccessResponse<T> {
  success: true;
  data: T;
}

export type HttpResponse<T> = HttpSuccessResponse<T> | HttpErrorResponse;

export type HttpAcknowledgement = { success: true } | HttpErrorResponse;
