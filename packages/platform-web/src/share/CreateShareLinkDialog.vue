<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import { Copy } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { copyText } from "@ontomato/foundation-ui/clipboard";
import { createShareLink, fetchShareLinkOptions, shareLinkUrl } from "./share-api";

const props = defineProps<{
  applicationId: string;
  startAddress: string;
  currentUserName?: string | null;
}>();

const emit = defineEmits<{
  closed: [];
}>();

const DAY_MS = 24 * 60 * 60 * 1000;
const PAGE_SIZE = 20;

const { t } = useI18n();

const visible = ref(true);
const identityMode = ref<"self" | "other">("self");
const canSelectOther = ref(false);
const optionsLoading = ref(true);
const optionsError = ref<string | null>(null);

const members = ref<Array<{ id: string; name: string }>>([]);
const hasMoreMembers = ref(false);
const currentPage = ref(1);
const currentKeyword = ref("");
const searchingMembers = ref(false);
const loadingMoreMembers = ref(false);
const selectedMemberId = ref("");
const selectedMemberName = ref("");

const expirationMode = ref<"7d" | "30d" | "custom" | "permanent">("7d");
const customDate = ref<Date | null>(null);
const validationError = ref<string | null>(null);

const creating = ref(false);
const createError = ref<string | null>(null);
const createdUrl = ref<string | null>(null);

let optionsSeq = 0;

const selfLabel = computed(() => {
  const name = props.currentUserName?.trim();
  return name ? t("share.identitySelfWithName", { name }) : t("share.identitySelf");
});

const effectiveMemberLabel = computed(() => {
  if (identityMode.value === "other") {
    return selectedMemberName.value || t("share.memberFallback");
  }
  return props.currentUserName?.trim() || t("share.identitySelf");
});

const scopeNotice = computed(() => t("share.scopeNotice", { member: effectiveMemberLabel.value }));

const canSubmit = computed(() => {
  if (creating.value || optionsLoading.value || optionsError.value !== null) return false;
  if (identityMode.value === "other" && !selectedMemberId.value) return false;
  if (expirationMode.value === "custom" && !customDate.value) return false;
  return true;
});

watch(selectedMemberId, (id) => {
  if (!id) {
    selectedMemberName.value = "";
    return;
  }
  const match = members.value.find(user => user.id === id);
  if (match) selectedMemberName.value = match.name;
});

watch(expirationMode, () => {
  validationError.value = null;
});

watch(customDate, () => {
  validationError.value = null;
});

async function loadInitialOptions() {
  const seq = ++optionsSeq;
  optionsLoading.value = true;
  optionsError.value = null;
  try {
    const result = await fetchShareLinkOptions({
      applicationId: props.applicationId,
      address: props.startAddress,
      keyword: "",
      page: 1,
      size: PAGE_SIZE,
    });
    if (seq !== optionsSeq) return;
    canSelectOther.value = result.canSelectOther;
    members.value = result.users;
    hasMoreMembers.value = result.hasMore;
    currentPage.value = 1;
    currentKeyword.value = "";
  } catch (error) {
    if (seq !== optionsSeq) return;
    optionsError.value = error instanceof Error ? error.message : String(error);
  } finally {
    if (seq === optionsSeq) optionsLoading.value = false;
  }
}

async function searchMembers(keyword: string) {
  const seq = ++optionsSeq;
  const trimmed = keyword.trim();
  searchingMembers.value = true;
  try {
    const result = await fetchShareLinkOptions({
      applicationId: props.applicationId,
      address: props.startAddress,
      keyword: trimmed,
      page: 1,
      size: PAGE_SIZE,
    });
    if (seq !== optionsSeq) return;
    members.value = result.users;
    hasMoreMembers.value = result.hasMore;
    currentPage.value = 1;
    currentKeyword.value = trimmed;
  } catch (error) {
    if (seq !== optionsSeq) return;
    ElMessage.error(error instanceof Error ? error.message : String(error));
  } finally {
    if (seq === optionsSeq) searchingMembers.value = false;
  }
}

