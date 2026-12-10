import type { DashboardGroup, DashboardListItem } from "@ontomato/contracts/dashboard";
import {
  dashboardAddChartFileSchema,
  dashboardAddDatasetSchema,
  dashboardCreateFromDatasetSchema,
  type DashboardAddChartFile,
  type DashboardAddDataset,
  type DashboardCreateFromDataset,
} from "@ontomato/contracts/dashboard-artifacts";
import { nodeApiPost } from "@ontomato/platform-core/utils/api";
import { workbenchContent } from "../../content";

export async function fetchDashboardList(): Promise<DashboardListItem[]> {
  const json = await nodeApiPost("/dashboards/queryList", {});
  return json?.data || [];
}

export async function fetchDashboardGroups(id: string): Promise<Pick<DashboardGroup, "id" | "title">[]> {
  const json = await nodeApiPost("/dashboards/groups", { id });
  return json?.data || [];
}

/** Adds one conversation dataset file directly as a table card into an existing dashboard group. */
export async function addDatasetToDashboard(input: DashboardAddDataset) {
  const json = await nodeApiPost("/dashboards/add-dataset", dashboardAddDatasetSchema.parse(input));
  return { id: String(json?.data?.id || input.dashboardId), cardIds: (json?.data?.cardIds ?? []) as string[] };
}

/** Adds a conversation chart file, as it is, to a dashboard group or to a new dashboard of its own. */
export async function addChartFileToDashboard(input: DashboardAddChartFile) {
  const json = await nodeApiPost("/dashboards/add-chart-file", dashboardAddChartFileSchema.parse(input));
  if (!json?.data?.id) throw new Error(json?.error || workbenchContent().text.createDashboardFailed);
  return { id: String(json.data.id), name: String(json.data.name || "") };
}

/** Creates a new dashboard containing one table card directly from a conversation dataset file. */
export async function createDashboardFromDataset(input: DashboardCreateFromDataset) {
  const json = await nodeApiPost(
    "/dashboards/create-from-dataset",
    dashboardCreateFromDatasetSchema.parse(input),
  );
  if (!json?.data?.id) throw new Error(json?.error || workbenchContent().text.createDashboardFailed);
  return { id: String(json.data.id), name: String(json.data.name || "") };
}
