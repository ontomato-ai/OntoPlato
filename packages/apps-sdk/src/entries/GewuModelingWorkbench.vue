<script setup lang="ts">
import { GewuModelingWorkbench as BuiltinWorkbench } from "../generated/gewu-modeling.js";

defineOptions({ inheritAttrs: false });
</script>

<template>
  <BuiltinWorkbench v-bind="$attrs" />
</template>
