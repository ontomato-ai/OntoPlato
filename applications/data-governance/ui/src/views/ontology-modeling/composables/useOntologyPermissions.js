/**
 * 本体权限检查 composable
 * 接入 authzStore 真实权限判断，基于项目级 + 域级权限
 */
import { computed } from 'vue'
import { useProjectStore } from '@/stores/project'
import { t } from '@/i18n'


// 权限码常量
const PERM = {
  VIEW: 'ontology.view',
  EDIT: 'ontology.edit',
  MODEL_EDIT: 'ontology.model.edit',
  GENERATE: 'ontology.generate',
  PUBLISH: 'ontology.publish',
  ROLLBACK: 'ontology.rollback',
}

export function useOntologyPermissions(authzStore, ontologyData, selectedNode) {
  const projectStore = useProjectStore()
  const projectId = computed(() => projectStore.currentProjectId)

  // 辅助：检查项目级权限
  function hasPerm(code) {
    if (!projectId.value) return false
    return authzStore.hasProjectPermission(projectId.value, code)
  }

  // 辅助：检查是否为超级管理员（唯一口径：authzStore.isSuperuser，
  // 与后端 user.is_superuser 豁免一致；不再用 system.user.manage 角色做代理）
  function isSuperuser() {
    return Boolean(authzStore.isSuperuser)
  }

  // 查看本体
  const canViewOntology = computed(() => isSuperuser() || hasPerm(PERM.VIEW))

  // 编辑本体结构（增删类/关系/属性）
  const canEditOntologyStructure = computed(() => isSuperuser() || hasPerm(PERM.EDIT))

  // 创建域对象
  const canCreateAnyDomainObject = computed(() => isSuperuser() || hasPerm(PERM.MODEL_EDIT))

  // 编辑选中的类
  const canEditSelectedClass = computed(() => isSuperuser() || hasPerm(PERM.MODEL_EDIT))

  // 克隆为草稿
  const canCloneCurrentOntologyAsDraft = computed(() => isSuperuser() || hasPerm(PERM.EDIT))

  // 发布版本
  const canPublishVersion = computed(() => isSuperuser() || hasPerm(PERM.PUBLISH))

  // 触发建模（AI 生成）
  const canTriggerModeling = computed(() => isSuperuser() || hasPerm(PERM.GENERATE))

  // 删除类
  function canDeleteClass() {
    return isSuperuser() || hasPerm(PERM.EDIT)
  }

  // 禁用原因
  function getStructureEditDisabledReason() {
    if (canEditOntologyStructure.value) return ''
    return t('当前角色无"编辑本体"权限')
  }

  function getCreateObjectDisabledReason() {
    if (canCreateAnyDomainObject.value) return ''
    return t('当前角色无"编辑本体模型"权限')
  }

  function getClassEditDisabledReason() {
    if (canEditSelectedClass.value) return ''
    return t('当前角色无"编辑本体模型"权限')
  }

  function getDomainEditDisabledReason() {
    if (canEditOntologyStructure.value) return ''
    return t('当前角色无"编辑本体"权限')
  }

  function getCloneCurrentOntologyAsDraftDisabledReason() {
    if (canCloneCurrentOntologyAsDraft.value) return ''
    return t('当前角色无"编辑本体"权限')
  }

  function getPublishVersionDisabledReason() {
    if (canPublishVersion.value) return ''
    return t('当前角色无"发布本体"权限')
  }

  function getDeleteClassDisabledReason() {
    if (canDeleteClass()) return ''
    return t('当前角色无"编辑本体"权限')
  }

  function getTriggerModelingDisabledReason() {
    if (canTriggerModeling.value) return ''
    return t('当前角色无"生成本体"权限')
  }

  return {
    canViewOntology,
    canEditOntologyStructure,
    canCreateAnyDomainObject,
    canEditSelectedClass,
    canCloneCurrentOntologyAsDraft,
    canPublishVersion,
    canTriggerModeling,
    canDeleteClass,
    getStructureEditDisabledReason,
    getCreateObjectDisabledReason,
    getClassEditDisabledReason,
    getDomainEditDisabledReason,
    getCloneCurrentOntologyAsDraftDisabledReason,
    getPublishVersionDisabledReason,
    getDeleteClassDisabledReason,
    getTriggerModelingDisabledReason,
  }
}
