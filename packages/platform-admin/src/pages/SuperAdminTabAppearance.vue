<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { Upload } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import {
  applySiteTabAppearance,
  getDefaultSiteTabAppearance,
  type SiteTabAppearance,
} from "../site-appearance";
import { convertFaviconFileToDataUrl } from "../site-appearance/favicon";
import { usePlatformAdminApi } from "../context";

const { t } = useI18n();
const adminApi = usePlatformAdminApi();
const defaults = getDefaultSiteTabAppearance();

const draft = ref<SiteTabAppearance | null>(null);
const loading = ref(true);
const failed = ref(false);
const saving = ref(false);
const imageLoading = ref(false);
const fileInputRef = ref<HTMLInputElement | null>(null);

let active = true;
let imageSelection = 0;

onUnmounted(() => {
  active = false;
  imageSelection++;
});

const previewTitle = computed(() => draft.value?.title.trim() || defaults.title);
const previewFavicon = computed(() => draft.value?.favicon || defaults.favicon);

function showError(error: unknown, fallbackKey: string) {
  const message = error instanceof Error && error.message ? error.message : fallbackKey;
  ElMessage.error(message.startsWith("superAdmin.") ? t(message) : message);
}

async function load() {
  loading.value = true;
  failed.value = false;
  try {
    const value = await adminApi.getSiteAppearance();
    if (active) draft.value = value;
  } catch (error) {
    if (active) {
      failed.value = true;
      showError(error, "superAdmin.tabAppearanceLoadFailed");
    }
  } finally {
    if (active) loading.value = false;
  }
}

onMounted(load);

function triggerFilePick() {
  fileInputRef.value?.click();
}

async function handleFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file || !draft.value) return;

  const selection = ++imageSelection;
  imageLoading.value = true;
  try {
    const dataUrl = await convertFaviconFileToDataUrl(file);
    if (active && selection === imageSelection) {
      draft.value.favicon = dataUrl;
    }
  } catch (error) {
    if (active && selection === imageSelection) {
      showError(error, "superAdmin.faviconReadFailed");
    }
  } finally {
    if (active && selection === imageSelection) {
      imageLoading.value = false;
    }
  }
}

function clearFavicon() {
  if (!draft.value) return;
  imageSelection++;
  imageLoading.value = false;
  draft.value.favicon = "";
}

function resetDraft() {
  if (!draft.value) return;
  imageSelection++;
  imageLoading.value = false;
  draft.value = { title: "", favicon: "" };
}

async function save() {
  if (!draft.value || saving.value || imageLoading.value) return;
  saving.value = true;
  try {
    const saved = await adminApi.saveSiteAppearance(draft.value);
    if (active) {
      draft.value = { ...saved };
      applySiteTabAppearance(saved);
      ElMessage.success(t("superAdmin.tabAppearanceSaved"));
    }
  } catch (error) {
    if (active) showError(error, "superAdmin.tabAppearanceSaveFailed");
  } finally {
    if (active) saving.value = false;
  }
}
</script>

