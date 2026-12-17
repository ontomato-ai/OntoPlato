import { workbenchAuth } from "@ontomato/platform-core/utils/auth";
import { optionalPanelRuntimeHost } from "../host-ports";

/** Captures the active reader's credential, user and domain for authorization-scoped client caches. */
export function currentAuthScopeKey(): string {
  const customScope = optionalPanelRuntimeHost()?.authScopeKey?.();
  if (customScope !== undefined) return customScope;
  const user = workbenchAuth.getUserInfo();
  return JSON.stringify([
    workbenchAuth.getToken() ?? "",
    workbenchAuth.getApiKey() ?? "",
    user?.userId ?? "",
    user?.loginCode ?? "",
    user?.domainId ?? "",
  ]);
}
