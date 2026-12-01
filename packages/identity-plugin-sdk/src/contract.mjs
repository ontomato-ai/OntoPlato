export const PLUGIN_ID_REGEX = /^[a-z0-9][a-z0-9-]{0,31}$/;
export const BUILTIN_ICONS = new Set(["shield", "key", "building", "globe", "lock", "users"]);
export const DATA_URL_ICON_REGEX = /^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/;
export const MAX_ICON_DATA_URL_BYTES = 32 * 1024;
export const MAX_REDIRECT_PATH_LENGTH = 2048;
export const ALLOWED_CAPABILITIES = new Set(["password", "redirect", "directory"]);
export const ALLOWED_ABSENCE_POLICIES = new Set(["ignore", "revoke_domain"]);

export class PluginContractError extends Error {
  constructor(httpStatus, code, message, retryable = false, details = undefined) {
    super(message);
    this.name = "PluginContractError";
    this.httpStatus = httpStatus;
    this.code = code;
    this.retryable = Boolean(retryable);
    this.details = details;
  }
}

export function toErrorPayload(err) {
  if (err instanceof PluginContractError) {
    const error = {
      code: err.code,
      message: err.message,
      retryable: err.retryable,
    };
    if (err.details !== undefined) {
      error.details = err.details;
    }
    return {
      status: err.httpStatus,
      body: { contractVersion: "v1", error },
    };
  }
  return {
    status: 500,
    body: {
      contractVersion: "v1",
      error: {
        code: "INTERNAL_ERROR",
        message: err instanceof Error ? err.message : "Unexpected plugin error",
        retryable: false,
      },
    },
  };
}

export function isSafeRelativeRedirect(value) {
  if (typeof value !== "string" || value.length === 0 || value.length > MAX_REDIRECT_PATH_LENGTH) {
    return false;
  }
  if (!value.startsWith("/") || value.startsWith("//") || value.includes("\\")) {
    return false;
  }
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) return false;
  }
  return true;
}

export function isValidEntryPath(entryPath) {
  if (
    typeof entryPath !== "string" ||
    !entryPath.startsWith("/") ||
    entryPath.includes("//") ||
    entryPath.includes("?") ||
    entryPath.includes("#") ||
    entryPath.includes("\\")
  ) {
    return false;
  }
  for (let i = 0; i < entryPath.length; i += 1) {
    const code = entryPath.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) return false;
  }
  for (const seg of entryPath.split("/")) {
    if (seg === "." || seg === "..") return false;
  }
  return true;
}

export function isPathUnderAnyRoot(path, rootOrgPaths) {
  if (!Array.isArray(path) || path.length === 0 || !Array.isArray(rootOrgPaths) || rootOrgPaths.length === 0) {
    return false;
  }
  for (const root of rootOrgPaths) {
    if (!Array.isArray(root)) continue;
    if (root.length === 0) return true;
    if (path.length >= root.length && root.every((seg, idx) => path[idx] === seg)) {
      return true;
    }
  }
  return false;
}

export function validateLocalizedMap(map, fieldName, required = true) {
  if (map == null) {
    if (required) throw new Error(`${fieldName} is required`);
    return {};
  }
  if (typeof map !== "object" || Array.isArray(map)) {
    throw new Error(`${fieldName} must be an object mapping locale to text`);
  }
  const cleaned = {};
  for (const [k, v] of Object.entries(map)) {
    if (typeof v === "string" && v.trim()) {
      cleaned[k] = v.trim();
    }
  }
  if (required && Object.keys(cleaned).length === 0) {
    throw new Error(`${fieldName} must contain at least one non-blank translation`);
  }
  return cleaned;
}

