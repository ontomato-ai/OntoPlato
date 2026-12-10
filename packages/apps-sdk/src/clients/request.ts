import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader, type AppExecutionContext } from "@ontomato/contracts/execution-context";
import type { AppHostCredential } from "@ontomato/contracts/app-host";

/** The host's credential; its shape is the app host contract's, which apps outside our build also receive. */
export type ManagerCredential = AppHostCredential;

export type ManagerRequestTextKey =
  | "staleResponseDropped"
  | "credentialMissing"
  | "requestFailedStatus"
  | "requestFailed"
  | "ovIncompleteResults";

export type ManagerTextParams = Record<string, string | number>;

/**
 * The two data defaults supplied statically by the host. They pre-fill edit forms or are submitted with save payloads,
 * so they are data, not UI text, and do not change with the UI locale or credential type. Each shell passes its own
 * values (open source: "No business description provided", "Unnamed asset").
 */
export interface ManagerDataFallbacks {
  /** Description used when an object type has no (empty) business description. */
  readonly noBusinessDescription: string;
  /** Name used when a smart asset's name is not a string. */
  readonly unnamedAsset: string;
}

export interface ManagerRequestContext<TKey extends string = ManagerRequestTextKey> {
  readonly transport?: (path: string, init: RequestInit, service: string) => Promise<Response>;
  /** Data engine proxy entry without a trailing slash; requests go to `${apiBase}/data-query/*`. */
  readonly apiBase: string;
  /** null means the host has cleared or not yet obtained a credential: no business request is sent and it is not treated as anonymous. */
  readonly credential: ManagerCredential | null;
  readonly executionContext?: AppExecutionContext;
  readonly locale: string;
  /** The request layer's own error texts in the current locale. */
  readonly text: (key: TKey, params?: ManagerTextParams) => string;
  readonly dataFallbacks: ManagerDataFallbacks;
}

/** 401 means authentication expired; the host decides how to handle it. */
export type ManagerAuthFailureStatus = 401;

function credentialIdentity(credential: ManagerCredential | null) {
  if (!credential) return null;
  switch (credential.type) {
    case "token":
      return `token:${credential.token}`;
    case "apiKey":
      return `apiKey:${credential.apiKey}`;
    case "anonymous":
      return "anonymous";
  }
}

/**
 * Host identity: API entry and credential (by value). A change means a different data source or user: the root component
 * rebuilds the workspace and the request layer drops stale responses. The locale is not part of the identity (as in the
 * original main system); it only sets Accept-Language on each request.
 */
export function hostSource(context: Pick<ManagerRequestContext, "apiBase" | "credential" | "executionContext">) {
  return JSON.stringify([context.apiBase, credentialIdentity(context.credential)]);
}

function credentialHeaders(credential: ManagerCredential): Record<string, string> {
  switch (credential.type) {
    case "token":
      return { tk: credential.token };
    case "apiKey":
      return { "x-api-key": credential.apiKey };
    case "anonymous":
      return {};
  }
}

export type ManagerRequest = ReturnType<typeof createManagerRequest>;

/**
 * Request layer to the platform API, one per Manager workspace instance or app page. Each request reads the current
 * context values. If apiBase or the credential changed by the time the response or its JSON arrives, the result is
 * dropped (AbortError) without notifying the host or delivering data; when only the locale changed, in-flight results
 * for the same identity are delivered and later requests carry the new locale. After dispose (workspace unmounted) no
 * request is sent, so stale follow-ups of confirmations or multi-step operations never go out with the new context.
 * Requests go to the data engine (`/data-query`) unless a call names another service prefix (`""` is the Node API).
 */
export function createManagerRequest(
  context: Omit<ManagerRequestContext<ManagerRequestTextKey>, "dataFallbacks">,
  onAuthFailure: (status: ManagerAuthFailureStatus) => void,
) {
  let disposed = false;
  const stale = () =>
    new DOMException(context.text("staleResponseDropped"), "AbortError");

  async function request(path: string, init: RequestInit = {}, service = "/data-query") {
    if (disposed) throw stale();
    const credential = context.credential;
    if (!credential) throw new Error(context.text("credentialMissing"));
    const source = hostSource(context);
    const assertCurrent = () => {
      if (disposed || hostSource(context) !== source) throw stale();
    };

    const execution = context.executionContext;
    const requestInit: RequestInit = {
      ...init,
      headers: {
        ...(init.headers as Record<string, string> | undefined),
        ...(init.method === "POST" && !(init.body instanceof FormData) ? { "Content-Type": "application/json" } : {}),
        "Accept-Language": context.locale,
        "X-Requested-With": "XMLHttpRequest",
        ...credentialHeaders(credential),
        ...(execution?.kind === "preview" ? { [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader } : {}),
      },
    };
    const response = context.transport
      ? await context.transport(path, requestInit, service)
      : await fetch(`${context.apiBase}${service}${path}`, requestInit);
    assertCurrent();
    if (response.status === 401) onAuthFailure(response.status);
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      assertCurrent();
      // The refusal also carries the HTTP status and the owner's parsed body (`status`, `payload`, as the workbench's
      // request layer throws them), so a client that reads its owner's error contract can tell one refusal from another.
      throw Object.assign(new Error(body?.error?.message || body?.message ||
        context.text("requestFailedStatus", { status: response.status })),
        { code: body?.error?.code ?? body?.code, status: response.status, payload: body });
    }
    return response;
  }

  async function send(path: string, init: RequestInit, service = "/data-query") {
    const source = hostSource(context);
    const json = await (await request(path, init, service)).json();
    if (disposed || hostSource(context) !== source) throw stale();
    if (json?.success === false) {
      throw Object.assign(new Error(json.message || json.error || context.text("requestFailed")), { code: json.code });
    }
    return json;
  }

  const post = (path: string, body: Record<string, unknown>) =>
    send(path, { method: "POST", body: JSON.stringify(body) });

  return {
    request,
    send,
    post,
    text: context.text,
    dispose: () => {
      disposed = true;
    },
  };
}
