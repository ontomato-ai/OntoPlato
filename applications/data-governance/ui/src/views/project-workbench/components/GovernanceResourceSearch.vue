<script setup>
import { Input as AInput } from 'ant-design-vue'

defineProps({ value: { type: String, default: '' }, placeholder: { type: String, required: true } })
const emit = defineEmits(['update:value'])
</script>

<template>
  <a-input :value="value" size="small" :placeholder="placeholder" :aria-label="placeholder" @update:value="emit('update:value', $event)" />
</template>