export function validateIcon(icon) {
  if (icon == null) {
    return { type: "builtin", name: "shield" };
  }
  if (typeof icon !== "object" || Array.isArray(icon)) {
    throw new Error("manifest.icon must be an object");
  }
  if (icon.type === "builtin") {
    if (!BUILTIN_ICONS.has(icon.name)) {
      throw new Error(`Unsupported builtin icon: ${icon.name}`);
    }
    return { type: "builtin", name: icon.name };
  }
  if (icon.type === "dataUrl") {
    if (
      typeof icon.dataUrl !== "string" ||
      Buffer.byteLength(icon.dataUrl, "utf8") > MAX_ICON_DATA_URL_BYTES ||
      !DATA_URL_ICON_REGEX.test(icon.dataUrl)
    ) {
      throw new Error("Invalid icon dataUrl (only png/jpeg/webp base64 <= 32KB allowed)");
    }
    return { type: "dataUrl", dataUrl: icon.dataUrl };
  }
  throw new Error(`Unsupported icon type: ${icon.type}`);
}

export function validateManifest(manifest, expectedPluginId) {
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new Error("Manifest must be a JSON object");
  }
  if (manifest.contractVersion !== "v1") {
    throw new Error(`Unsupported manifest.contractVersion: ${manifest.contractVersion}`);
  }
  if (typeof manifest.id !== "string" || !PLUGIN_ID_REGEX.test(manifest.id)) {
    throw new Error(`Invalid manifest.id: ${manifest.id}`);
  }
  if (expectedPluginId && manifest.id !== expectedPluginId) {
    throw new Error(`Manifest id [${manifest.id}] does not match expected [${expectedPluginId}]`);
  }
  validateLocalizedMap(manifest.displayName, "manifest.displayName", true);
  validateIcon(manifest.icon);
  if (!Array.isArray(manifest.capabilities) || manifest.capabilities.length === 0) {
    throw new Error("manifest.capabilities must be a non-empty array");
  }
  for (const cap of manifest.capabilities) {
    if (!ALLOWED_CAPABILITIES.has(cap)) {
      throw new Error(`Unsupported capability: ${cap}`);
    }
  }
  if (manifest.capabilities.includes("redirect")) {
    if (!manifest.redirect || typeof manifest.redirect !== "object") {
      throw new Error("redirect capability requires manifest.redirect");
    }
    if (!isValidEntryPath(manifest.redirect.entryPath)) {
      throw new Error(`Invalid manifest.redirect.entryPath: ${manifest.redirect.entryPath}`);
    }
    validateLocalizedMap(manifest.redirect.buttonLabel, "manifest.redirect.buttonLabel", true);
  }
  if (manifest.directory && typeof manifest.directory === "object" && "supportsPreview" in manifest.directory) {
    throw new Error("manifest.directory must not declare supportsPreview in v1");
  }
}

