import type { ErrorBodyParams, PlatformFieldError } from "@ontomato/contracts/error-body";

export interface HttpErrorOptions {
  readonly fieldErrors?: readonly PlatformFieldError[];
  readonly params?: ErrorBodyParams;
}

export class HttpError extends Error {
  readonly fieldErrors?: readonly PlatformFieldError[];
  readonly params?: ErrorBodyParams;

  constructor(
    readonly status: number,
    message: string,
    readonly code?: string,
    readonly details?: unknown,
    options?: HttpErrorOptions,
  ) {
    super(message);
    this.fieldErrors = options?.fieldErrors;
    this.params = options?.params;
  }
}

export function toErrorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
