import { Request, Response, NextFunction } from "express";
import { z } from "zod";
import { tApp } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { zodIssuesToFieldErrors } from "../../utils/error-normalizer";
import { sendError } from "../../utils/http-error-response";

/**
 * Returns Express middleware that validates `req.body` against the given
 * Zod schema. On failure, responds with 400 and typed `fieldErrors` inside `PlatformErrorBody`.
 */
export function validateBody(schema: z.ZodTypeAny) {
  return (req: Request, res: Response, next: NextFunction): void => {
    const result = schema.safeParse(req.body);
    if (!result.success) {
      sendError(
        res,
        new HttpError(400, tApp("foundation.validation.body"), "VALIDATION_ERROR", undefined, {
          fieldErrors: zodIssuesToFieldErrors(result.error.issues),
        }),
        400,
      );
      return;
    }
    req.body = result.data;
    next();
  };
}

/**
 * Returns Express middleware that validates `req.query` against the given
 * Zod schema.
 */
export function validateQuery(schema: z.ZodTypeAny) {
  return (req: Request, res: Response, next: NextFunction): void => {
    const result = schema.safeParse(req.query);
    if (!result.success) {
      sendError(
        res,
        new HttpError(400, tApp("foundation.validation.query"), "VALIDATION_ERROR", undefined, {
          fieldErrors: zodIssuesToFieldErrors(result.error.issues),
        }),
        400,
      );
      return;
    }
    req.query = result.data as any;
    next();
  };
}

/**
 * Returns Express middleware that validates `req.params` against the given
 * Zod schema.
 */
export function validateParams(schema: z.ZodTypeAny) {
  return (req: Request, res: Response, next: NextFunction): void => {
    const result = schema.safeParse(req.params);
    if (!result.success) {
      sendError(
        res,
        new HttpError(400, tApp("foundation.validation.params"), "VALIDATION_ERROR", undefined, {
          fieldErrors: zodIssuesToFieldErrors(result.error.issues),
        }),
        400,
      );
      return;
    }
    req.params = result.data as any;
    next();
  };
}
