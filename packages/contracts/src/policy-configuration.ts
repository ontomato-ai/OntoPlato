import { z } from "zod";
import { entryDependencySchema } from "./entry-dependencies";
import {
  objectPermissionGrantScopeSchema,
  objectPermissionKindSchema,
  wildcardObjectGrantSchema,
} from "./object-policy-access";

const id = z.string().min(1);

export const managementOperationsSchema = z.array(id);

const managementOperationSchema = z.object({
  id,
  label: z.string(),
  access: z.enum(["READ", "CHANGE"]),
  accessLabel: z.string(),
  endpoints: z.array(z.string()),
});

export const managementOperationCatalogSchema = z.object({
  groups: z.array(z.object({
    id,
    label: z.string(),
    description: z.string().nullish(),
    operations: z.array(managementOperationSchema),
  })),
});

const policyObjectSchema = z.object({
  layer: z.enum(["PRODUCT", "CAPABILITY"]),
  kind: objectPermissionKindSchema,
  kindLabel: z.string(),
  id,
  label: z.string(),
  builtin: z.boolean(),
  /** JSON Pointer to the existing form control for this grant. */
  field: z.string(),
  /** For actions, execution scopes and edit grants are stored in separate controls. */
  editField: z.string().optional(),
  /** Values accepted by the form control, including "none" for tier controls. */
  levels: z.array(z.object({ id, label: z.string() })),
});
export const policyObjectCatalogSchema = z.array(policyObjectSchema);

const policyEntryObjectSchema = policyObjectSchema.extend({
  requiredVerb: entryDependencySchema.shape.verb,
  grantedTier: z.enum(["USE", "VIEW", "EDIT", "EXECUTE"]).nullable(),
  gap: z.boolean(),
  grantable: z.boolean(),
  restriction: z.string().optional(),
  existingScopes: z.array(objectPermissionGrantScopeSchema).optional(),
  targetClass: z.string().nullish(),
  targetKeyField: z.string().nullish(),
});

export const policyEntryTreeSchema = z.object({
  canManage: z.boolean(),
  manageRefusal: z.string().nullable(),
  applications: z.array(z.object({
    id,
    label: z.string(),
    entries: z.array(z.object({
      id,
      label: z.string(),
      granted: z.boolean(),
      objects: z.array(policyEntryObjectSchema),
    })),
  })),
});

/** Read fields in platform:PermissionPolicy/editForm, in addition to the retained object grant controls. */
export const policyConfigurationValuesSchema = z.object({
  fullData: z.boolean().optional(),
  allManagementOperations: z.boolean().optional(),
  managementOperations: managementOperationsSchema.optional(),
  managementOperationCatalog: managementOperationCatalogSchema.optional(),
  objectCatalog: policyObjectCatalogSchema.optional(),
  entryTree: policyEntryTreeSchema.optional(),
  wildcardObjectGrants: z.array(wildcardObjectGrantSchema).optional(),
});

export type ManagementOperationCatalog = z.infer<typeof managementOperationCatalogSchema>;
export type PolicyObjectCatalog = z.infer<typeof policyObjectCatalogSchema>;
export type PolicyEntryTree = z.infer<typeof policyEntryTreeSchema>;
export type PolicyConfigurationValues = z.infer<typeof policyConfigurationValuesSchema>;
