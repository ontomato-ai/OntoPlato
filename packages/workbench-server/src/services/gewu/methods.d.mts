export const reads: readonly string[];
export const writes: readonly string[];
export function modelingMethods(
  scope: { projectId: number },
  request: (path: string, options?: { method?: string; body?: string | FormData }) => Promise<unknown>,
  assistant?: (path: string, body?: unknown) => Promise<unknown>,
  platformOntology?: {
    preview(ontologyId: number, options?: { action?: "start" | "resume" | "stop"; planId?: string }): Promise<unknown>;
    execute(ontologyId: number, options?: { action?: "start" | "resume" | "stop"; planId?: string }): Promise<unknown>;
  },
): Record<string, (...args: unknown[]) => Promise<unknown>>;
