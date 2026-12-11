import { qualifiedTable as t } from "../../postgres";
import type { QueryableClient } from "../helpers";

export async function ensureProductPanelsSchema(client: QueryableClient) {
  await client.query(`DROP TABLE IF EXISTS ${t("product_panel_entry_dependencies")}, ${t("product_bound_entry_panel_dependencies")}`);
}
