import { apiPost } from "@ontomato/platform-core/utils/api";

export type LifecycleCommand = "PauseProject" | "ResumeProject" | "TerminateProject" | "CloseProject";
export type LifecycleIntent = "pause_project" | "resume_project" | "terminate_project" | "close_project";
export type LifecycleSection = "goals" | "plan" | "tasks" | "review" | "coordination" | "decisions";
export type LifecycleFinding = {
  kind: string;
  count: number;
  next: string;
  section?: LifecycleSection;
};
export type LifecyclePreview = {
  projectId: string;
  projectRevision: number;
  projectStatus: string;
  intent: LifecycleIntent;
  action: LifecycleCommand;
  generatedAt: string;
  state: "awaiting_confirmation" | "needs_input" | "invalid_state";
  ready: boolean;
  canConfirm: boolean;
  reasonRequired: boolean;
  reason: string | null;
  impact: {
    totalWork: number;
    completedWork: number;
    openWork: number;
    plannedWork: number;
    revokeAssignments: number;
    cancelWork: number;
    deliverables: number;
    decisions: number;
    activeExecutions: number;
    cancellableExecutions: number;
    unknownExecutions: number;
    openIssues: number;
    openEffectReviews: number;
    unsettledReservations: number;
    pendingCoordination: number;
    invalidAcceptances: number;
  };
  blockers: LifecycleFinding[];
  afterTermination: LifecycleFinding[];
  warnings: LifecycleFinding[];
  steps: Array<{ key: string; action: LifecycleCommand; state: string }>;
};

export const lifecycleCommands: LifecycleCommand[] = [
  "PauseProject",
  "ResumeProject",
  "TerminateProject",
  "CloseProject",
];

export function isLifecycleCommand(command: string): command is LifecycleCommand {
  return lifecycleCommands.includes(command as LifecycleCommand);
}

export function lifecycleIntent(command: LifecycleCommand): LifecycleIntent {
  return {
    PauseProject: "pause_project",
    ResumeProject: "resume_project",
    TerminateProject: "terminate_project",
    CloseProject: "close_project",
  }[command] as LifecycleIntent;
}

export async function lifecyclePreview(
  projectId: string,
  projectRevision: number,
  intent: LifecycleIntent,
  reason?: string,
  signal?: AbortSignal,
): Promise<LifecyclePreview> {
  const value = reason?.trim();
  return apiPost(
    "/taxis/project-context",
    {
      op: "lifecycle",
      projectId,
      projectRevision,
      intent,
      ...(value ? { parameters: { reason: value } } : {}),
    },
    { signal },
  );
}
