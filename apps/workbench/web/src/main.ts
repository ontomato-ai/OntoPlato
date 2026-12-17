import { APPLICATION_SHARE_DOCUMENT } from "@ontomato/contracts/application-share-links";

const normalizedPath = window.location.pathname.replace(/\/+$/u, "");
if (normalizedPath === APPLICATION_SHARE_DOCUMENT || normalizedPath.endsWith(APPLICATION_SHARE_DOCUMENT)) {
  void import("./share").then(({ startShare }) => startShare());
} else {
  void import("./platform").then(({ startPlatform }) => startPlatform());
}
