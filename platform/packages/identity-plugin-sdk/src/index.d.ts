import type { IncomingMessage, Server, ServerResponse } from "node:http";

export type Capability = "password" | "redirect" | "directory";
export type BuiltinIconName = "shield" | "key" | "building" | "globe" | "lock" | "users";

export type PluginIcon =
  | { type: "builtin"; name: BuiltinIconName }
  | { type: "dataUrl"; dataUrl: string };

export type LocalizedText = Record<string, string>;

export interface VerifiedExternalIdentity {
  loginCode: string;
  userName?: string | null;
  email?: string | null;
  mobileNumber?: string | null;
  imsAddress?: string | null;
  notes?: string | null;
}

export interface PasswordAuthRequest {
  requestId: string;
  username: string;
  password: string;
  clientContext: { ip?: string; userAgent?: string; locale?: string };
}

export interface PasswordAuthResponse {
  authenticated: boolean;
  identity?: VerifiedExternalIdentity;
  errorCode?: "INVALID_CREDENTIALS" | "ACCOUNT_DISABLED" | "ACCOUNT_LOCKED" | "PASSWORD_EXPIRED";
  message?: string;
}

export interface DirectoryManagedScope {
  rootOrgPaths: string[][];
  managedAttributeKeys?: string[];
  absencePolicy?: "ignore" | "revoke_domain";
}

export interface DirectorySnapshotMember {
  loginCode: string;
  profile?: Omit<VerifiedExternalIdentity, "loginCode">;
  orgPaths?: string[][] | null;
  attributes?: Record<string, string[]>;
}

export interface DomainDirectorySnapshot {
  domainId: string;
  managedScope: DirectoryManagedScope;
  organizations?: Array<{ path: string[] }>;
  members?: DirectorySnapshotMember[];
  skipped?: Array<{ who: string; reason: string }>;
}

export interface GlobalDeparture {
  matchBy?: "loginCode" | "userName";
  loginCode?: string;
  userName?: string;
}

export interface DirectorySnapshotRequest {
  requestId: string;
  targetDomainIds: string[];
}

export interface DirectorySnapshotResult {
  snapshotId?: string;
  generatedAt?: string;
  domains: DomainDirectorySnapshot[];
  globalDepartures?: GlobalDeparture[];
  skipped?: Array<{ who: string; reason: string }>;
}

export interface AssertionResult {
  ok: boolean;
  status: number;
  ticket?: string;
  callbackUrl?: string;
  expiresInSeconds?: number;
  error?: { code: string; message: string; retryable?: boolean };
  errorCallbackUrl?: string | null;
}

export interface RedirectContext {
  req: IncomingMessage;
  res: ServerResponse;
  method: string;
  path: string;
  url: URL;
  query: URLSearchParams;
  cookies: Record<string, string>;
  publicPrefix: string;
  publicOrigin: string;
  publicUrl(relativePath?: string): string;
  safeRedirectParam(paramName?: string): string | null;
  setCookie(
    name: string,
    value: string,
    opts?: { path?: string; httpOnly?: boolean; sameSite?: "Lax" | "Strict" | "None" | false; maxAgeSeconds?: number; secure?: boolean }
  ): void;
  clearCookie(name: string): void;
  redirect(location: string, status?: number): void;
  html(status: number, htmlBody: string): void;
  assertIdentity(params: {
    identity: VerifiedExternalIdentity;
    domainHint?: string | null;
    redirect?: string | null;
    requestId?: string;
  }): Promise<AssertionResult>;
}

export interface IdentityPluginSpec {
  id: string;
  pluginVersion?: string;
  displayName: LocalizedText;
  icon?: PluginIcon;
  redirect?: {
    entryPath: string;
    buttonLabel: LocalizedText;
    supportsRedirectParam?: boolean;
  };
  directory?: {
    description?: LocalizedText;
  };
  authenticatePassword?: (req: PasswordAuthRequest) => Promise<PasswordAuthResponse> | PasswordAuthResponse;
  handleRedirect?: (ctx: RedirectContext) => Promise<void> | void;
  fetchDirectorySnapshot?: (req: DirectorySnapshotRequest) => Promise<DirectorySnapshotResult> | DirectorySnapshotResult;
}

export interface DefinedIdentityPlugin {
  readonly id: string;
  readonly manifest: Record<string, unknown>;
  readonly authenticatePassword: IdentityPluginSpec["authenticatePassword"] | null;
  readonly handleRedirect: IdentityPluginSpec["handleRedirect"] | null;
  readonly fetchDirectorySnapshot: IdentityPluginSpec["fetchDirectorySnapshot"] | null;
}

export interface ServerOptions {
  pluginId?: string;
  sharedSecret?: string;
  platformInternalUrl?: string;
  host?: string;
  port?: number;
  maxBodyBytes?: number;
  assertionTimeoutMs?: number;
  installSignalHandlers?: boolean;
  fetchImpl?: typeof fetch;
  nowMs?: () => number;
  logger?: Pick<Console, "info" | "warn" | "error">;
}

export class PluginContractError extends Error {
  readonly httpStatus: number;
  readonly code: string;
  readonly retryable: boolean;
  readonly details?: unknown;
  constructor(httpStatus: number, code: string, message: string, retryable?: boolean, details?: unknown);
}

export const CONTRACT_VERSION: "v1";
export const EMPTY_BODY_SHA256: string;

export function defineIdentityPlugin(spec: IdentityPluginSpec): DefinedIdentityPlugin;
export function createIdentityPluginServer(plugin: DefinedIdentityPlugin, options?: ServerOptions): Server;
export function startIdentityPluginServer(
  plugin: DefinedIdentityPlugin,
  options?: ServerOptions
): Promise<{ server: Server; host: string; port: number }>;

export function signHeaders(params: {
  pluginId: string;
  sharedSecret: string;
  method: string;
  pathAndQuery: string;
  rawBody?: Buffer | string;
  nowEpochSeconds?: number;
  nonce?: string;
}): Record<string, string>;

export function isSafeRelativeRedirect(value: unknown): value is string;
export function isValidEntryPath(entryPath: unknown): entryPath is string;
export function isPathUnderAnyRoot(path: string[], rootOrgPaths: string[][]): boolean;

export function runPluginContractCheck(options: {
  url: string;
  pluginId: string;
  sharedSecret: string;
  username?: string;
  password?: string;
  badPassword?: string;
  domainIds?: string[];
  fetchImpl?: typeof fetch;
}): Promise<{ ok: boolean; checks: Array<{ name: string; ok: boolean; detail: string }>; manifest?: Record<string, unknown> }>;
