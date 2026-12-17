import { access, mkdir, mkdtemp, rename, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import {
  COMPONENT_PACKAGE_INCOMPATIBLE, componentPackageResponseSchema, componentPackageUpgradeErrorSchema,
  type ComponentPackageResponse, type ComponentPackageUpgradeError, type DomainPackageRelease,
} from "@ontomato/contracts/component-packages";
import {
  JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS as platformPaths,
  javaPlatformPackageGetResponseSchema, javaPlatformPackageListResponseSchema,
} from "@ontomato/contracts/java-component-packages";
import type { RequestIdentity } from "@ontomato/contracts/identity";
import { runtimeDataDir } from "../../content/layout";
import { parseProductStorageConflict, postStorage } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import { platformPackageArtifactRoot } from "./release";

export type ComponentPackageUpgradeChange = ComponentPackageUpgradeError["details"]["changes"][number];
export type CheckComponentPackageUpgrade = (
  previous: DomainPackageRelease,
  candidate: DomainPackageRelease | null,
  caller: RequestIdentity & { credentials: AssistantCredentials; diagnosticsScope?: "deployment" | "domain" },
) => Promise<readonly ComponentPackageUpgradeChange[]>;

export function packageRoot(name: string) {
  return runtimeDataDir("component-packages", encodeURIComponent(name));
}

export function componentPackageArtifactDirectory(name: string, digest: string) {
  return path.join(packageRoot(name), digest);
}

export function toPackageResponse(release: DomainPackageRelease): ComponentPackageResponse {
  return componentPackageResponseSchema.parse({
    ...release,
    artifactRoot: platformPackageArtifactRoot(release.name, release.digest),
  });
}

export function mapPlatformPackageError(error: unknown): never {
  const conflict = parseProductStorageConflict(error);
  if (conflict?.kind === "OBJECT_IN_USE") {
    throw new HttpError(409, conflict.error.message, conflict.kind, { usedBy: conflict.error.usedBy });
  }
  if (conflict?.kind === "REVISION_CONFLICT") {
    throw new HttpError(409, conflict.message, conflict.kind);
  }
  if (conflict?.kind === "OBJECT_NOT_FOUND") {
    throw new HttpError(404, conflict.message, "COMPONENT_PACKAGE_NOT_FOUND");
  }
  throw error;
}

export async function readComponentPackage(name: string): Promise<ComponentPackageResponse | null> {
  const raw = await postStorage("platform-package-get", platformPaths.get, { name });
  const { release } = javaPlatformPackageGetResponseSchema.parse(raw);
  return release ? toPackageResponse(release) : null;
}

export async function listComponentPackages(): Promise<ComponentPackageResponse[]> {
  const raw = await postStorage("platform-package-list", platformPaths.list, {});
  const { releases } = javaPlatformPackageListResponseSchema.parse(raw);
  return releases.map(toPackageResponse);
}

const activations = new Map<string, Promise<void>>();

export async function stageReleaseAssets(release: ComponentPackageResponse, files: ReadonlyMap<string, Uint8Array>): Promise<boolean> {
  const root = packageRoot(release.name);
  await mkdir(root, { recursive: true });
  const stage = await mkdtemp(path.join(root, ".stage-"));
  try {
    const assets = path.join(stage, "assets");
    for (const [name, bytes] of files) {
      const file = path.join(assets, name);
      await mkdir(path.dirname(file), { recursive: true });
      await writeFile(file, bytes, { flag: "wx" });
    }
    try {
      await rename(assets, componentPackageArtifactDirectory(release.name, release.digest));
      return true;
    } catch (error) {
      const { code } = error as { code?: string };
      if (code !== "EEXIST" && code !== "ENOTEMPTY") throw error;
      return false;
    }
  } finally {
    await rm(stage, { recursive: true, force: true });
  }
}

export async function requireCompatibleComponentPackage(
  previous: DomainPackageRelease | null, release: DomainPackageRelease | null,
  caller: Parameters<CheckComponentPackageUpgrade>[2], checkUpgrade?: CheckComponentPackageUpgrade,
) {
  if (!previous || previous.digest === release?.digest) return;
  if (!checkUpgrade)
    throw new HttpError(503, "Component package upgrade requires current usage of the installed declarations", "COMPONENT_PACKAGE_USAGE_UNAVAILABLE");
  const changes = await checkUpgrade(previous, release, caller);
  if (!changes.length) return;
  if (!release) throw new HttpError(409, "The package is still referenced", "OBJECT_IN_USE", {
    package: previous.name, scope: caller.diagnosticsScope ?? "domain", changes,
  });
  const rejected = componentPackageUpgradeErrorSchema.parse({
    success: false,
    error: {
      code: COMPONENT_PACKAGE_INCOMPATIBLE,
      message: caller.diagnosticsScope === "deployment"
        ? `Package '${release.name}' is incompatible with existing uses. This deployment-level check lists all affected projections and panels.`
        : `Package '${release.name}' is incompatible with existing uses`,
    },
    details: { package: previous.name, scope: caller.diagnosticsScope ?? "domain", changes },
  });
  throw new HttpError(409, rejected.error.message ?? rejected.error.code, rejected.error.code, rejected.details);
}

export async function changeInstalledPackage<T>(name: string, change: () => Promise<T>) {
  const previousActivation = activations.get(name) ?? Promise.resolve();
  let finish!: () => void;
  const done = new Promise<void>(resolve => { finish = resolve; });
  const tail = previousActivation.then(() => done);
  activations.set(name, tail);
  await previousActivation;
  try {
    return await change();
  } finally {
    finish();
    if (activations.get(name) === tail) activations.delete(name);
  }
}

export async function ensureReleaseAssets(release: ComponentPackageResponse, files: ReadonlyMap<string, Uint8Array>): Promise<void> {
  try {
    await access(componentPackageArtifactDirectory(release.name, release.digest));
  } catch (error) {
    if ((error as { code?: string }).code !== "ENOENT") throw error;
    await stageReleaseAssets(release, files);
  }
}

/** Check the installed version that this activation actually replaces. */
export async function installComponentPackage(
  release: ComponentPackageResponse, files: ReadonlyMap<string, Uint8Array>,
  caller: Parameters<CheckComponentPackageUpgrade>[2], checkUpgrade?: CheckComponentPackageUpgrade,
) {
  return changeInstalledPackage(release.name, async () => {
    const previous = await readComponentPackage(release.name);
    if (previous?.digest === release.digest) {
      await ensureReleaseAssets(release, files);
      return previous;
    }
    await requireCompatibleComponentPackage(previous, release, caller, checkUpgrade);
    const { artifactRoot: _artifactRoot, ...storedRelease } = release;
    const createdAssets = await stageReleaseAssets(release, files);
    try {
      const raw = await postStorage("platform-package-save", platformPaths.save, {
        expectedDigest: previous?.digest ?? null,
        release: storedRelease,
      }).catch(mapPlatformPackageError);
      const saved = javaPlatformPackageGetResponseSchema.parse(raw).release;
      return toPackageResponse(saved!);
    } catch (error) {
      if (createdAssets && error instanceof HttpError && error.status >= 400 && error.status < 500) {
        await rm(componentPackageArtifactDirectory(release.name, release.digest), { recursive: true, force: true });
      }
      throw error;
    }
  });
}

export async function uninstallComponentPackage(
  name: string, caller: Parameters<CheckComponentPackageUpgrade>[2], checkUpgrade?: CheckComponentPackageUpgrade,
) {
  return changeInstalledPackage(name, async () => {
    const previous = await readComponentPackage(name);
    if (!previous) throw new HttpError(404, "Component package is not installed", "COMPONENT_PACKAGE_NOT_FOUND");
    await requireCompatibleComponentPackage(previous, null, caller, checkUpgrade);
    await postStorage("platform-package-delete", platformPaths.delete, {
      name,
      expectedDigest: previous.digest,
    }).catch(mapPlatformPackageError);
    await rm(packageRoot(name), { recursive: true, force: true });
  });
}
