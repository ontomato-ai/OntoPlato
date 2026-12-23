import "../register-runtime";
// The platform primitives: the shell's context and the data clients.
import "../styles.css";

export { createAppContext, connectAppContext } from "../hosted-context";
export type { AppContext } from "../context";
export type { ActionExecution, ActionsClient, MetricViewRead, MetricViewsClient } from "../clients";
export type { ActionFormRequest } from "@ontomato/contracts/action-forms";
export type { AppHostTheme, AppHostUser, AppPageContext, AppPageSelection } from "@ontomato/contracts/app-host";

export { createKnowledgeClient } from "../knowledge";
export { useApplicationFiles } from "@ontomato/panel-runtime/core/application-files";
export type { ApplicationFilesClient, ApplicationFileMetadata, ApplicationFileSource, ApplicationFileWriteOptions, ApplicationResourceAccess } from "@ontomato/contracts/application-files";
export { useAgentSessionState } from "@ontomato/panel-runtime/core/agent-session-state";
export type { AgentSessionState, AgentSessionStateClient } from "@ontomato/contracts/agent-session-state";
export type { KnowledgeAnswer, KnowledgeAnswerRequest, KnowledgeCitation, KnowledgeSearchRequest } from "@ontomato/contracts/episteme";