async function loadMoreMembers() {
  if (!hasMoreMembers.value || loadingMoreMembers.value) return;
  const seq = ++optionsSeq;
  const nextPage = currentPage.value + 1;
  loadingMoreMembers.value = true;
  try {
    const result = await fetchShareLinkOptions({
      applicationId: props.applicationId,
      address: props.startAddress,
      keyword: currentKeyword.value,
      page: nextPage,
      size: PAGE_SIZE,
    });
    if (seq !== optionsSeq) return;
    const seen = new Set(members.value.map(user => user.id));
    members.value = [...members.value, ...result.users.filter(user => !seen.has(user.id))];
    hasMoreMembers.value = result.hasMore;
    currentPage.value = nextPage;
  } catch (error) {
    if (seq !== optionsSeq) return;
    ElMessage.error(error instanceof Error ? error.message : String(error));
  } finally {
    if (seq === optionsSeq) loadingMoreMembers.value = false;
  }
}

function isPastDate(date: Date): boolean {
  const todayStart = new Date();
  todayStart.setHours(0, 0, 0, 0);
  return date.getTime() < todayStart.getTime();
}

function resolveExpiresAt(): number | null | "invalid" {
  const now = Date.now();
  if (expirationMode.value === "7d") return now + 7 * DAY_MS;
  if (expirationMode.value === "30d") return now + 30 * DAY_MS;
  if (expirationMode.value === "permanent") return null;
  const target = customDate.value?.getTime();
  if (target === undefined || target <= now) {
    validationError.value = t("share.expirationFutureRequired");
    return "invalid";
  }
  return Math.floor(target);
}

async function submit() {
  if (!canSubmit.value) return;
  validationError.value = null;
  createError.value = null;
  const expiresAt = resolveExpiresAt();
  if (expiresAt === "invalid") return;
  creating.value = true;
  try {
    const created = await createShareLink({
      applicationId: props.applicationId,
      startAddress: props.startAddress,
      ...(identityMode.value === "other" && selectedMemberId.value
        ? { executionUserId: selectedMemberId.value }
        : {}),
      expiresAt,
    });
    createdUrl.value = shareLinkUrl(created.token);
  } catch (error) {
    createError.value = error instanceof Error ? error.message : String(error);
  } finally {
    creating.value = false;
  }
}

async function copyCreatedUrl() {
  if (!createdUrl.value) return;
  if (await copyText(createdUrl.value)) {
    ElMessage.success(t("common.copied"));
  } else {
    ElMessage.warning(t("common.copyFailedManual"));
  }
}

function handleClosed() {
  createdUrl.value = null;
  emit("closed");
}

