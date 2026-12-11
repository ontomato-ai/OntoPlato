import operations from "./workbench-management-operations.json" with { type: "json" };

export const workbenchManagement = operations;
export type WorkbenchManagementOperation = (typeof workbenchManagement)[keyof typeof workbenchManagement];

/** Mounts the path declared for an operation under its Express router. */
export function workbenchRoutePath(endpoint: string, mount: string): string {
  return endpoint.slice(endpoint.indexOf(" ") + 1 + mount.length) || "/";
}
