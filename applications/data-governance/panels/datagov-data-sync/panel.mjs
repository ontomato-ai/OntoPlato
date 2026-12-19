import { onMounted, ref } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";

await mountPanel({
  setup() {
    const { t } = usePanelContext();
    const frameUrl = ref("");
    const loadingText = ref("");

    async function resolveSession(tk) {
      try {
        const headers = { "Content-Type": "application/json" };
        if (tk) headers.tk = tk;
        const res = await fetch("/api/datagov-session", {
          method: "POST",
          headers,
          body: "{}",
          credentials: "same-origin",
        });
        if (!res.ok) return null;
        const body = await res.json();
        const projectId = Number(body?.projectId || 0);
        const accessToken = typeof body?.accessToken === "string" ? body.accessToken : "";
        if (!projectId || !accessToken) return null;
        return { projectId, accessToken };
      } catch {
        return null;
      }
    }

    onMounted(async () => {
      let tk = "";
      try {
        tk = localStorage.getItem("data_agent_token") || "";
      } catch {
        // host storage may be unavailable
      }
      if (!tk) {
        loadingText.value = t("dgov.sync.noToken");
        return;
      }
      const session = await resolveSession(tk);
      if (!session) {
        loadingText.value = t("dgov.sync.noSession");
        return;
      }
      // Legacy sync subapp reads these same-origin storage keys; passing tokens in
      // the iframe URL leaks credentials into history/logs, so only pass projectId.
      try {
        localStorage.setItem("accessToken", session.accessToken);
        localStorage.setItem("currentProjectId", String(session.projectId));
      } catch {
        // storage could be blocked; sync app will show its own login prompt
      }
      const url = new URL("/apps/app-datagov-workbench/sync/start", window.location.origin);
      url.searchParams.set("projectId", String(session.projectId));
      frameUrl.value = url.toString();
    });

    return { t, frameUrl, loadingText };
  },
});
