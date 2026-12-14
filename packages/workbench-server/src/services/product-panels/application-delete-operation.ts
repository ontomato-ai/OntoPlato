import { z } from "zod";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import { APPLICATION, PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { HttpError } from "../../utils/errors";
import { applicationCatalogueClient } from "./application-catalogue";
import { applicationOperationText } from "./application-operation-text";
import { applicationOnlyProducts, applicationProductSchema, deleteApplicationProducts, type ApplicationProduct } from "./application-products";
import { applicationTargetLabel } from "./application-write-operations";
import { catalogWriteRefusal } from "./catalog-write-refusal";
import { inspectImpact, selectedTargetSchema } from "./local-operations";
import { readyPayload } from "./registered-data-read";
import type { PanelOperationAvailability, PanelRecordTarget, PanelWriteServerOperation } from "./server-operations";

function applicationDeleteRefusal(canMaintain: boolean | undefined, locale?: string) {
  if (canMaintain === undefined)
    return { reason: applicationOperationText(locale, "panels.productCatalog.application.availabilityUnavailable") };
  if (!canMaintain)
    return { reason: applicationOperationText(locale, "panels.productCatalog.application.readOnly") };
}

const applicationDeleteAvailabilitySchema = z.object({ canMaintain: z.boolean() });
const emptyObjectSchema = z.object({}).strict();

/** An application deletes for whoever maintains it; one the catalogue no longer has is refused as undecided. */
const applicationDeletion: PanelOperationAvailability<undefined, boolean | undefined> = {
  read: targets => ({
    reads: targets.map(target => ({ call: { type: APPLICATION, name: "deleteAvailability", parameters: { primaryKey: target!.primaryKey } } })),
    facts: results => results.map(result => result.status === "error" && result.code === "APPLICATION_NOT_FOUND"
      ? undefined : applicationDeleteAvailabilitySchema.parse(readyPayload(result).payload).canMaintain),
  }),
  row: row => row.fields.canMaintain === true,
  refuse: ({ facts, locale }) => applicationDeleteRefusal(facts, locale),
};

const applicationDeleteBasisSchema = z.object({ products: z.array(applicationProductSchema) }).strict();
const productObjectType = { panel: PRODUCT_PANEL, projection: PRODUCT_PROJECTION } as const;
const productLabel = ({ kind, name }: ApplicationProduct, locale?: string) =>
  applicationOperationText(locale, `panels.productCatalog.application.${kind}Label`, { name });

export const deletePublishedApplicationOperation: PanelWriteServerOperation = {
  handlerRef: "applications.delete",
  binding: { kind: "PlatformOperation", id: "applications.delete" },
  labelKey: "panels.productCatalog.applicationOperation.delete",
  kind: "action",
  effect: "write",
  batch: false,
  targetType: APPLICATION,
  targetInput: "application",
  targetSchema: selectedTargetSchema(APPLICATION),
  targetLabel: applicationTargetLabel("delete"),
  availability: applicationDeletion,
  inspectImpact: inspectImpact("applications.delete", async ({ initiator, locale }, [call]) => {
    const { primaryKey } = call.target as PanelRecordTarget;
    const detail = await applicationCatalogueClient(initiator.credentials).record(primaryKey);
    if (!detail.canMaintain) throw new HttpError(403, applicationOperationText(locale ?? initiator.credentials.locale, "panels.productCatalog.application.editRequired"), "PRODUCT_FORBIDDEN");
    const { appBuilderProjectStore } = await import("../app-builder/project-store");
    const [project, products] = await Promise.all([
      appBuilderProjectStore.findByAppId(initiator.owner.domainId, primaryKey),
      applicationOnlyProducts(initiator.owner, initiator.credentials, detail),
    ]);
    const language = locale ?? initiator.credentials.locale;
    const label = localizedApplicationText(detail.names, language) ?? primaryKey;
    const summary = applicationOperationText(language, project ? "panels.appBuilder.deletePublishedWithSource" : "panels.appBuilder.deletePublished", { name: label });
    const application = { target: { objectType: APPLICATION, primaryKey }, label };
    if (!products.length) return { summary, total: 1, objects: [application] };
    // Listed as they stand now; when the delete runs, each is judged again by the single-item delete.
    return {
      summary: `${summary} ${applicationOperationText(language, "panels.productCatalog.application.deleteProductsImpact", { count: products.length })}`,
      total: 1 + products.length,
      objects: [application, ...products.map(item => ({
        target: { objectType: productObjectType[item.kind], primaryKey: item.id }, label: productLabel(item, language),
      }))],
      option: { label: applicationOperationText(language, "panels.productCatalog.application.deleteProductsOption"), checked: true },
      basis: { products },
    };
  }),
  inputSchema: emptyObjectSchema,
  resultSchema: emptyObjectSchema,
  async execute({ locale, executor: { owner, credentials } }, target, _input, _intentId, basis, option) {
    const id = (target as PanelRecordTarget).primaryKey;
    try {
      const { deletePublishedApplication } = await import("../app-builder/project-service");
      await deletePublishedApplication(owner, credentials, id);
      const application = { objectType: APPLICATION, primaryKey: id };
      const language = locale ?? credentials.locale;
      const deletedMessage = applicationOperationText(language, "panels.productCatalog.application.deleted");
      if (!option) return { kind: "success", data: {}, message: deletedMessage, affected: { objects: [application], objectTypes: [APPLICATION] } };
      const listed = applicationDeleteBasisSchema.parse(basis).products;
      const { deleted, kept } = await deleteApplicationProducts(owner, credentials, listed);
      const removed = deleted.map(({ kind, id: primaryKey }) => ({ objectType: productObjectType[kind], primaryKey }));
      return {
        kind: "success", data: {},
        message: kept.length
          ? applicationOperationText(language, "panels.productCatalog.application.productsKept", {
              items: new Intl.ListFormat(language, { type: "conjunction" }).format(kept.map(item => applicationOperationText(language,
                "panels.productCatalog.application.productKept", { name: productLabel(item, language), reason: item.reason }))),
            })
          : deletedMessage,
        affected: {
          objects: [application, ...removed],
          objectTypes: [APPLICATION, ...new Set(removed.map(item => item.objectType))],
          removed,
        },
      };
    } catch (error) {
      if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
      return catalogWriteRefusal(error, locale ?? credentials.locale);
    }
  },
};
