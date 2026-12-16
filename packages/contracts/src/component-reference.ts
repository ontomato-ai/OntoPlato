import { z } from "zod";
import { componentIdSchema, DOMAIN_COMPONENT_PREFIX, isDomainComponentId } from "./product-record-id";

export const componentPackageNameSchema = z.string().regex(
  /^(?:@[a-z0-9][a-z0-9._-]*\/)?[a-z0-9][a-z0-9._-]*$/u,
  "Expected a package name or a scoped package name",
).refine(name => name + ":" !== DOMAIN_COMPONENT_PREFIX, "This package name is reserved for domain components");

const domainPackagePrefix = "domain-package:";
const sdkPackage = "@ontomato/sdk";

export type ComponentPackageScope = "platform" | "domain";

/** Package references are used in application delivery lists, separately from component IDs. */
export function componentPackageRef(scope: ComponentPackageScope, name: string): string {
  return scope === "domain" ? domainPackagePrefix + name : name;
}

export function parseComponentPackageRef(ref: string): { scope: ComponentPackageScope; name: string } {
  return ref.startsWith(domainPackagePrefix)
    ? { scope: "domain", name: ref.slice(domainPackagePrefix.length) }
    : { scope: "platform", name: ref };
}

export const componentPackageRefSchema = z.string().refine(
  ref => componentPackageNameSchema.safeParse(parseComponentPackageRef(ref).name).success,
  "Expected a platform or domain package reference",
);

/** Package authors always publish the local two-part ID, regardless of where the archive is installed. */
export function packageComponentId(scope: ComponentPackageScope, declarationId: string): string {
  return componentPackageRef(scope, declarationId);
}

export function parseComponentReference(componentId: string) {
  if (isDomainComponentId(componentId)) return { source: "domain-component", componentId } as const;

  // Split the member first: "domain-package:Pie" still identifies the platform package named "domain-package".
  const separator = componentId.lastIndexOf(":");
  const packageRef = componentId.slice(0, separator);
  const memberName = componentId.slice(separator + 1);
  const { scope, name } = parseComponentPackageRef(packageRef);
  if (scope === "platform" && name === sdkPackage) {
    return { source: "sdk", componentId, memberName } as const;
  }
  return {
    source: scope === "domain" ? "domain-package" : "platform-package",
    componentId, packageRef, packageName: name, memberName, declarationId: name + ":" + memberName,
  } as const;
}

export type ComponentReference = ReturnType<typeof parseComponentReference>;

export function isDomainOwnedComponent(id: string): boolean {
  const { source } = parseComponentReference(id);
  return source === "domain-component" || source === "domain-package";
}

export const domainPackageComponentIdSchema = z.string().max(200).refine(id => {
  const ref = parseComponentReference(id);
  return ref.source === "domain-package" && componentPackageNameSchema.safeParse(ref.packageName).success
    && componentIdSchema.safeParse(ref.declarationId).success;
}, "Expected a domain package component ID");

/** An installed reference may be domain-qualified. An archive declaration may not. */
export const componentReferenceIdSchema = z.union([componentIdSchema, domainPackageComponentIdSchema]);
