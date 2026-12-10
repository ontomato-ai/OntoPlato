import {
  getApiKey,
  getToken,
  getUserInfo,
} from "@ontomato/platform-auth";
import { platformAuth } from "../features/auth/platform";
import { workbenchI18n } from "../i18n";

const t = (key: string) => workbenchI18n().global.t(key);

/**
 * Workbench authentication behavior over the platform identity store: 401 takes the platform authentication
 * expired exit only when the credential captured for the request is still current; a late response for a replaced
 * credential never clears the new sign-in. Both cases surface as an expired-session error to the caller.
 */
export const workbenchAuth = {
  getToken,
  getApiKey,
  getUserInfo,
  verifySessionOnce: () => platformAuth().verifySessionOnce(),
  handleAuthExpired: () => void platformAuth().expire(),
  responseStatusError(status: number, credential: string | null): Error | null {
    if (status === 401) {
      platformAuth().expire(credential);
      return new Error(t("user.sessionExpired"));
    }
    return null;
  },
};
