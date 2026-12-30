<script setup lang="ts">
import { computed } from "vue";
import { SquarePen, Files, Share2, Search, Network, Tags, ShieldCheck, MessageSquare, X, Plus, Settings2, Bot } from "lucide-vue-next";
import { useEpistemeText } from "./text";
import { useKnowledgeLabels } from "./knowledge-links";
const props = defineProps<{
  spaces: { id: string; title: string; scope_type?: string; access_role?: string }[];
  spaceId: string;
  active: string;
  history: { id: string; question: string }[];
  selectedRecord?: string;
  historyError?: string;
  busy: boolean;
}>();
const emit = defineEmits<{ navigate: [view: string]; space: [id: string]; new: []; history: [id: string]; retry: []; close: []; createSpace: []; manageSpace: []; configureAgent: [] }>();
const t = useEpistemeText(), { text } = useKnowledgeLabels();
const entries = computed(() => [
  { id: "documents", icon: Files, label: t("documents") },
  { id: "graph", icon: Share2, label: t("graph") },
  { id: "search", icon: Search, label: t("search") },
  { id: "objects", icon: Network, label: t("objects") },
]);
</script>
<template>
  <aside class="knowledge-nav" :aria-label="t('app')">
    <header class="knowledge-nav-brand"><div class="knowledge-brand-copy"><div class="knowledge-brand-name"><strong>致知</strong><small lang="en">Episteme</small></div><span>{{ t('app') }}</span></div><span data-application-identity-host="menu" /><button class="nav-close" :aria-label="text('收起导航', 'Close navigation')" @click="emit('close')"><X :size="18" /></button></header>
    <button type="button" class="knowledge-new" :class="{ selected: active === 'assistant' && !selectedRecord }" :disabled="busy" @click="emit('new')"><SquarePen :size="16" aria-hidden="true" /><span>{{ text('新问答', 'New inquiry') }}</span></button>
    <div class="knowledge-space"><div class="space-label"><label for="workspace-knowledge-space">{{ text('当前知识空间', 'Current knowledge space') }}</label><span class="space-controls"><button class="space-create" :aria-label="text('智能体知识范围', 'Agent knowledge scope')" :data-tooltip="text('智能体知识范围', 'Agent knowledge scope')" @click="emit('configureAgent')"><Bot :size="15" /></button><button v-if="spaces.find(item => item.id === spaceId)?.access_role === 'manager'" class="space-create" :aria-label="text('知识空间权限与范围', 'Knowledge space access and scope')" :data-tooltip="text('知识空间权限与范围', 'Knowledge space access and scope')" @click="emit('manageSpace')"><Settings2 :size="15" /></button><button class="space-create" :disabled="busy" :aria-label="text('新建知识空间', 'New knowledge space')" :data-tooltip="text('新建知识空间', 'New knowledge space')" @click="emit('createSpace')"><Plus :size="15" /></button></span></div><el-select id="workspace-knowledge-space" :model-value="spaceId" :disabled="busy" :aria-label="t('space')" @change="emit('space', $event)"><el-option v-for="item in spaces" :key="item.id" :value="item.id" :label="item.title === '知识空间 / Knowledge space' ? t('space') : item.title" /></el-select></div>
    <div class="knowledge-nav-scroll">
      <nav :aria-label="text('知识工作区', 'Knowledge workspace')"><p class="nav-label">{{ text('工作区', 'Workspace') }}</p><button v-for="entry in entries" :key="entry.id" :class="{ selected: active === entry.id }" :aria-current="active === entry.id ? 'page' : undefined" @click="emit('navigate', entry.id)"><component :is="entry.icon" :size="16" /><span>{{ entry.label }}</span></button></nav>
      <nav class="knowledge-history" :aria-label="t('qaRecords')"><p class="nav-label">{{ t('qaRecords') }}</p><button v-for="item in props.history.slice(0, 12)" :key="item.id" :class="{ selected: selectedRecord === item.id }" :data-tooltip="item.question" @click="emit('history', item.id)"><MessageSquare :size="14" /><span>{{ item.question }}</span></button><p v-if="historyError" class="history-note" role="status">{{ historyError }} <button class="retry-history" @click="emit('retry')">{{ text('重试', 'Retry') }}</button></p><p v-else-if="!history.length" class="history-note">{{ text('你的问题会出现在这里', 'Your questions will appear here') }}</p></nav>
    </div>
    <nav class="knowledge-nav-bottom" :aria-label="text('知识维护', 'Knowledge maintenance')"><button :class="{ selected: active === 'terms' }" @click="emit('navigate', 'terms')"><Tags :size="16" /><span>{{ t('terms') }}</span></button><button :class="{ selected: active === 'governance' }" @click="emit('navigate', 'governance')"><ShieldCheck :size="16" /><span>{{ t('governance') }}</span></button></nav>
  </aside>
