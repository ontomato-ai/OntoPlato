export const reads: readonly string[];
export const writes: readonly string[];
export function modelingMethods(
  scope: { projectId: number },
  request: (path: string, options?: { method?: string; body?: string | FormData }) => Promise<unknown>,
  assistant?: (path: string, body?: unknown) => Promise<unknown>,
): Record<string, (...args: unknown[]) => Promise<unknown>>;
