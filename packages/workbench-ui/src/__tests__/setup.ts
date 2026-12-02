/**
 * Assembly prerequisites of the shared tests: like the open-source entry startWorkbenchWeb, install the auth host, error
 * punctuation, workbench content, brand source and language first so module-level code can read them at call time. Uses the
 * open-source app values (anonymous host, the real en messages, open-source workbench content); tests that need other
 * values override the relevant item in their own file.
 */
import en from "element-plus/es/locale/lang/en";
import publicEn from "../locales/en";
import { installWorkbenchI18n } from "../i18n";
import { installAuthHost } from "../utils/auth";
import { installErrorPunctuation } from "../utils/error-punctuation";
import { installWorkbenchContent, type WorkbenchContent } from "../content";
import { installWorkbenchBrand } from "../brand";
import { ossBrand } from "@ontomato/design-tokens/oss";
import type { WorkbenchAuthHost } from "../utils/auth";

const testAuthHost: WorkbenchAuthHost = {
  getToken: () => null,
  getApiKey: () => null,
  responseStatusError: () => null,
  getUserInfo: () => null,
  verifySessionOnce: () => Promise.resolve("valid"),
  handleAuthExpired: () => {},
};

const testWorkbenchContent: WorkbenchContent = {
  analysisMcpServerName: "ontomato-analysis-agents",
  opsMcpServerName: "ontomato-ops-agent",
  observe: { appLogSource: "ontomato" },
  text: {
    createDashboardFailed: "Failed to create dashboard",
    unknownError: "Unknown error",
    feedback: { like: "Like", dislike: "Dislike" },
    businessConfigSeparator: ": ",
    feedbackRecords: {
      sourceQa: "Query",
      sourceAnalysisTask: "Analysis Task",
      time: "Time",
      source: "Source",
      rating: "Rating",
      user: "User",
      input: "Input",
      output: "Output",
      feedback: "Feedback",
      relatedId: "Related ID",
      actions: "Actions",
      details: "Details",
      detailTitle: "Feedback Details",
      searchPlaceholder: "Search user, input, output, or feedback",
      loadFailed: "Failed to load feedback records",
      exportEmpty: "No feedback records to export",
      exportSucceeded: "Feedback records exported successfully",
      exportFailed: "Failed to export feedback records",
    },
    observe: {
      welcomePrompts: {
        analyzeSystem: "Analyze system status",
        troubleshootConfig: "Troubleshoot configuration issues",
        checkLLM: "Check LLM connectivity",
        viewRecentErrors: "View recent errors",
      },
      cancelled: "Cancelled",
      fileLoadFailed: "Failed to load file content",
      largeFilePreview: (loadedSize) =>
        `File is large, only the beginning ${loadedSize} was loaded; search only covers the current preview. The full content can be viewed by downloading the artifact.`,
    },
  },
  dashboard: { loadingMask: "transparent" },
};

installAuthHost(testAuthHost);
installErrorPunctuation({ detailSeparator: ":", listSeparator: ";" });
installWorkbenchContent(testWorkbenchContent);
installWorkbenchBrand(ossBrand);
installWorkbenchI18n({
  supported: ["en"],
  defaultLocale: "en",
  initialLocale: "en",
  switchEnabled: false,
  save: null,
  messages: { en: publicEn },
  elementLocale: () => en,
});
