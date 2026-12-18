import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { APPLICATION_SHARE_HEADER } from "@ontomato/contracts/application-share-links";
import { EXECUTION_CONTEXT_HEADER, previewExecutionContextHeader } from "@ontomato/contracts/execution-context";
import { tForLocale } from "../i18n";
import { isQueryRuntimeGrant, type AssistantCredentials } from "../utils/assistant-credentials";
import { HttpError } from "../utils/errors";

function permitsInteractivePanelLogin(credentials: AssistantCredentials): boolean {
  return !credentials.apiKey && !credentials.executionKind && credentials.executionUserId === undefined
    && credentials.headers?.[AGENT_EXECUTION_HEADER] === undefined
    && credentials.headers?.["X-Ontomato-Retrieval-Caller-Id"] === undefined
    && credentials.headers?.[APPLICATION_SHARE_HEADER] === undefined
    && credentials.headers?.[EXECUTION_CONTEXT_HEADER] !== previewExecutionContextHeader;
}

export function isPersonalBoardLogin(credentials: AssistantCredentials): boolean {
  const token = credentials.token || credentials.headers?.tk;
  return credentials.interactiveLogin === true && permitsInteractivePanelLogin(credentials)
    && Boolean(token) && !isQueryRuntimeGrant(token);
}

export function requirePersonalBoardLogin(credentials: AssistantCredentials) {
  if (!isPersonalBoardLogin(credentials))
    throw new HttpError(403, tForLocale(credentials.locale, "personalBoard.interactiveRequired"),
      "PERSONAL_BOARD_INTERACTIVE_REQUIRED", undefined, { localized: true });
}

export function previewPanelCredentials(credentials: AssistantCredentials): AssistantCredentials {
  return { ...credentials, executionKind: "preview", interactiveLogin: false,
    headers: { ...credentials.headers, [EXECUTION_CONTEXT_HEADER]: previewExecutionContextHeader } };
}

export function verifiedPanelCredentials(
  credentials: AssistantCredentials, viewer?: { interactiveLogin?: boolean }, shared = false,
): AssistantCredentials {
  const interactiveLogin = !shared && permitsInteractivePanelLogin(credentials)
    && (viewer ? viewer.interactiveLogin === true : credentials.interactiveLogin === true);
  return { ...credentials, interactiveLogin };
}
