export function createWorkbenchOntologyTreeActions(context = {}) {
  const {
    graphCanvasRef,
    getTreeNodeType,
    openRightContextPanel,
    openWorkbenchAttributeEditor,
    resolveTreeSlotNode,
    selectTreeNode,
  } = context

  function currentGraphCanvas() {
    return graphCanvasRef?.value || null
  }

  function isOntologyActionNode(node = {}) {
    const data = resolveTreeSlotNode(node)
    const type = data.nodeType || data.dataRef?.nodeType || getTreeNodeType(data)
    if (data.nodeType === 'ontology-domain') return true
    if (data.nodeType === 'ontology-object') return true
    if (data.nodeType === 'ontology-attribute') return true
    if (data.nodeType === 'ontology-relation-group') return true
    if (data.nodeType === 'ontology-relation') return true
    return [
      'ontology-domain',
      'ontology-object',
      'ontology-attribute',
      'ontology-relation-group',
      'ontology-relation',
    ].includes(type)
  }

  function handleOntologyTreeRowAction(action, node, event) {
    event?.stopPropagation?.()
    if (action === 'create-domain' && !node) {
      currentGraphCanvas()?.openCreateDomain?.()
      return
    }
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    if (action === 'view') {
      handleViewOntologyFromTree(data)
      return
    }
    if (action === 'create') {
      handleCreateOntologyFromTree(data)
      return
    }
    if (action === 'create-domain') {
      handleCreateDomainFromTree(data)
      return
    }
    if (action === 'create-attribute') {
      handleCreateAttributeFromTree(data)
      return
    }
    if (action === 'edit-domain') {
      handleEditDomainFromTree(data)
      return
    }
    if (action === 'delete-domain') {
      handleDeleteDomainFromTree(data)
      return
    }
    if (action === 'edit') {
      handleEditOntologyFromTree(data)
      return
    }
    if (action === 'edit-attribute') {
      handleEditAttributeFromTree(data)
      return
    }
    if (action === 'delete') {
      handleDeleteOntologyFromTree(data)
      return
    }
    if (action === 'delete-attribute') {
      handleDeleteAttributeFromTree(data)
    }
  }

  function handleCreateDomainFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key || data.nodeType !== 'ontology-domain') return
    selectTreeNode(data)
    currentGraphCanvas()?.openCreateDomain?.(
      data.domainKey
      || data.payload?.id
      || data.payload?.domain_key
      || data.payload?.domain_id,
    )
  }

  function handleEditDomainFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key || data.nodeType !== 'ontology-domain') return
    selectTreeNode(data)
    currentGraphCanvas()?.openEditDomain?.(data.payload || data)
  }

  function handleDeleteDomainFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key || data.nodeType !== 'ontology-domain') return
    selectTreeNode(data)
    currentGraphCanvas()?.deleteDomain?.(data.payload || data)
  }

  function handleViewOntologyFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    selectTreeNode(data)
    openRightContextPanel('detail')
  }

  function handleCreateOntologyFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    selectTreeNode(data)
    // 域上创建对象直接弹创建对象弹框，不打开右侧详情浮框（域详情与树内容重复）
    if (data.nodeType === 'ontology-domain') {
      currentGraphCanvas()?.openCreateObject?.({
        domain: data.domainKey || data.payload?.domain_key || '',
        domain_id: data.domainKey || data.payload?.domain_key || '',
      })
      return
    }
    openRightContextPanel('detail')
    if (data.nodeType === 'ontology-relation-group') {
      currentGraphCanvas()?.openCreateRelation?.({})
    }
  }

  function handleCreateAttributeFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key || data.nodeType !== 'ontology-object') return
    selectTreeNode(data)
    openRightContextPanel('detail')
    // 与右侧对象浮框中属性行的「编辑」保持一致：新建也统一走居中属性编辑弹框
    // （基础信息里直接含字段映射 + 约束与生成规格），映射随属性一起保存。
    if (typeof openWorkbenchAttributeEditor === 'function') {
      openWorkbenchAttributeEditor(data, {
        create: true,
        objectName: String(data.payload?.class_name || data.className || data.title || '').trim(),
      })
      return
    }
    currentGraphCanvas()?.openCreateAttribute?.(data)
  }

  function handleEditOntologyFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    selectTreeNode(data)
    openRightContextPanel('detail')
    if (data.nodeType === 'ontology-object') {
      currentGraphCanvas()?.openEditObject?.(data.payload)
      return
    }
    if (data.nodeType === 'ontology-relation') {
      currentGraphCanvas()?.openEditRelation?.(data.payload)
    }
  }

  function handleEditAttributeFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key || data.nodeType !== 'ontology-attribute') return
    selectTreeNode(data)
    // 与右侧对象浮框中属性行的「编辑」保持一致：统一走居中的属性编辑弹框
    // （基础信息 + 约束与生成规格），不再弹各自的 AttributeModal 或侧边抽屉。
    if (typeof openWorkbenchAttributeEditor === 'function') {
      openWorkbenchAttributeEditor(data)
      return
    }
    currentGraphCanvas()?.openEditAttribute?.(data)
  }

  function handleDeleteOntologyFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key) return
    selectTreeNode(data)
    if (data.nodeType === 'ontology-object') {
      currentGraphCanvas()?.deleteObject?.(data.payload)
      return
    }
    if (data.nodeType === 'ontology-relation') {
      currentGraphCanvas()?.deleteRelation?.(data.payload)
    }
  }

  function handleDeleteAttributeFromTree(node) {
    const data = resolveTreeSlotNode(node)
    if (!data?.key || data.nodeType !== 'ontology-attribute') return
    selectTreeNode(data)
    currentGraphCanvas()?.deleteAttribute?.(data)
  }

  return {
    handleCreateAttributeFromTree,
    handleCreateDomainFromTree,
    handleCreateOntologyFromTree,
    handleDeleteDomainFromTree,
    handleDeleteOntologyFromTree,
    handleEditDomainFromTree,
    handleEditAttributeFromTree,
    handleEditOntologyFromTree,
    handleDeleteAttributeFromTree,
    handleOntologyTreeRowAction,
    handleViewOntologyFromTree,
    isOntologyActionNode,
  }
}
