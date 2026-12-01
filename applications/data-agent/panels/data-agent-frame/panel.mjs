import { computed } from "vue";
import { mountPanel, usePanelContext } from "@ontomato/sdk/panel";
await mountPanel({setup(){const ctx=usePanelContext();return {isWorkbench:computed(()=>ctx.currentEntry.value?.useId === "data-agent-workbench-use" || ctx.currentEntry.value?.path?.endsWith("/workbench")),back:()=>ctx.navigate("/applications/app-data-agent-workbench/workbench")};}});
