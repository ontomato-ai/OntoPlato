/**
 * 本体操作相关的 composable
 * 包含对象、属性、关系、域的 CRUD 操作
 */
import { ref } from 'vue'
import { message } from 'ant-design-vue'
import { ontology } from '@/api'
import { t } from '@/i18n'
import { relationshipSaveFeedback } from '../relationshipValidation.js'


export function useOntologyOperations(currentProjectId, currentOntologyId, ontologyStore) {
  const savingObject = ref(false)
  const savingAttribute = ref(false)
  const savingRelation = ref(false)
  const savingDomain = ref(false)

  async function ensureOntologyWorkspace() {
    if (!currentProjectId.value) {
      throw new Error(t('缺少项目信息'))
    }
    if (currentOntologyId.value) {
      return currentOntologyId.value
    }
    const response = await ontology.ensureWorkspace(currentProjectId.value)
    const payload = response?.data || response || {}
    const ontologyId = payload.id
    if (!ontologyId) {
      throw new Error(t('无法创建本体工作副本'))
    }
    await ontologyStore.fetchModel(String(currentProjectId.value), String(ontologyId))
    return String(ontologyId)
  }

  async function resolveOntologyId() {
    return currentOntologyId.value || await ensureOntologyWorkspace()
  }

  // ========== 对象操作 ==========
  async function createClass(classData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingObject.value = true
      const ontologyId = await resolveOntologyId()
      await ontology.createClass(
        currentProjectId.value,
        ontologyId,
        classData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('对象创建成功'))
      return true
    } catch (error) {
      console.error('Failed to create class:', error)
      message.error(error.response?.data?.detail || t('对象创建失败'))
      return false
    } finally {
      savingObject.value = false
    }
  }

  async function updateClass(className, classData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingObject.value = true
      const ontologyId = await resolveOntologyId()
      await ontology.updateClass(
        currentProjectId.value,
        ontologyId,
        className,
        classData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('对象更新成功'))
      return true
    } catch (error) {
      console.error('Failed to update class:', error)
      message.error(error.response?.data?.detail || t('对象更新失败'))
      return false
    } finally {
      savingObject.value = false
    }
  }

  async function deleteClass(className) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      const ontologyId = await resolveOntologyId()
      const result = await ontology.deleteClass(currentProjectId.value, ontologyId, className)
      if (Number(result?.deleted ?? 1) <= 0) {
        message.warning(t('对象不存在或已被删除'))
        return false
      }
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('对象删除成功'))
      return true
    } catch (error) {
      console.error('Failed to delete class:', error)
      message.error(error.response?.data?.detail || t('对象删除失败'))
      return false
    }
  }

  // ========== 属性操作 ==========
  async function createAttribute(className, attributeData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingAttribute.value = true
      const ontologyId = await resolveOntologyId()
      await ontology.createAttribute(
        currentProjectId.value,
        ontologyId,
        className,
        attributeData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('属性创建成功'))
      return true
    } catch (error) {
      console.error('Failed to create attribute:', error)
      message.error(error.response?.data?.detail || t('属性创建失败'))
      return false
    } finally {
      savingAttribute.value = false
    }
  }

  async function updateAttribute(className, attributeName, attributeData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingAttribute.value = true
      const ontologyId = await resolveOntologyId()
      const result = await ontology.updateAttribute(
        currentProjectId.value,
        ontologyId,
        className,
        attributeName,
        attributeData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('属性更新成功'))
      // 返回后端透传的属性变更影响（失效规则数 / 自动映射数），供调用方决定是否弹「局部更新」确认框。
      return {
        ok: true,
        invalidatedRuleVersions: Number(result?.invalidated_rule_versions || 0),
        autoMappingCount: Number(result?.auto_mapping_count || 0),
      }
    } catch (error) {
      console.error('Failed to update attribute:', error)
      message.error(error.response?.data?.detail || t('属性更新失败'))
      return false
    } finally {
      savingAttribute.value = false
    }
  }

  async function deleteAttribute(className, attributeName) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      const ontologyId = await resolveOntologyId()
      await ontology.deleteAttribute(
        currentProjectId.value,
        ontologyId,
        className,
        attributeName
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('属性删除成功'))
      return true
    } catch (error) {
      console.error('Failed to delete attribute:', error)
      message.error(error.response?.data?.detail || t('属性删除失败'))
      return false
    }
  }

  // ========== 关系操作 ==========
  async function createRelation(relationData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingRelation.value = true
      const ontologyId = await resolveOntologyId()
      const saved = await ontology.createRelation(
        currentProjectId.value,
        ontologyId,
        relationData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      const feedback = relationshipSaveFeedback(saved, t)
      if (feedback) {
        message.warning(feedback, 8)
      } else {
        message.success(t('关系创建成功'))
      }
      return saved
    } catch (error) {
      console.error('Failed to create relation:', error)
      message.error(error.response?.data?.detail || t('关系创建失败'))
      return false
    } finally {
      savingRelation.value = false
    }
  }

  async function updateRelation(relationId, relationData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingRelation.value = true
      const ontologyId = await resolveOntologyId()
      const saved = await ontology.updateRelation(
        currentProjectId.value,
        ontologyId,
        relationId,
        relationData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      const feedback = relationshipSaveFeedback(saved, t)
      if (feedback) {
        message.warning(feedback, 8)
      } else {
        message.success(t('关系更新成功'))
      }
      return saved
    } catch (error) {
      console.error('Failed to update relation:', error)
      message.error(error.response?.data?.detail || t('关系更新失败'))
      return false
    } finally {
      savingRelation.value = false
    }
  }

  async function deleteRelation(relationId) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      const ontologyId = await resolveOntologyId()
      const result = await ontology.deleteRelation(currentProjectId.value, ontologyId, relationId)
      if (Number(result?.deleted ?? 1) <= 0) {
        message.warning(t('关系不存在或已被删除'))
        return false
      }
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('关系删除成功'))
      return true
    } catch (error) {
      console.error('Failed to delete relation:', error)
      message.error(error.response?.data?.detail || t('关系删除失败'))
      return false
    }
  }

  // ========== 域操作 ==========
  async function createDomain(domainData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingDomain.value = true
      const ontologyId = await resolveOntologyId()
      await ontology.createDomain(currentProjectId.value, ontologyId, domainData)
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('域创建成功'))
      return true
    } catch (error) {
      console.error('Failed to create domain:', error)
      message.error(error.response?.data?.detail || t('域创建失败'))
      return false
    } finally {
      savingDomain.value = false
    }
  }

  async function updateDomain(domainId, domainData) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      savingDomain.value = true
      const ontologyId = await resolveOntologyId()
      await ontology.updateDomain(
        currentProjectId.value,
        ontologyId,
        domainId,
        domainData
      )
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('域更新成功'))
      return true
    } catch (error) {
      console.error('Failed to update domain:', error)
      message.error(error.response?.data?.detail || t('域更新失败'))
      return false
    } finally {
      savingDomain.value = false
    }
  }

  async function deleteDomain(domainId) {
    if (!currentProjectId.value) {
      message.error(t('缺少项目信息'))
      return false
    }

    try {
      const ontologyId = await resolveOntologyId()
      await ontology.deleteDomain(currentProjectId.value, ontologyId, domainId)
      await ontologyStore.fetchModel(
        String(currentProjectId.value),
        String(ontologyId)
      )
      message.success(t('域删除成功'))
      return true
    } catch (error) {
      console.error('Failed to delete domain:', error)
      message.error(error.response?.data?.detail || t('域删除失败'))
      return false
    }
  }

  return {
    // 状态
    savingObject,
    savingAttribute,
    savingRelation,
    savingDomain,
    ensureOntologyWorkspace,

    // 对象操作
    createClass,
    updateClass,
    deleteClass,

    // 属性操作
    createAttribute,
    updateAttribute,
    deleteAttribute,

    // 关系操作
    createRelation,
    updateRelation,
    deleteRelation,

    // 域操作
    createDomain,
    updateDomain,
    deleteDomain
  }
}
