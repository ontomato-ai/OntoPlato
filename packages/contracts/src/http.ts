import type { PlatformErrorBody } from "./error-body";

export interface HttpErrorResponse {
  success: false;
  error: PlatformErrorBody;
}

export interface HttpSuccessResponse<T> {
  success: true;
  data: T;
}

export type HttpResponse<T> = HttpSuccessResponse<T> | HttpErrorResponse;

export type HttpAcknowledgement = { success: true } | HttpErrorResponse;
