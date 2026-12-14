import type { Router } from "express";
import {
  PRODUCT_IN_USE, copyProductCurrentRequestSchema, deleteProductCurrentQuerySchema, deleteProductCurrentResponseSchema,
  deleteProductPanelQuerySchema, deleteProductPanelResponseSchema,
  productCatalogQuerySchema, productCurrentIdParamsSchema,
  productPanelInUseErrorSchema, productPanelListResponseSchema, productPanelResponseSchema, productPanelUsedBySchema,
  productProjectionInUseErrorSchema, productProjectionCatalogQuerySchema, productProjectionListResponseSchema, productProjectionResponseSchema,
} from "@ontomato/contracts/product-panels";
import type { CurrentProductKind } from "../../infrastructure/product-current";
import {
  copyCurrentProduct, currentProductUsedBy, deleteCurrentProduct, listCurrentProducts,
} from "../../services/product-panels/catalog";
import { HttpError } from "../../utils/errors";
import { normalizeErrorBody, zodIssuesToFieldErrors } from "../../utils/error-normalizer";
import { validateParams } from "../middleware/validate";
import { context, wrap } from "../utils/agent-host";
import { asyncHandler } from "../utils/http";

export function mountProductCatalog(router: Router, kind: CurrentProductKind) {
  router.get("/", wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const query = kind === "projection"
      ? productProjectionCatalogQuerySchema.parse(req.query)
      : productCatalogQuerySchema.parse(req.query);
    const result = await listCurrentProducts(owner, credentials, kind, query);
    const schema = kind === "projection" ? productProjectionListResponseSchema : productPanelListResponseSchema;
    res.json(schema.parse(result));
  }));
  if (kind === "panel") {
    router.get("/:id/used-by", wrap(async (req, res) => {
      const { owner, credentials } = context(req);
      const { id } = productCurrentIdParamsSchema.parse(req.params);
      const result = await currentProductUsedBy(owner, credentials, kind, id);
      res.json(productPanelUsedBySchema.parse(result));
    }));
  }
  router.delete("/:id", validateParams(productCurrentIdParamsSchema), asyncHandler(async (req, res) => {
    const { owner, credentials } = context(req);
    const query = (kind === "panel" ? deleteProductPanelQuerySchema : deleteProductCurrentQuerySchema).safeParse(req.query);
    if (!query.success)
      throw new HttpError(400, kind === "panel" ? "Invalid panel delete query" : "A current revision is required",
        "INVALID_REQUEST", undefined, { fieldErrors: zodIssuesToFieldErrors(query.error.issues) });
    try {
      const result = await deleteCurrentProduct(owner, credentials, kind, req.params.id, query.data.revision);
      const schema = kind === "panel" ? deleteProductPanelResponseSchema : deleteProductCurrentResponseSchema;
      res.json(schema.parse(result));
    } catch (error) {
      if (error instanceof HttpError && error.code === PRODUCT_IN_USE && error.details !== undefined) {
        const conflictSchema = kind === "panel" ? productPanelInUseErrorSchema : productProjectionInUseErrorSchema;
        res.status(409).json(
          conflictSchema.parse({
            success: false,
            error: normalizeErrorBody(error, { status: 409, source: "workbench" }),
            details: error.details,
          }),
        );
        return;
      }
      throw error;
    }
  }));
  router.post("/:id/copy", wrap(async (req, res) => {
    const { owner, credentials } = context(req);
    const { id } = productCurrentIdParamsSchema.parse(req.params);
    const copy = copyProductCurrentRequestSchema.parse(req.body);
    const record = await copyCurrentProduct(owner, credentials, kind, id, copy);
    res.json(kind === "projection"
      ? productProjectionResponseSchema.parse({ projection: record })
      : productPanelResponseSchema.parse({ panel: record }));
  }));
}
