<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import { ElMessage } from "element-plus";
import { AlertTriangle, Plus } from "lucide-vue-next";
import { useI18n } from "vue-i18n";
import { usePageActions } from "@ontomato/platform-shell";
import type { AccountSummary } from "../api";
import { usePlatformAdminApi } from "../context";
import CopyableId from "../components/CopyableId.vue";
import { isDomainDeleteConfirmed } from "./delete-confirm";
import { submitWithEncryptedPassword } from "./reset-password";

interface Domain {
  id: string;
  name: string;
  description?: string;
  /** 该域的内置账号，可能没有，也可能有多个。 */
  admins: AccountSummary[];
}

const { t } = useI18n();
// Creating a domain is the page's own action, in the console's header.
usePageActions(() => ({
  actions: [{ id: "create", label: t("superAdmin.createDomain"), icon: Plus, primary: true, onClick: () => openCreate() }],
}));
const adminApi = usePlatformAdminApi();

const loading = ref(false);
const domains = ref<Domain[]>([]);

const domainForm = reactive({
  visible: false,
  editingId: "",
  name: "",
  description: "",
  adminLoginCode: "",
  adminPassword: "",
  saving: false,
});

const deleteForm = reactive({
  visible: false,
  target: null as Domain | null,
  input: "",
  deleting: false,
});

const canSubmitDomain = computed(
  () =>
    !!domainForm.name.trim() &&
    (!!domainForm.editingId || (!!domainForm.adminLoginCode.trim() && !!domainForm.adminPassword.trim()))
);

const canSubmitDelete = computed(
  () => !!deleteForm.target && isDomainDeleteConfirmed(deleteForm.input, deleteForm.target.name)
);

