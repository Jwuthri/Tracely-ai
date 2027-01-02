import { getJson } from "./api";
import { NEW_ID, type Dashboard, type Library } from "./metrics";

export const getDashboards = () => getJson<Library>("/api/dashboards");

/** The one asked for, else the workspace's first, else the built-in starter. */
export function pickDashboard(library: Library, id?: string): Dashboard {
  if (id === NEW_ID) return { id: NEW_ID, name: "", revision: 0, can_delete: false,
    config: { days: 14, filters: [], charts: [] } };
  return library.dashboards.find(d => d.id === id) ?? library.dashboards[1] ?? library.dashboards[0];
}
