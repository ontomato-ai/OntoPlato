<script setup lang="ts">
import { X } from "lucide-vue-next";
import { referencedSkillKey, referencedSkillTitle, type ReferencedSkill } from "../referenced-skills";

/** The skill references one draft or user message carries; compact, removable only while the draft is editable. */
const props = defineProps<{
  items: readonly ReferencedSkill[];
  removable?: boolean;
  compact?: boolean;
  removeLabel?: (title: string) => string;
}>();
const emit = defineEmits<{ remove: [index: number] }>();
const keyOf = (item: ReferencedSkill) => referencedSkillKey(item.skill);
const titleOf = (item: ReferencedSkill) => referencedSkillTitle(item);
</script>

<template>
  <div class="skill-chips" :class="{ compact }">
    <span v-for="(item, index) in props.items" :key="keyOf(item)" class="skill-chip">
      <span class="skill-chip-text"><span class="skill-chip-slash" aria-hidden="true">/</span>{{ titleOf(item) }}</span>
      <button
        v-if="removable && removeLabel"
        type="button"
        class="skill-chip-remove"
        :data-tooltip="removeLabel(titleOf(item))"
        :aria-label="removeLabel(titleOf(item))"
        @click="emit('remove', index)"
      >
        <X :size="11" aria-hidden="true" />
      </button>
    </span>
  </div>
</template>

<style scoped>
.skill-chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.skill-chip {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  max-width: 100%;
  min-height: 24px;
  padding: 2px 7px;
  border: 1px solid color-mix(in srgb, var(--el-color-primary) 28%, var(--el-border-color));
  border-radius: 999px;
  background: color-mix(in srgb, var(--el-color-primary) 8%, var(--el-bg-color));
  color: var(--el-color-primary);
  font-size: var(--text-xs);
  line-height: var(--leading-xs);
  white-space: nowrap;
}
.skill-chip.compact,
.skill-chips.compact .skill-chip {
  min-height: 20px;
  padding-block: 1px;
}
.skill-chip-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.skill-chip-slash {
  margin-inline-end: 3px;
  font-weight: var(--font-semibold);
}
.skill-chip-remove {
  appearance: none;
  display: grid;
  place-items: center;
  flex: none;
  width: 16px;
  height: 16px;
  padding: 0;
  border: 0;
  border-radius: 50%;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.skill-chip-remove:hover {
  background: color-mix(in srgb, var(--el-color-primary) 14%, transparent);
}
.skill-chip-remove:focus-visible {
  outline: 2px solid var(--el-color-primary);
  outline-offset: 1px;
}
</style>