</template>
<style scoped>
.space-controls { display: flex; gap: var(--spacing-xs); }
.space-label { display: flex; align-items: center; justify-content: space-between; }
.space-create { display: inline-flex; border: 0; background: transparent; color: var(--el-text-color-secondary); padding: 4px; border-radius: var(--radius-sm); cursor: pointer; }
.space-create:hover { background: var(--el-fill-color); color: var(--el-color-primary); }
.knowledge-nav { box-sizing: border-box; display: flex; flex-direction: column; width: 236px; flex: 0 0 236px; min-height: 0; padding: var(--spacing-lg) var(--spacing-md) var(--spacing-md); background: var(--shell-panel-bg, var(--el-fill-color-lighter)); border-inline-end: 1px solid var(--el-border-color-lighter); }
.knowledge-nav-brand { display: flex; flex-shrink: 0; align-items: center; gap: var(--spacing-sm); padding: var(--spacing-sm) var(--spacing-sm) var(--spacing-xs); margin-bottom: 10px; }
.knowledge-nav-brand > [data-application-identity-host] { flex: 1; min-width: 0; }
.knowledge-nav-brand:has(.product-application-identity) > .knowledge-brand-copy { display: none; }
.knowledge-nav-brand > div { display: flex; flex-direction: column; gap: var(--spacing-xs); min-width: 0; }
.knowledge-brand-name { display: flex; align-items: baseline; gap: var(--spacing-sm); }
.knowledge-brand-name small { font-size: var(--text-sm); color: var(--el-text-color-secondary); }
.knowledge-nav-brand strong { font-size: var(--text-xl); font-weight: var(--font-semibold); line-height: var(--leading-xl); }
.knowledge-brand-copy > span { font-size: var(--text-xs); color: var(--el-text-color-secondary); }
.knowledge-new { box-sizing: border-box; display: flex; flex-shrink: 0; align-items: center; gap: var(--spacing-sm); width: 100%; height: var(--nav-row-height); padding: 0 10px; border: 0; border-radius: var(--radius-md); background: transparent; font: inherit; text-align: start; color: var(--el-text-color-regular); cursor: pointer; transition: background-color var(--transition-fast); }
.knowledge-new > span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.knowledge-new svg { flex-shrink: 0; color: var(--el-text-color-secondary); }
.knowledge-new:hover:not(:disabled) { background: var(--shell-panel-hover); color: var(--el-text-color-primary); }
.knowledge-new.selected { background: var(--shell-panel-selected); color: var(--el-text-color-primary); font-weight: var(--font-semibold); }
.knowledge-new.selected svg { color: var(--el-text-color-primary); }
.knowledge-new.selected:hover:not(:disabled) { background: var(--shell-panel-selected-hover); }
.knowledge-space { display: grid; gap: var(--spacing-sm); padding: var(--spacing-xl) var(--spacing-xs) var(--spacing-md); }
.knowledge-space label, .nav-label { font-size: var(--text-xs); color: var(--el-text-color-secondary); }
.knowledge-space .el-select { width: 100%; }
.knowledge-nav-scroll { flex: 1; min-height: 0; overflow-y: auto; }
.nav-label { margin: var(--spacing-md) var(--spacing-sm) var(--spacing-sm); }
nav > button { box-sizing: border-box; display: flex; align-items: center; gap: var(--spacing-sm); width: 100%; min-height: var(--control-height); padding: var(--spacing-sm); border: 0; border-radius: var(--radius-sm); background: transparent; color: var(--el-text-color-regular); text-align: start; font: inherit; font-size: var(--text-sm); cursor: pointer; }
nav > button + button { margin-block-start: 2px; }
nav > button > svg { flex-shrink: 0; color: var(--el-text-color-secondary); }
nav > button > span { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
nav > button:hover { background: var(--shell-panel-hover, var(--el-fill-color)); }
nav > button.selected { background: var(--shell-panel-selected, var(--el-fill-color)); color: var(--el-text-color-primary); font-weight: var(--font-medium); }
.knowledge-history { padding-top: var(--spacing-md); }
.history-note { margin: var(--spacing-sm); color: var(--el-text-color-secondary); font-size: var(--text-xs); line-height: var(--leading-base); }
.retry-history { padding: 0; border: 0; background: transparent; color: var(--el-color-primary); cursor: pointer; font: inherit; }
.knowledge-nav-bottom { flex-shrink: 0; margin-top: var(--spacing-md); padding-top: var(--spacing-md); border-top: 1px solid var(--el-border-color); }
button:focus-visible { outline: 2px solid var(--el-color-primary); outline-offset: -2px; }
button:disabled { opacity: .5; cursor: not-allowed; }
.nav-close { display: none; margin-inline-start: auto; border: 0; background: transparent; color: inherit; cursor: pointer; }
@container (max-width: 760px) { .nav-close { display: flex; } }
</style>
