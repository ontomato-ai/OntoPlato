/**
 * Assembly prerequisites of the shared tests: install workbench content and the single product language before
 * module-level code reads them at call time. Tests that need other static content override it in their own file.
 */
import { installWorkbenchI18n } from "../i18n";
import { installWorkbenchContent, type WorkbenchContent } from "../content";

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


installWorkbenchContent(testWorkbenchContent);
if (typeof window !== "undefined") installWorkbenchI18n();
