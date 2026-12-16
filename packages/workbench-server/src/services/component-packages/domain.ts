import { HttpError } from "../../utils/errors";
import { packageComponentId } from "@ontomato/contracts/component-reference";
import type { DomainPackageRelease } from "@ontomato/contracts/component-packages";
import {
  domainPackageSummarySchema,
  type DomainPackageInstallRequest,
} from "@ontomato/contracts/domain-component-packages";
import {
  JAVA_COMPONENT_PACKAGE_PATHS as paths, javaPackagePrepareResponseSchema, type JavaPackageSaveMetadata,
} from "@ontomato/contracts/java-component-packages";
import type { FirstPublicationAccess } from "@ontomato/contracts/object-publication";
import { parseProductStorageConflict, postStorage } from "../../infrastructure/product-storage-client";
import { inspectComponentPackage } from "./release";
import { requireCompatibleComponentPackage, type CheckComponentPackageUpgrade } from "./store";
import { checkComponentPackageUpgrade } from "./upgrade";

type DomainActor = Parameters<CheckComponentPackageUpgrade>[2] & { domainId: string; diagnosticsScope: "domain" };

export function retainReferenceDetails(error: unknown): never {
  const conflict = parseProductStorageConflict(error);
  if (conflict?.kind === "OBJECT_IN_USE") {
    throw new HttpError(409, conflict.error.message, conflict.kind, { usedBy: conflict.error.usedBy });
  }
  throw error;
}

export async function prepareDomainPackage(
  actor: DomainActor, name: string, operation: "install" | "delete", publicationAccess?: FirstPublicationAccess,
) {
  const result = await postStorage("package-prepare", paths.prepare, {
    domainId: actor.domainId, name, operation, publicationAccess,
  }, actor.credentials);
  return javaPackagePrepareResponseSchema.parse(result).current;
}

export async function installDomainPackage(actor: DomainActor, request: DomainPackageInstallRequest) {
  const { release, files, memberFiles } = await inspectComponentPackage(request);
  const { artifactRoot: _platformRoot, ...candidate } = release;
  const current = await prepareDomainPackage(actor, candidate.name, "install", request.publicationAccess);
  await requireCompatibleComponentPackage(current, candidate, actor, checkComponentPackageUpgrade);
  if (request.mode === "inspect") return domainPackageSummary(candidate);

  const metadata: JavaPackageSaveMetadata = {
    domainId: actor.domainId,
    expectedDigest: current?.digest ?? null,
    release: candidate,
    memberFiles: Object.fromEntries(Object.entries(memberFiles).map(([id, paths]) => [packageComponentId("domain", id), paths])),
    publicationAccess: request.publicationAccess,
  };
  const form = new FormData();
  form.set("metadata", new Blob([JSON.stringify(metadata)], { type: "application/json" }), "metadata.json");
  for (const [path, bytes] of files) {
    form.append("files", new Blob([Buffer.from(bytes)]), path);
  }
  const result = await postStorage("package-save", paths.save, form, actor.credentials).catch(retainReferenceDetails);
  return domainPackageSummarySchema.parse(result);
}

export function domainPackageSummary({ name, version, digest, components }: DomainPackageRelease) {
  return { name, version, digest, componentIds: components.map(item => packageComponentId("domain", item.componentId)) };
}

export async function deleteDomainPackage(actor: DomainActor, name: string) {
  const current = await prepareDomainPackage(actor, name, "delete");
  await requireCompatibleComponentPackage(current, null, actor, checkComponentPackageUpgrade);
  await postStorage("package-delete", paths.delete, {
    domainId: actor.domainId, name, expectedDigest: current!.digest,
  }, actor.credentials).catch(retainReferenceDetails);
}