async function loadDomains() {
  loading.value = true;
  try {
    const res = await adminApi.listDomainsWithAdmins();
    domains.value = res.data || [];
  } catch (e: any) {
    ElMessage.error(e.message || t("admin.requestFailed"));
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  Object.assign(domainForm, {
    visible: true,
    editingId: "",
    name: "",
    description: "",
    adminLoginCode: "",
    adminPassword: "",
  });
}

function openEdit(row: Domain) {
  Object.assign(domainForm, {
    visible: true,
    editingId: row.id,
    name: row.name,
    description: row.description || "",
    adminLoginCode: "",
    adminPassword: "",
  });
}

async function submitDomain() {
  domainForm.saving = true;
  try {
    if (domainForm.editingId) {
      await adminApi.saveDomain(domainForm);
    } else {
      await submitWithEncryptedPassword(t, adminApi, domainForm.adminPassword, (encryptedPassword) =>
        adminApi.saveDomain({
          editingId: "",
          name: domainForm.name,
          description: domainForm.description,
          adminLoginCode: domainForm.adminLoginCode,
          adminPassword: encryptedPassword,
        })
      );
    }
    domainForm.visible = false;
    domainForm.adminPassword = "";
    ElMessage.success(t("common.success"));
    await loadDomains();
  } catch (e: any) {
    ElMessage.error(e.message || t("admin.requestFailed"));
  } finally {
    domainForm.saving = false;
  }
}

function openDelete(row: Domain) {
  Object.assign(deleteForm, { visible: true, target: row, input: "" });
}

async function submitDelete() {
  if (!deleteForm.target) return;
  deleteForm.deleting = true;
  try {
    await adminApi.deleteDomain(deleteForm.target.id);
    deleteForm.visible = false;
    ElMessage.success(t("common.deleted"));
    await loadDomains();
  } catch (e: any) {
    ElMessage.error(e.message || t("admin.requestFailed"));
  } finally {
    deleteForm.deleting = false;
  }
}

onMounted(loadDomains);
</script>

<template>
  <section class="admin-card">

    <el-table
      v-loading="loading"
      :data="domains"
      class="admin-table"
      :empty-text="t('common.noData')"
    >
      <el-table-column prop="id" label="ID" width="240">
        <template #default="{ row }">
          <CopyableId :value="row.id" />
        </template>
      </el-table-column>
      <el-table-column prop="name" :label="t('superAdmin.domainName')" min-width="160">
        <template #default="{ row }">
          <span class="domain-name">{{ row.name }}</span>
        </template>
      </el-table-column>
      <el-table-column
        prop="description"
        :label="t('common.description')"
        min-width="240"
        show-overflow-tooltip
      >
        <template #default="{ row }">
          <span v-if="row.description">{{ row.description }}</span>
          <span v-else class="cell-placeholder">—</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('superAdmin.domainAdmins')" min-width="280">
        <template #default="{ row }">
          <ul v-if="row.admins.length" class="domain-admins">
            <li v-for="admin in row.admins" :key="admin.id" class="domain-admin">
              <span class="admin-login">{{ admin.loginCode }}</span>
              <span v-if="admin.userName !== admin.loginCode" class="admin-name">{{ admin.userName }}</span>
              <CopyableId :value="admin.id" />
            </li>
          </ul>
          <span v-else class="cell-placeholder">—</span>
        </template>
      </el-table-column>
      <el-table-column :label="t('common.operation')" width="160" fixed="right">
        <template #default="{ row }">
          <el-button link type="primary" @click="openEdit(row)">
            {{ t("common.edit") }}
          </el-button>
          <el-button link type="danger" @click="openDelete(row)">
            {{ t("common.delete") }}
          </el-button>
        </template>
      </el-table-column>
    </el-table>
  </section>

  <el-dialog
    v-model="domainForm.visible"
    :title="domainForm.editingId ? t('superAdmin.editDomain') : t('superAdmin.createDomain')"
    class="admin-dialog"
    width="480px"
  >
    <el-form class="admin-form" label-position="top">
      <el-form-item :label="t('superAdmin.domainName')">
        <el-input v-model="domainForm.name" />
      </el-form-item>
      <el-form-item :label="t('common.description')">
        <el-input v-model="domainForm.description" type="textarea" :rows="2" />
      </el-form-item>
      <el-form-item v-if="!domainForm.editingId" :label="t('superAdmin.adminLoginCode')">
        <el-input v-model="domainForm.adminLoginCode" />
      </el-form-item>
      <el-form-item v-if="!domainForm.editingId" :label="t('superAdmin.adminPassword')">
        <el-input
          v-model="domainForm.adminPassword"
          type="password"
          show-password
          autocomplete="new-password"
        />
        <p class="form-hint">{{ t("superAdmin.adminPasswordHint") }}</p>
      </el-form-item>
    </el-form>
    <template #footer>
      <div class="dialog-footer">
        <el-button @click="domainForm.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button
          type="primary"
          :disabled="!canSubmitDomain"
          :loading="domainForm.saving"
          @click="submitDomain"
        >
          {{ t("common.ok") }}
        </el-button>
      </div>
    </template>
  </el-dialog>

  <el-dialog
    v-model="deleteForm.visible"
    :title="t('common.delete')"
    class="admin-dialog"
    width="480px"
  >
    <div class="delete-callout">
      <el-icon class="callout-icon"><AlertTriangle :size="16" /></el-icon>
      <span>{{ t("superAdmin.deleteWarning") }}</span>
    </div>
    <p class="delete-hint">
      {{ t("superAdmin.deleteConfirmHint", { name: deleteForm.target?.name }) }}
    </p>
    <el-input v-model="deleteForm.input" :placeholder="t('superAdmin.domainName')" />
    <template #footer>
      <div class="dialog-footer">
        <el-button @click="deleteForm.visible = false">{{ t("common.cancel") }}</el-button>
        <el-button
          type="danger"
          :disabled="!canSubmitDelete"
          :loading="deleteForm.deleting"
          @click="submitDelete"
        >
          {{ t("common.delete") }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.domain-name {
  font-weight: var(--font-medium);
  color: var(--el-text-color-primary);
}

.domain-admins {
  display: flex;
  flex-direction: column;
  gap: var(--spacing-xs);
  margin: 0;
  padding: 0;
  list-style: none;
}

.domain-admin {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--spacing-sm);
}

.admin-login {
  color: var(--el-text-color-primary);
}

.admin-name {
  color: var(--el-text-color-secondary);
}

.cell-placeholder {
  color: var(--el-text-color-placeholder);
}

.form-hint {
  margin: var(--spacing-xs) 0 0;
  color: var(--el-text-color-secondary);
  font-size: var(--text-xs);
  line-height: var(--leading-normal);
}

.delete-callout {
  display: flex;
  align-items: flex-start;
  gap: var(--spacing-sm);
  padding: var(--spacing-md);
  border-radius: var(--radius-lg);
  background: var(--el-color-danger-light-9);
  color: var(--el-color-danger);
  font-size: var(--text-sm);
  line-height: var(--leading-normal);
}

.callout-icon {
  margin-top: 2px;
}

.delete-hint {
  margin: var(--spacing-lg) 0 var(--spacing-sm);
  color: var(--el-text-color-regular);
  font-size: var(--text-sm);
}
</style>