export function validateDirectorySnapshot(snapshot, allowedDomainIds = null) {
  if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)) {
    throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "Directory snapshot must be an object");
  }
  if (snapshot.contractVersion !== "v1") {
    throw new PluginContractError(422, "CONTRACT_INCOMPATIBLE", "Snapshot contractVersion must be v1");
  }
  if (!Array.isArray(snapshot.domains)) {
    throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "Snapshot domains must be an array");
  }
  const allowedSet = allowedDomainIds ? new Set(allowedDomainIds) : null;
  const seenDomains = new Set();

  for (const dom of snapshot.domains) {
    if (!dom || typeof dom !== "object") {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "Snapshot domain item must be an object");
    }
    if (typeof dom.domainId !== "string" || !dom.domainId.trim()) {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "Snapshot domain is missing domainId");
    }
    if (allowedSet && allowedSet.size > 0 && !allowedSet.has(dom.domainId)) {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `domainId [${dom.domainId}] outside targetDomainIds`);
    }
    if (seenDomains.has(dom.domainId)) {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Duplicate domainId [${dom.domainId}]`);
    }
    seenDomains.add(dom.domainId);

    const scope = dom.managedScope;
    if (!scope || typeof scope !== "object" || !Array.isArray(scope.rootOrgPaths) || scope.rootOrgPaths.length === 0) {
      throw new PluginContractError(
        422,
        "SOURCE_VALIDATION_FAILED",
        `Domain [${dom.domainId}] managedScope.rootOrgPaths must be a non-empty array`
      );
    }
    for (const root of scope.rootOrgPaths) {
      if (!Array.isArray(root) || root.some((s) => typeof s !== "string" || !s.trim())) {
        throw new PluginContractError(
          422,
          "SOURCE_VALIDATION_FAILED",
          `Domain [${dom.domainId}] managedScope.rootOrgPaths entries must be non-blank string arrays`
        );
      }
    }
    const absencePolicy = scope.absencePolicy ?? "ignore";
    if (!ALLOWED_ABSENCE_POLICIES.has(absencePolicy)) {
      throw new PluginContractError(
        422,
        "SOURCE_VALIDATION_FAILED",
        `Domain [${dom.domainId}] unsupported absencePolicy: ${absencePolicy}`
      );
    }
    const managedKeys = new Set(Array.isArray(scope.managedAttributeKeys) ? scope.managedAttributeKeys : []);

    for (const org of dom.organizations ?? []) {
      if (!org || !Array.isArray(org.path) || org.path.length === 0 || org.path.some((s) => typeof s !== "string" || !s.trim())) {
        throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Domain [${dom.domainId}] has invalid organization path`);
      }
      if (!isPathUnderAnyRoot(org.path, scope.rootOrgPaths)) {
        throw new PluginContractError(
          422,
          "SOURCE_VALIDATION_FAILED",
          `Domain [${dom.domainId}] organization path [${org.path.join("/")}] outside rootOrgPaths`
        );
      }
    }

    const seenLoginCodes = new Set();
    for (const member of dom.members ?? []) {
      if (!member || typeof member.loginCode !== "string" || !member.loginCode.trim()) {
        throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Domain [${dom.domainId}] member missing loginCode`);
      }
      if (seenLoginCodes.has(member.loginCode.trim())) {
        throw new PluginContractError(
          422,
          "SOURCE_VALIDATION_FAILED",
          `Domain [${dom.domainId}] duplicate member loginCode [${member.loginCode}]`
        );
      }
      seenLoginCodes.add(member.loginCode.trim());
      if (member.orgPaths != null) {
        if (!Array.isArray(member.orgPaths)) {
          throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Member [${member.loginCode}] orgPaths must be an array`);
        }
        for (const p of member.orgPaths) {
          if (!Array.isArray(p) || p.length === 0 || p.some((s) => typeof s !== "string" || !s.trim())) {
            throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Member [${member.loginCode}] has invalid orgPath`);
          }
          if (!isPathUnderAnyRoot(p, scope.rootOrgPaths)) {
            throw new PluginContractError(
              422,
              "SOURCE_VALIDATION_FAILED",
              `Member [${member.loginCode}] orgPath [${p.join("/")}] outside rootOrgPaths`
            );
          }
        }
      }
      if (member.attributes != null) {
        if (typeof member.attributes !== "object" || Array.isArray(member.attributes)) {
          throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Member [${member.loginCode}] attributes must be an object`);
        }
        for (const [k, vals] of Object.entries(member.attributes)) {
          if (!managedKeys.has(k)) {
            throw new PluginContractError(
              422,
              "SOURCE_VALIDATION_FAILED",
              `Member [${member.loginCode}] attribute [${k}] is not declared in managedAttributeKeys`
            );
          }
          if (vals != null && (!Array.isArray(vals) || vals.some((v) => typeof v !== "string"))) {
            throw new PluginContractError(
              422,
              "SOURCE_VALIDATION_FAILED",
              `Member [${member.loginCode}] attribute [${k}] values must be string arrays`
            );
          }
        }
      }
    }
  }

  for (const dep of snapshot.globalDepartures ?? []) {
    if (!dep || typeof dep !== "object") {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "globalDepartures entry must be an object");
    }
    const matchBy = dep.matchBy ?? "loginCode";
    if (matchBy === "loginCode" && (typeof dep.loginCode !== "string" || !dep.loginCode.trim())) {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "globalDepartures matchBy=loginCode requires loginCode");
    } else if (matchBy === "userName" && (typeof dep.userName !== "string" || !dep.userName.trim())) {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", "globalDepartures matchBy=userName requires userName");
    } else if (matchBy !== "loginCode" && matchBy !== "userName") {
      throw new PluginContractError(422, "SOURCE_VALIDATION_FAILED", `Unsupported globalDepartures matchBy: ${matchBy}`);
    }
  }
}
