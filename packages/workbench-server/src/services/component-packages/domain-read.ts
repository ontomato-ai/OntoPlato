import { packageComponentId } from "@ontomato/contracts/component-reference";
import type { ComponentPackageComponent } from "@ontomato/contracts/component-packages";
import {
  domainPackageResolveResponseSchema, type DomainPackageAssetRequest, type DomainPackageResolveRequest,
} from "@ontomato/contracts/domain-component-packages";
import {
  JAVA_COMPONENT_PACKAGE_PATHS as paths, javaDomainPackageListResponseSchema,
} from "@ontomato/contracts/java-component-packages";
import { postStorage, postStorageAsset } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";

export async function listDomainComponentPackages(domainId: string, credentials: AssistantCredentials) {
  const result = await postStorage("package-list", paths.list, { domainId }, credentials);
  return javaDomainPackageListResponseSchema.parse(result).releases;
}

export async function resolveDomainPackages(
  domainId: string, credentials: AssistantCredentials, input: DomainPackageResolveRequest,
) {
  const result = await postStorage("package-resolve", paths.resolve, { ...input, domainId }, credentials);
  return domainPackageResolveResponseSchema.parse(result);
}

export async function readDomainPackageAsset(
  domainId: string, credentials: AssistantCredentials, input: DomainPackageAssetRequest,
) {
  const response = await postStorageAsset(paths.asset, { ...input, domainId }, credentials);
  return { mime: response.headers.get("content-type")!, bytes: Buffer.from(await response.arrayBuffer()) };
}

/** Key declarations by their installed IDs while leaving the archive IDs intact. */
export async function domainPackageMembers(
  domainId: string, credentials: AssistantCredentials, componentIds: string[],
) {
  const members = new Map<string, { declaration: ComponentPackageComponent; digest: string }>();
  for (let offset = 0; offset < componentIds.length; offset += 200) {
    const batch = { componentIds: componentIds.slice(offset, offset + 200) };
    const { packages } = await resolveDomainPackages(domainId, credentials, batch);
    for (const release of packages) {
      for (const declaration of release.components) {
        const id = packageComponentId("domain", declaration.componentId);
        members.set(id, { declaration, digest: release.digest });
      }
    }
  }
  return members;
}
