<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { Copy, Plus, Trash2 } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { confirmDanger } from "@ontomato/platform-shell";
import { usePlatformHost } from "../context";
import type { CreatedApiKey, OwnApiKey } from "../api";

/**
 * The signed-in member's own API keys in the current domain, opened from the account menu: the list, a new key whose
 * plaintext is shown here once, and deletion. Each key acts with the member's own identity and permissions.
 */
const emit = defineEmits<{ closed: [] }>();

/** The service's limit on a key name. */
const NAME_MAX_LENGTH = 64;

const { t, locale } = useI18n();
const host = usePlatformHost();

const visible = ref(true);
const keys = ref<OwnApiKey[]>([]);
const loading = ref(true);
const loadError = ref<string | null>(null);
const naming = ref(false);
const name = ref("");
const creating = ref(false);
const created = ref<CreatedApiKey | null>(null);
const deletingId = ref<string | null>(null);

const trimmedName = computed(() => name.value.trim());

async function load() {
  loading.value = true;
  loadError.value = null;
  try {
    keys.value = await host.api.listOwnApiKeys();
  } catch (error) {
    loadError.value = (error as Error).message;
  } finally {
    loading.value = false;
  }
}

function reportFailure(key: string, error: unknown) {
  ElMessage.error(`${t(key)}${host.separators.detail}${(error as Error).message}`);
}

function startNaming() {
  name.value = "";
  naming.value = true;
}

async function create() {
  creating.value = true;
  try {
    created.value = await host.api.createOwnApiKey(trimmedName.value);
    naming.value = false;
    await load();
  } catch (error) {
    reportFailure("apiKeys.createFailed", error);
  } finally {
    creating.value = false;
  }
}

async function copyCreated(apiKey: string) {
  if (await copyText(apiKey)) {
    ElMessage.success(t("common.copiedToClipboard"));
  } else {
    ElMessage.warning(t("common.copyFailedManual"));
  }
}

async function remove(key: OwnApiKey) {
  const confirmed = await confirmDanger(t("apiKeys.deleteConfirm", { name: key.name }), t("apiKeys.deleteTitle"), {
    confirmButtonText: t("common.delete"),
    cancelButtonText: t("common.cancel"),
  });
  if (!confirmed) return;
  deletingId.value = key.id;
  try {
    await host.api.deleteOwnApiKey(key.id);
    ElMessage.success(t("apiKeys.deleted"));
    await load();
  } catch (error) {
    reportFailure("apiKeys.deleteFailed", error);
  } finally {
    deletingId.value = null;
  }
}

function formatTime(epochMs: number) {
  return new Intl.DateTimeFormat(locale.value, { dateStyle: "medium", timeStyle: "short" }).format(epochMs);
}

onMounted(load);
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="t('apiKeys.title')"
    width="600px"
    append-to-body
    class="api-keys-dialog"
    @closed="emit('closed')"
  >
    <p class="api-keys-intro">{{ t("apiKeys.intro") }}</p>

    <section v-if="created" class="api-keys-created" role="status">
      <el-alert type="warning" :closable="false" show-icon :title="t('apiKeys.shownOnce')" />
      <div class="api-keys-created-name">{{ created.name }}</div>
      <div class="api-keys-secret">
        <code class="api-keys-secret-value">{{ created.apiKey }}</code>
        <el-button :icon="Copy" @click="copyCreated(created.apiKey)">{{ t("common.copy") }}</el-button>
      </div>
      <div class="api-keys-actions">
        <el-button type="primary" @click="created = null">{{ t("apiKeys.done") }}</el-button>
      </div>
    </section>

    <form v-else-if="naming" class="api-keys-naming" @submit.prevent="create">
      <el-input
        v-model="name"
        :aria-label="t('apiKeys.name')"
        :placeholder="t('apiKeys.namePlaceholder')"
        :maxlength="NAME_MAX_LENGTH"
        autofocus
      />
      <el-button @click="naming = false">{{ t("common.cancel") }}</el-button>
      <el-button type="primary" native-type="submit" :loading="creating" :disabled="!trimmedName">
        {{ t("apiKeys.create") }}
      </el-button>
    </form>

    <div v-else class="api-keys-toolbar">
      <el-button type="primary" :icon="Plus" @click="startNaming">{{ t("apiKeys.new") }}</el-button>
    </div>

    <div v-if="loading" class="api-keys-state">{{ t("common.loading") }}</div>
    <div v-else-if="loadError !== null" class="api-keys-state" role="alert">
      <span>{{ t("apiKeys.loadFailed") }}{{ host.separators.detail }}{{ loadError }}</span>
      <el-button link type="primary" @click="load">{{ t("common.retry") }}</el-button>
    </div>
    <div v-else-if="keys.length === 0" class="api-keys-state">{{ t("apiKeys.empty") }}</div>
    <ul v-else class="api-keys-list">
      <li v-for="key in keys" :key="key.id" class="api-keys-row">
        <div class="api-keys-row-main">
          <span class="api-keys-row-name">{{ key.name }}</span>
          <span class="api-keys-row-meta">
            {{ t("apiKeys.createdAt") }} {{ formatTime(key.createdAt) }} ·
            {{ t("apiKeys.lastUsedAt") }} {{ key.lastUsedAt === null ? t("apiKeys.neverUsed") : formatTime(key.lastUsedAt) }}
          </span>
        </div>
        <el-button
          link
          type="danger"
          :icon="Trash2"
          :loading="deletingId === key.id"
          :aria-label="`${t('common.delete')} ${key.name}`"
          @click="remove(key)"
        >
          {{ t("common.delete") }}
        </el-button>
      </li>
    </ul>
  </el-dialog>
</template>

<style scoped>
.api-keys-intro {
  margin: 0 0 var(--spacing-md);
  color: var(--el-text-color-secondary);
}
.api-keys-toolbar,
.api-keys-actions {
  display: flex;
  justify-content: flex-end;
}
.api-keys-naming {
  display: flex;
  gap: var(--spacing-sm);
}
.api-keys-created {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-sm);
}
.api-keys-created-name {
  font-weight: 600;
}
.api-keys-secret {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}
.api-keys-secret-value {
  flex: 1;
  min-width: 0;
  padding: var(--spacing-xs) var(--spacing-sm);
  border-radius: var(--radius-sm);
  background: var(--el-fill-color-light);
  font-family: var(--font-mono);
  word-break: break-all;
  user-select: all;
}
.api-keys-state {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  padding: var(--spacing-lg) 0;
  color: var(--el-text-color-secondary);
}
.api-keys-list {
  margin: var(--spacing-md) 0 0;
  padding: 0;
  list-style: none;
}
.api-keys-row {
  display: flex;
  align-items: center;
  gap: var(--spacing-md);
  padding: var(--spacing-sm) 0;
  border-top: 1px solid var(--el-border-color-lighter);
}
.api-keys-row-main {
  display: flex;
  flex: 1;
  min-width: 0;
  flex-direction: column;
}
.api-keys-row-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--el-text-color-primary);
}
.api-keys-row-meta {
  color: var(--el-text-color-secondary);
  font-size: var(--text-sm);
}
</style>