<template>
  <section class="admin-card tab-appearance-card">
    <div v-loading="loading" class="appearance-body">
      <div v-if="failed" class="load-failed">
        <p class="load-failed-text">{{ t("superAdmin.tabAppearanceLoadFailed") }}</p>
        <el-button @click="load">{{ t("common.retry") }}</el-button>
      </div>

      <template v-else-if="draft">
        <div class="preview-block">
          <span class="preview-label">{{ t("superAdmin.tabPreview") }}</span>
          <div class="browser-strip" aria-hidden="true">
            <div class="browser-tab">
              <img :src="previewFavicon" alt="" class="browser-tab-icon" />
              <span class="browser-tab-title">{{ previewTitle }}</span>
              <span class="browser-tab-close">×</span>
            </div>
          </div>
        </div>

        <el-form
          class="admin-form appearance-form"
          label-position="top"
          :disabled="saving"
          @submit.prevent="save"
        >
          <el-form-item :label="t('superAdmin.tabTitle')">
            <el-input
              v-model="draft.title"
              maxlength="60"
              clearable
              show-word-limit
              :placeholder="defaults.title"
            />
          </el-form-item>

          <el-form-item :label="t('superAdmin.tabFavicon')">
            <div class="favicon-field">
              <div class="favicon-preview">
                <img :src="previewFavicon" :alt="t('superAdmin.tabFavicon')" />
              </div>
              <div class="favicon-actions">
                <div class="favicon-buttons">
                  <input
                    ref="fileInputRef"
                    class="favicon-file-input"
                    type="file"
                    accept="image/png,image/jpeg,image/webp,image/svg+xml,image/x-icon,.ico"
                    :aria-label="t('superAdmin.uploadFavicon')"
                    :disabled="saving || imageLoading"
                    @change="handleFileChange"
                  />
                  <el-button :disabled="saving || imageLoading" :loading="imageLoading" @click="triggerFilePick">
                    <el-icon><Upload :size="14" /></el-icon>
                    <span>{{ t("superAdmin.uploadFavicon") }}</span>
                  </el-button>
                  <el-button text :disabled="saving || !draft.favicon" @click="clearFavicon">
                    {{ t("superAdmin.useDefaultFavicon") }}
                  </el-button>
                </div>
                <p class="form-hint">{{ t("superAdmin.faviconHint") }}</p>
              </div>
            </div>
          </el-form-item>

          <div class="form-actions">
            <el-button :disabled="saving" @click="resetDraft">
              {{ t("superAdmin.tabAppearanceReset") }}
            </el-button>
            <el-button
              type="primary"
              :loading="saving"
              :disabled="loading || imageLoading"
              @click="save"
            >
              {{ t("common.save") }}
            </el-button>
          </div>
        </el-form>
      </template>
    </div>
  </section>
</template>

<style scoped>
.tab-appearance-card {
  max-width: 720px;
}

.appearance-body {
  min-height: 160px;
}

.load-failed {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: var(--spacing-md);
  padding: var(--spacing-md) 0;
}

.load-failed-text {
  margin: 0;
  font-size: var(--text-sm);
  color: var(--el-text-color-secondary);
}

.preview-block {
  margin-bottom: var(--spacing-xl);
}

.preview-label {
  display: block;
  margin-bottom: var(--spacing-sm);
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  color: var(--el-text-color-regular);
}

.browser-strip {
  display: flex;
  align-items: flex-end;
  padding: 10px 12px 0;
  border-radius: var(--radius-md);
  background: var(--el-fill-color);
  border: 1px solid var(--el-border-color-lighter);
}

.browser-tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 260px;
  min-width: 140px;
  height: 36px;
  padding: 0 12px;
  border-radius: 8px 8px 0 0;
  background: var(--el-bg-color);
  border: 1px solid var(--el-border-color-lighter);
  border-bottom: none;
  color: var(--el-text-color-primary);
  font-size: 13px;
}

.browser-tab-icon {
  width: 16px;
  height: 16px;
  flex-shrink: 0;
  object-fit: contain;
}

.browser-tab-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.browser-tab-close {
  flex-shrink: 0;
  font-size: 14px;
  color: var(--el-text-color-placeholder);
}

.appearance-form {
  max-width: 560px;
}

.favicon-field {
  display: flex;
  align-items: flex-start;
  gap: var(--spacing-md);
  width: 100%;
}

.favicon-preview {
  width: 48px;
  height: 48px;
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--radius-md);
  border: 1px solid var(--el-border-color);
  background: var(--el-fill-color-lighter);
}

.favicon-preview img {
  width: 32px;
  height: 32px;
  object-fit: contain;
}

.favicon-actions {
  flex: 1;
  min-width: 0;
}

.favicon-buttons {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--spacing-sm);
}

.favicon-file-input {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

.form-hint {
  margin: 6px 0 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}

.form-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--spacing-md);
  margin-top: var(--spacing-xl);
  padding-top: var(--spacing-lg);
  border-top: 1px solid var(--el-border-color-lighter);
}
</style>
