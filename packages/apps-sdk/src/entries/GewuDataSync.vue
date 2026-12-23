<script setup lang="ts">
import NativeSync from "../generated/GewuDataSync.vue";
defineOptions({ inheritAttrs: false });
</script>

<template>
  <NativeSync>
    <template v-for="(_, name) in $slots" #[name]="scope"><slot :name="name" v-bind="scope ?? {}" /></template>
  </NativeSync>
</template>
