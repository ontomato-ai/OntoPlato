<script setup lang="ts">
import { computed, inject, type ComputedRef } from "vue";
import { panelMemberKey, useMemberData } from "@ontomato/panel-runtime/core/member";
import type { MemberDataState } from "@ontomato/panel-runtime/core/member-data-state";

/**
 * A non-rendering member: nothing is drawn here. Its projection declares non-UI operations invoked through
 * `usePanelOperation(member, name, options?)` and any declared data bindings read via the panel host.
 */
defineOptions({ name: "PanelData" });

const memberGetter = inject(panelMemberKey, null);
const member = memberGetter?.() ?? null;
const dataEntries: Record<string, ComputedRef<MemberDataState>> = {};
if (member) {
  for (const name of Object.keys(member.projection.data ?? {})) {
    dataEntries[name] = useMemberData(name);
  }
}

const data = computed<Readonly<Record<string, MemberDataState>>>(() =>
  Object.fromEntries(Object.entries(dataEntries).map(([name, state]) => [name, state.value])),
);

function refresh(name?: string) {
  member?.data.refresh?.(name);
}

defineExpose({ data, refresh });
</script>

<template><template v-if="false"></template></template>
