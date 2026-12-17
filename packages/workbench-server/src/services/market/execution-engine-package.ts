import { runtimeRelativePathSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES,
  ENGINE_PLUGIN_DECLARATION_PATH,
  ENGINE_PLUGIN_ENTRY_PATH,
  EXECUTION_ENGINE_ADAPTER_API_VERSION,
  executionEngineAdapterDeclarationSchema,
} from "@ontomato/contracts/execution-engine-plugins";
import type { MarketArchitecture } from "@ontomato/contracts/market";
import { MarketPackageError, type MarketPackage } from "./manifest";

/** Shared execution engine plugin SPI version sourced from `@ontomato/contracts/execution-engine-plugins`. */
export const EXECUTION_ENGINE_API_VERSION = EXECUTION_ENGINE_ADAPTER_API_VERSION;

const utf8Decoder = new TextDecoder("utf-8", { fatal: true });

export interface InspectedExecutionEnginePackage {
  engineId: string;
  displayName: string;
  apiVersion: number;
  declaredApiVersion: string;
  expectedApiVersion: number;
  apiCompatible: boolean;
  architectures?: readonly MarketArchitecture[];
  files: readonly string[];
}

export interface InspectExecutionEngineOptions {
  /** Whether to reject packages whose declared `apiVersion` differs from the expected version. Defaults to true. */
  checkApiCompatibility?: boolean;
  /** Optional target execution engine SPI version to compare against (defaults to current platform version). */
  expectedApiVersion?: number;
}

/**
 * Strictly static, read-only offline validation of an `execution-engine-adapter` market package.
 * Never imports or executes any file from the archive.
 */
export function inspectExecutionEnginePackage(
  pack: MarketPackage,
  options: InspectExecutionEngineOptions = {},
): InspectedExecutionEnginePackage {
  const { manifest, files } = pack;
  if (manifest.kind !== "execution-engine-adapter") {
    throw new MarketPackageError(`Expected an execution-engine-adapter package, got ${manifest.kind}`);
  }
  if (manifest.inputs.length > 0) {
    throw new MarketPackageError("Execution engine adapter packages cannot declare market inputs");
  }
  if (files.size === 0) {
    throw new MarketPackageError("Execution engine adapter package payload is empty");
  }

  const filePaths: string[] = [];
  for (const filePath of files.keys()) {
    if (!runtimeRelativePathSchema.safeParse(filePath).success) {
      throw new MarketPackageError(`Invalid file path in execution engine package: ${filePath}`);
    }
    const segments = filePath.split("/");
    if (segments.some(segment => segment.startsWith("._") || segment === "__MACOSX")) {
      throw new MarketPackageError(`AppleDouble metadata file is not allowed in execution engine package: ${filePath}`);
    }
    filePaths.push(filePath);
  }
  filePaths.sort((left, right) => left.localeCompare(right));

  const declarationBytes = files.get(ENGINE_PLUGIN_DECLARATION_PATH);
  if (!declarationBytes) {
    throw new MarketPackageError(`Missing required ${ENGINE_PLUGIN_DECLARATION_PATH} in execution engine package`);
  }
  const declarationSize = pack.fileSizes?.get(ENGINE_PLUGIN_DECLARATION_PATH) ?? declarationBytes.byteLength;
  if (declarationSize > ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES) {
    throw new MarketPackageError(
      `${ENGINE_PLUGIN_DECLARATION_PATH} exceeds the ${ENGINE_PLUGIN_ADAPTER_JSON_MAX_BYTES}-byte limit`,
    );
  }
  if (!files.has(ENGINE_PLUGIN_ENTRY_PATH)) {
    throw new MarketPackageError(`Missing required ${ENGINE_PLUGIN_ENTRY_PATH} in execution engine package`);
  }

  let rawDeclaration: unknown;
  try {
    rawDeclaration = JSON.parse(utf8Decoder.decode(declarationBytes));
  } catch (error) {
    throw new MarketPackageError(`Invalid UTF-8 JSON in ${ENGINE_PLUGIN_DECLARATION_PATH}`, { cause: error });
  }
  const parsed = executionEngineAdapterDeclarationSchema.safeParse(rawDeclaration);
  if (!parsed.success) {
    const detail = parsed.error.issues
      .map(issue => `${issue.path.join(".") || ENGINE_PLUGIN_DECLARATION_PATH}: ${issue.message}`)
      .join("; ");
    throw new MarketPackageError(detail);
  }
  const declaration = parsed.data;

  if (manifest.provides.length !== 1 || manifest.provides[0] !== declaration.engineId) {
    throw new MarketPackageError(
      `Manifest provides [${manifest.provides.join(", ")}] must strictly equal [${declaration.engineId}]`,
    );
  }

  const expectedApiVersion = options.expectedApiVersion ?? EXECUTION_ENGINE_API_VERSION;
  const apiCompatible = declaration.apiVersion === expectedApiVersion;
  if ((options.checkApiCompatibility ?? true) && !apiCompatible) {
    throw new MarketPackageError(
      `Incompatible execution engine API version: package declares ${declaration.apiVersion}, expected ${expectedApiVersion}`,
    );
  }

  return {
    engineId: declaration.engineId,
    displayName: declaration.displayName,
    apiVersion: declaration.apiVersion,
    declaredApiVersion: String(declaration.apiVersion),
    expectedApiVersion,
    apiCompatible,
    ...(declaration.architectures ? { architectures: declaration.architectures } : {}),
    files: filePaths,
  };
}
