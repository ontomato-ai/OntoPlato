<script setup lang="ts">
import { onBeforeUnmount, onMounted } from "vue";
import { useI18n } from "vue-i18n";
import { useRouter } from "vue-router";
import { ElNotification } from "element-plus";
import { getToken, getApiKey, getUserInfo } from "@ontomato/platform-auth";
import { readRuntimeConfig } from "@ontomato/platform-web";
import { useEpistemeText } from "./text";

const t = useEpistemeText(), { locale } = useI18n(), router = useRouter();
type Pending = { id: string; spaceId: string; state: string };
const user = getUserInfo(), key = `episteme-pending:${user?.domainId}:${user?.userId}`;
let pending: Pending[] = [];
try { pending = JSON.parse(sessionStorage.getItem(key) ?? "[]"); } catch { /* Invalid saved status is discarded. */ }
let stopped = false, running = false, timer: ReturnType<typeof setTimeout> | undefined;
function save() { sessionStorage.setItem(key, JSON.stringify(pending)); }
function submitted(event: Event) {
  const detail = (event as CustomEvent).detail;
  for (const task of detail.tasks ?? []) if (task.runId && !pending.some(row => row.id === task.runId))
    pending.push({ id: task.runId, state: task.state, spaceId: detail.spaceId });
  save(); void poll();
}
async function poll() {
  if (running || stopped) return;
  running = true;
  try {
    for (const spaceId of new Set(pending.map(row => row.spaceId))) {
      const token = getToken(), apiKey = getApiKey();
      const response = await fetch(`${readRuntimeConfig().apiBase}/episteme/ingestions?space_id=${encodeURIComponent(spaceId)}`, {
        headers: {
          ...(apiKey ? { "X-API-Key": apiKey } : token ? { tk: token } : {}),
          ...(locale.value ? { "Accept-Language": locale.value } : {}),
        },
      });
      if (!response.ok) continue;
      const tasks = await response.json();
      for (const task of tasks) {
        const tracked = pending.find(row => row.id === task.id);
        if (!tracked || !["completed", "failed", "cancelled"].includes(task.state)) continue;
        const notification = ElNotification({ title: t(task.state === "completed" ? "processingDone" : "processingFailed"),
          message: task.title || task.filename, type: task.state === "completed" ? "success" : "error", duration: 10000,
          onClick: () => { notification.close(); void router.push({ path: "/episteme", query: { documentId: task.documentId } }); },
        });
        pending = pending.filter(row => row.id !== task.id);
      }
      save();
    }
  } catch { /* Retry transient status failures while the shell remains mounted. */ }
  finally { running = false; if (!stopped) timer = setTimeout(() => void poll(), 3000); }
}
onMounted(() => { window.addEventListener("episteme-ingestion-submitted", submitted); void poll(); });
onBeforeUnmount(() => { stopped = true; if (timer) clearTimeout(timer); window.removeEventListener("episteme-ingestion-submitted", submitted); });
</script>
<template><span hidden aria-hidden="true" /></template>
