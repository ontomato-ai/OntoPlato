<script setup lang="ts">
import { onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { useI18n } from "vue-i18n";
import type { GlobalAccount } from "../api";
import { usePlatformAdminApi } from "../context";
import { promptPasswordReset } from "./reset-password";

const { t } = useI18n();
const adminApi = usePlatformAdminApi();

const keyword = ref("");
const accounts = ref<GlobalAccount[]>([]);
const total = ref(0);
const pageNum = ref(1);
const pageSize = ref(20);
const loading = ref(false);

async function loadAccounts() {
  loading.value = true;
  try {
    const res = await adminApi.searchGlobalAccounts(keyword.value.trim(), pageNum.value, pageSize.value);
    accounts.value = res.data.data;
    total.value = res.data.totalRows;
  } catch (e: any) {
    ElMessage.error(e.message || t("admin.requestFailed"));
  } finally {
    loading.value = false;
  }
}

function search() {
  pageNum.value = 1;
  loadAccounts();
}

function changePage(page: number) {
  pageNum.value = page;
  loadAccounts();
}

function changePageSize(size: number) {
  pageSize.value = size;
  search();
}

function resetPassword(row: GlobalAccount) {
  promptPasswordReset(
    t,
    adminApi,
    row.id,
    t("hotData.enterPassword", { name: row.loginCode }),
    t("hotData.resetPassword")
  );
}

async function deleteAccount(row: GlobalAccount) {
  try {
    await ElMessageBox.confirm(
      t("domainAccess.deleteGlobalConfirm", { name: row.loginCode }),
      t("domainAccess.deleteGlobal"),
      { type: "warning" }
    );
    await adminApi.deleteGlobalAccount(row.id);
    ElMessage.success(t("common.deleted"));
    await loadAccounts();
  } catch (error: any) {
    if (error !== "cancel" && error !== "close")
      ElMessage.error(error.message || t("admin.requestFailed"));
  }
}

onMounted(loadAccounts);
</script>

<template>
  <section class="admin-card">
    <p class="form-hint">{{ t("domainAccess.globalDeleteHint") }}</p>
    <div class="account-search">
      <el-input
        v-model="keyword"
        :placeholder="t('superAdmin.accountSearchPlaceholder')"
        clearable
        @keyup.enter="search"
      />
      <el-button :loading="loading" @click="search">{{ t("common.query") }}</el-button>
    </div>

    <el-table v-loading="loading" :data="accounts" class="admin-table" :empty-text="t('common.noData')">
      <el-table-column prop="loginCode" :label="t('user.loginCode')" min-width="160" />
      <el-table-column prop="userName" :label="t('hotData.name')" min-width="140" />
      <el-table-column :label="t('superAdmin.accountDomains')" min-width="240">
        <template #default="{ row }">
          <template v-if="row.domains.length">
            <el-tag v-for="domain in row.domains" :key="domain.id" class="domain-tag" size="small">
              {{ domain.name }}
            </el-tag>
          </template>
          <span v-else class="cell-placeholder">{{ t("superAdmin.noDomain") }}</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.operation')" width="200" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="resetPassword(row)">
            {{ t("hotData.resetPassword") }}
          </el-button>
          <el-button link type="danger" @click="deleteAccount(row)">
            {{ t("domainAccess.deleteGlobal") }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>

    <el-pagination
      class="account-pagination"
      background
      layout="prev, pager, next, ->, total, sizes"
      :current-page="pageNum"
      :page-size="pageSize"
      :page-sizes="[10, 20, 50]"
      :total="total"
      @current-change="changePage"
      @size-change="changePageSize"
    />
  </section>
</template>

<style scoped>
.form-hint {
  margin: 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
}

.account-search {
  display: flex;
  gap: var(--spacing-sm);
  max-width: 480px;
  margin: var(--spacing-lg) 0;
}

.domain-tag + .domain-tag {
  margin-left: var(--spacing-xs);
}

.cell-placeholder {
  color: var(--el-text-color-placeholder);
}

.account-pagination {
  margin-top: var(--spacing-lg);
}
</style>