onMounted(() => {
  void loadInitialOptions();
});
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="t('share.dialogTitle')"
    width="540px"
    append-to-body
    class="share-link-dialog"
    @closed="handleClosed"
  >
    <section v-if="createdUrl" class="share-created" role="status">
      <el-alert type="warning" :closable="false" show-icon :title="t('share.shownOnce')" />
      <div class="share-created-row">
        <code class="share-created-url" data-share-url>{{ createdUrl }}</code>
        <el-button :icon="Copy" @click="copyCreatedUrl">{{ t("common.copy") }}</el-button>
      </div>
      <div class="share-dialog-actions">
        <el-button type="primary" @click="visible = false">{{ t("share.done") }}</el-button>
      </div>
    </section>

    <div v-else class="share-form">
      <div v-if="optionsLoading" class="share-state">{{ t("common.loading") }}</div>
      <div v-else-if="optionsError !== null" class="share-state" role="alert">
        <span>{{ optionsError }}</span>
        <el-button link type="primary" @click="loadInitialOptions">{{ t("common.retry") }}</el-button>
      </div>
      <template v-else>
        <div class="share-field">
          <label class="share-field-label">{{ t("share.identityLabel") }}</label>
          <el-radio-group v-if="canSelectOther" v-model="identityMode" class="share-radio-group">
            <el-radio value="self">{{ selfLabel }}</el-radio>
            <el-radio value="other">{{ t("share.identityOther") }}</el-radio>
          </el-radio-group>
          <p v-else class="share-self-only">{{ selfLabel }}</p>
          <el-select
            v-if="canSelectOther && identityMode === 'other'"
            v-model="selectedMemberId"
            class="share-member-select"
            filterable
            remote
            remote-show-suffix
            :remote-method="searchMembers"
            :loading="searchingMembers"
            :placeholder="t('share.memberPlaceholder')"
            :no-data-text="t('share.noEligibleMembers')"
          >
            <el-option
              v-for="user in members"
              :key="user.id"
              :label="user.name"
              :value="user.id"
            />
            <template v-if="hasMoreMembers" #footer>
              <div class="share-member-footer">
                <el-button
                  link
                  type="primary"
                  size="small"
                  :loading="loadingMoreMembers"
                  @click="loadMoreMembers"
                >
                  {{ t("common.loadMore") }}
                </el-button>
              </div>
            </template>
          </el-select>
        </div>

        <div class="share-field">
          <label class="share-field-label">{{ t("share.expirationLabel") }}</label>
          <el-radio-group v-model="expirationMode" class="share-radio-group">
            <el-radio value="7d">{{ t("share.expiration7Days") }}</el-radio>
            <el-radio value="30d">{{ t("share.expiration30Days") }}</el-radio>
            <el-radio value="custom">{{ t("share.expirationCustom") }}</el-radio>
            <el-radio value="permanent">{{ t("share.expirationPermanent") }}</el-radio>
          </el-radio-group>
          <el-date-picker
            v-if="expirationMode === 'custom'"
            v-model="customDate"
            type="datetime"
            class="share-date-picker"
            :placeholder="t('share.customDatePlaceholder')"
            :disabled-date="isPastDate"
          />
          <p v-if="validationError" class="share-field-error" role="alert">{{ validationError }}</p>
        </div>

        <el-alert
          type="warning"
          :closable="false"
          show-icon
          class="share-scope-notice"
          :title="scopeNotice"
        />

        <p v-if="createError" class="share-field-error" role="alert">{{ createError }}</p>

        <div class="share-dialog-actions">
          <el-button @click="visible = false">{{ t("common.cancel") }}</el-button>
          <el-button type="primary" :loading="creating" :disabled="!canSubmit" @click="submit">
            {{ t("share.create") }}
          </el-button>
        </div>
      </template>
    </div>
  </el-dialog>
</template>

<style scoped>
.share-form,
.share-created {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-md);
}

.share-field {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
}

.share-field-label {
  font-size: var(--text-sm);
  font-weight: var(--font-medium);
  color: var(--el-text-color-primary);
}

.share-radio-group {
  display: flex;
  flex-wrap: wrap;
  gap: var(--spacing-sm);
}

.share-self-only {
  margin: 0;
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
}

.share-member-select,
.share-date-picker {
  width: 100%;
  margin-block-start: var(--spacing-xs);
}

.share-member-footer {
  display: flex;
  justify-content: center;
  padding-block: var(--spacing-xs);
}

.share-scope-notice {
  margin-block-start: var(--spacing-xs);
}

.share-field-error {
  margin: 0;
  color: var(--el-color-danger);
  font-size: var(--text-sm);
}

.share-state {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
  padding: var(--spacing-lg) 0;
  color: var(--el-text-color-secondary);
}

.share-created-row {
  display: flex;
  align-items: center;
  gap: var(--spacing-sm);
}

.share-created-url {
  flex: 1;
  min-width: 0;
  padding: var(--spacing-xs) var(--spacing-sm);
  border-radius: var(--radius-sm);
  background: var(--el-fill-color-light);
  font-family: var(--font-mono);
  font-size: var(--text-sm);
  word-break: break-all;
  user-select: all;
}

.share-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: var(--spacing-sm);
  margin-block-start: var(--spacing-xs);
}
</style>
