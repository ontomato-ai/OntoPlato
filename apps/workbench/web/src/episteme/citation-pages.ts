import { defineAsyncComponent } from "vue";
import type { PilotPageRegistry } from "@ontomato/platform-shell";

const reader = defineAsyncComponent(() => import("./EpistemePage.vue"));

/** Open citations in the conversation's existing resizable page pane. */
export const citationPages: PilotPageRegistry = () => address => {
  const [path, query = ""] = address.split("?");
  if (path !== "/episteme" || !new URLSearchParams(query).get("documentId")) return null;
  return {
    id: "panel-application", component: reader, instance: "/episteme",
    props: { address, embedded: true },
  };
};
