<script setup>
import { computed, onMounted, ref } from 'vue'
import { message, Modal } from 'ant-design-vue'
import { DownloadOutlined, InboxOutlined } from '@ant-design/icons-vue'
import api from '@/api'
import { invalidatePluginManifestCache } from '@/utils/pluginEntries'
import { resolvePluginPackageGroups } from '@/utils/pluginPackageGroups'
import { useUserStore } from '@/stores/user'
import { formatAppDateTime } from '@/utils/time.js'
import { t } from '@/i18n'

const LICENSE_PLUGIN_NAME = 'builtin.product_license'
const LICENSE_PLUGIN_ADMIN_USERNAME = 'license_admin'
const DEFAULT_PLUGIN_PACKAGE_MAX_BYTES = 50 * 1024 * 1024

const userStore = useUserStore()
const plugins = ref([])
// 版本库按插件分组（后端 /v1/plugins/packages 的 plugin_packages），每个分组带 active_version 与 versions[]
const pluginPackages = ref([])
const targetPlugins = ref([])
const syncExtensions = ref([])
const loading = ref(false)
const uploading = ref(false)
const uploadModalOpen = ref(false)
const downloadingTemplate = ref(false)
const downloadingManual = ref(false)
const selectedPluginFile = ref(null)
const selectedPluginFileList = ref([])
const maxPluginPackageBytes = ref(DEFAULT_PLUGIN_PACKAGE_MAX_BYTES)
// 上传时可指定插件稳定身份（plugin.json 的 name），从某个插件点「上传新版本」时预填
const uploadPluginName = ref('')
const versionModalOpen = ref(false)
const selectedPackageGroup = ref(null)
// 版本操作互斥键：`activate:插件名:版本` / `download:...` / `delete:...` / `delete-plugin:插件名`
const packageActionLoading = ref('')
const registeringRemote = ref(false)
const registeringDataSync = ref(false)
const remoteBaseUrl = ref('')

const pluginTypeLabels = {
  host_plugin: t('主服务插件'),
  connector: t('连接器插件'),
  remote_service: t('独立服务插件'),
  external_package: t('外部安装插件'),
  target_sink: t('同步目标插件'),
  data_sync_target: t('数据同步目标插件'),
  data_sync_extension: t('数据同步扩展插件'),
}

// 独立服务插件可能仅「期望启用」但健康检查不可达（runtime_active=false），不计入运行中
const enabledCount = computed(() => displayPlugins.value.filter(item => item.enabled && item.runtime_active !== false
  && item.service_enabled !== false && item.driver?.installed !== false
  && (!item.__dataSyncExtension || item.runtime_available)).length)
const hostPluginCount = computed(() => plugins.value.filter(item => normalizePluginType(item) === 'host_plugin').length)
const remoteCount = computed(() => plugins.value.filter(item => normalizePluginType(item) === 'remote_service').length)
const pluginPackageLimitLabel = computed(() => formatByteLimit(maxPluginPackageBytes.value))
const displayPlugins = computed(() => [
  ...plugins.value,
  ...targetPlugins.value.map((item) => ({
    ...item,
    __dataSyncTarget: true,
    name: item.name || `target.${item.target_type}`,
    display_name: item.display_name || item.target_label || item.target_type,
    plugin_type: 'data_sync_target',
    source: item.service_name ? 'remote' : 'builtin',
  })),
  ...syncExtensions.value.map((item) => ({
    ...item,
    __dataSyncExtension: true,
    plugin_type: 'data_sync_extension',
    name: item.name || 'sync.script_dag',
    display_name: item.display_name || 'DAG 脚本执行插件',
    source: 'uploaded',
  })),
])

function formatDate(timestamp) {
  return timestamp ? formatAppDateTime(Number(timestamp) * 1000) : '-'
}

function formatSize(size) {
  if (!size) return '0 B'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(1)} MB`
}

function formatByteLimit(size) {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${Number((size / 1024).toFixed(1))} KiB`
  return `${Number((size / 1024 / 1024).toFixed(1))} MiB`
}

function statusText(plugin) {
  // 加载失败（包损坏、没暴露 Plugin 类、import 期抛错）：必须显眼，
  // 否则运维只看到"未加载"，不知道该删哪个包。
  if (plugin?.load_error) return t('加载失败')
  // 版本库里还留着、但运行目录已经没有的外部插件：它没真正安装，
  // 状态必须说清楚是"未安装"，否则会被当成"已停用"而找不到清理入口。
  if (plugin?.source === 'external' && plugin.installed === false) return t('未安装')
  if (!plugin.state_enabled) return t('已停用')
  if (normalizePluginType(plugin) === 'remote_service' && plugin.service_reachable === false) {
    return t('服务不可达')
  }
  if (plugin.enabled) return t('运行中')
  if (!plugin.configured) return t('未配置')
  if (!plugin.loaded) return t('未加载')
  return t('未启用')
}

function statusClass(plugin) {
  if (plugin?.__dataSyncExtension) {
    if (!plugin.installed || !plugin.enabled) return 'muted'
    return plugin.runtime_available ? 'ok' : 'warn'
  }
  if (plugin?.load_error) return 'warn'
  if (plugin?.source === 'external' && plugin.installed === false) return 'muted'
  if (!plugin.state_enabled) return 'muted'
  if (normalizePluginType(plugin) === 'remote_service' && plugin.service_reachable === false) return 'warn'
  if (plugin.enabled) return 'ok'
  if (!plugin.loaded) return 'warn'
  return 'muted'
}

function normalizePluginType(plugin) {
  if (plugin?.__dataSyncTarget) return 'data_sync_target'
  if (plugin?.__dataSyncExtension) return 'data_sync_extension'
  if (plugin?.runtime === 'remote_service' || plugin?.source === 'remote') return 'remote_service'
  if (plugin?.source === 'external') return plugin.plugin_type || plugin.plugin_category || 'external_package'
  if ((plugin?.extension_points || []).includes('data_access.connector')) return 'connector'
  return plugin?.plugin_type || plugin?.plugin_category || 'host_plugin'
}

function pluginTypeText(plugin) {
  const type = normalizePluginType(plugin)
  if (plugin?.source === 'external' && type !== 'external_package') {
    return t('{0} / 外部安装', [pluginTypeLabels[type] || type])
  }
  return pluginTypeLabels[type] || type
}

const isLicensePluginAdmin = computed(() => userStore.userInfo?.username === LICENSE_PLUGIN_ADMIN_USERNAME)

function isLicensePlugin(plugin) {
  return plugin?.name === LICENSE_PLUGIN_NAME
}

function canTogglePlugin(plugin) {
  return !isLicensePlugin(plugin) || isLicensePluginAdmin.value
}

function pluginToggleDisabledReason(plugin) {
  if (isLicensePlugin(plugin) && !isLicensePluginAdmin.value) {
    return t('只有授权插件管理员可以操作授权插件')
  }
  return ''
}

/**
 * 插件包上传 / 版本管理 / 删除，以及目标插件启停，后端都是超级管理员接口
 * （`get_plugin_operator`：superuser 或 license_admin）。非超管点了只会 403，
 * 所以前端直接收敛入口 —— 用户不需要知道内部权限实现（2026-10-16）。
 */
const canManagePluginPackages = computed(() => (
  Boolean(userStore.userInfo?.is_superuser) || isLicensePluginAdmin.value
))

async function refreshPlugins() {
  loading.value = true
  try {
    const pluginRes = await api.plugins.list({ silentError: true })
    plugins.value = pluginRes?.data?.plugins || pluginRes?.plugins || []
    await refreshTargetPlugins(plugins.value)
    try {
      const extensionRes = await api.plugins.listSyncExtensions()
      syncExtensions.value = (extensionRes?.data || extensionRes)?.items || []
    } catch { syncExtensions.value = [] }
  } catch (err) {
    message.error(err?.message || t('插件信息加载失败'))
    plugins.value = []
    targetPlugins.value = []
  }

  try {
    const packageRes = await api.plugins.listPackages()
    // 版本库分组优先用后端 `plugin_packages`；旧后端只回扁平 `packages` 时在客户端归组兜底，
    // 避免前后端混版本时"版本库永远显示空"（2026-10-16，实现见 utils/pluginPackageGroups.js）。
    pluginPackages.value = resolvePluginPackageGroups(packageRes)
    const configuredLimit = Number(packageRes?.data?.max_upload_bytes || packageRes?.max_upload_bytes)
    maxPluginPackageBytes.value = configuredLimit > 0
      ? configuredLimit
      : DEFAULT_PLUGIN_PACKAGE_MAX_BYTES
  } catch (err) {
    pluginPackages.value = []
    maxPluginPackageBytes.value = DEFAULT_PLUGIN_PACKAGE_MAX_BYTES
  } finally {
    loading.value = false
  }
}

function remoteApiBase(plugin) {
  const remote = plugin?.remote || {}
  const explicit = String(remote.api_base_url || '').replace(/\/$/, '')
  if (explicit) return explicit
  const base = String(remote.base_url || '').replace(/\/$/, '')
  return base ? `${base}/api/v1` : ''
}

async function toggleSyncExtension(plugin) {
  try {
    await api.plugins.setSyncExtension(!plugin.enabled)
    await refreshPlugins()
  } catch (err) { message.error(err?.message || '插件状态更新失败') }
}

function uninstallSyncExtension() {
  Modal.confirm({ title: '卸载 DAG 脚本执行插件？', content: '历史脚本、流程和日志会保留，普通同步不受影响。',
    onOk: async () => { await api.plugins.uninstallSyncExtension(); await refreshPlugins() } })
}

async function refreshTargetPlugins(pluginRows = []) {
  // 平台统一出口优先：浏览器不再直连独立服务的内部地址（插件化解耦，2026-10-16）。
  // 老后端没有该接口时回落到原来的"按远程插件逐个取"路径，保证混版本时功能不灭。
  const platformRows = await loadTargetPluginsFromPlatform()
  if (platformRows) {
    targetPlugins.value = platformRows
    return
  }
  const rows = []
  for (const plugin of pluginRows) {
    const embedded = Array.isArray(plugin.target_plugins) ? plugin.target_plugins : []
    if (plugin.runtime !== 'remote_service' && plugin.source !== 'remote') continue
    const apiBaseUrl = remoteApiBase(plugin)
    let items = embedded
    if (apiBaseUrl) {
      try {
        const response = await api.plugins.getTargetPlugins(apiBaseUrl, { silentError: true })
        items = response?.items || response?.data?.items || response?.data || embedded
      } catch {
        items = embedded
      }
    }
    for (const item of Array.isArray(items) ? items : []) {
      rows.push({
        ...item,
        service_name: plugin.name,
        service_display_name: plugin.display_name || plugin.name,
        service_enabled: plugin.enabled !== false && plugin.state_enabled !== false,
        api_base_url: apiBaseUrl,
      })
    }
  }
  targetPlugins.value = rows
}

/**
 * 平台侧目标插件清单。
 * 返回 `null` 表示"该接口不可用（旧后端/请求失败）"，由调用方回落到旧路径；
 * 返回数组（含空数组）表示平台已明确答复。
 */
async function loadTargetPluginsFromPlatform() {
  try {
    const response = await api.plugins.listTargetPlugins()
    const payload = response?.data || response || {}
    const items = Array.isArray(payload.items) ? payload.items : null
    if (!items) return null
    const dataSync = (plugins.value || []).find((plugin) => (
      plugin.runtime === 'remote_service' || plugin.source === 'remote'
    ))
    return items.map((item) => ({
      ...item,
      service_name: item.service_name || dataSync?.name || '',
      service_display_name: item.service_display_name || dataSync?.display_name || dataSync?.name || '',
      service_enabled: item.service_enabled ?? (dataSync ? dataSync.enabled !== false && dataSync.state_enabled !== false : true),
    }))
  } catch {
    return null
  }
}

function targetPluginStatusText(plugin) {
  if (plugin.service_enabled === false) return t('服务未启用')
  if (plugin.enabled === false || plugin.state_enabled === false) return t('已停用')
  if (plugin.driver?.installed === false) return t('驱动未安装')
  return t('可用')
}

function targetPluginStatusClass(plugin) {
  if (plugin.service_enabled === false) return 'muted'
  if (plugin.enabled === false || plugin.state_enabled === false) return 'muted'
  if (plugin.driver?.installed === false) return 'warn'
  return 'ok'
}

async function toggleTargetPlugin(plugin) {
  if (plugin.service_enabled === false) {
    message.warning(t('请先启用数据同步服务插件'))
    return
  }
  const enabled = plugin.enabled === false || plugin.state_enabled === false
  try {
    if (enabled) {
      await api.plugins.enableTargetPlugin(plugin.api_base_url, plugin.target_type)
      message.success(t('{0} 已启用', [plugin.display_name || plugin.target_type]))
    } else {
      await api.plugins.disableTargetPlugin(plugin.api_base_url, plugin.target_type)
      message.success(t('{0} 已停用', [plugin.display_name || plugin.target_type]))
    }
    await refreshPlugins()
  } catch (err) {
    message.error(err?.message || t('目标插件状态更新失败'))
  }
}

function openUploadModal(pluginName = '') {
  resetUploadSelection()
  uploadPluginName.value = String(pluginName || '')
  uploadModalOpen.value = true
}

function closeUploadModal() {
  uploadModalOpen.value = false
  resetUploadSelection()
  uploadPluginName.value = ''
}

function beforeUpload(file) {
  if (!file.name.toLowerCase().endsWith('.zip')) {
    message.warning(t('请上传 .zip 插件包'))
    return false
  }
  if (Number(file.size || 0) > maxPluginPackageBytes.value) {
    message.warning(t('插件包不能超过 {0}', [pluginPackageLimitLabel.value]))
    return false
  }
  selectedPluginFile.value = file
  selectedPluginFileList.value = [file]
  return false
}

function removeSelectedPluginFile() {
  selectedPluginFile.value = null
  selectedPluginFileList.value = []
  return true
}

function resetUploadSelection() {
  selectedPluginFile.value = null
  selectedPluginFileList.value = []
}

async function confirmPluginUpload() {
  const file = selectedPluginFile.value
  if (!file) {
    message.warning(t('请先选择插件 ZIP'))
    return
  }
  const expectedName = uploadPluginName.value.trim()
  uploading.value = true
  try {
    await api.plugins.uploadPackage(file, expectedName)
    message.success(expectedName
      ? t('插件新版本已上传并切换运行')
      : t('插件包已上传安装并热加载生效'))
    closeUploadModal()
    await refreshPlugins()
    refreshSelectedPackageGroup()
  } catch (err) {
    message.error(err?.message || t('插件包上传失败'))
  } finally {
    uploading.value = false
  }
}

/** 把后端返回的 base64 压缩包落地成浏览器下载 */
function saveBase64Archive(payload, fallbackFilename) {
  const binary = window.atob(String(payload?.content_base64 || ''))
  const bytes = Uint8Array.from(binary, character => character.charCodeAt(0))
  const blob = new Blob([bytes], { type: payload?.content_type || 'application/zip' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = payload?.filename || fallbackFilename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

async function downloadPluginTemplate() {
  downloadingTemplate.value = true
  try {
    const payload = await api.plugins.downloadTemplate()
    saveBase64Archive(payload, 'datagov-plugin-template.zip')
    message.success(t('公共插件模板已下载'))
  } catch (err) {
    message.error(err?.message || t('公共插件模板下载失败'))
  } finally {
    downloadingTemplate.value = false
  }
}

async function downloadPluginManual() {
  downloadingManual.value = true
  try {
    const payload = await api.plugins.downloadManual()
    saveBase64Archive(payload, '插件开发培训手册.md')
    message.success(t('插件开发培训手册已下载'))
  } catch (err) {
    message.error(err?.message || t('插件开发培训手册下载失败'))
  } finally {
    downloadingManual.value = false
  }
}

async function registerRemotePlugin() {
  const baseUrl = remoteBaseUrl.value.trim().replace(/\/$/, '')
  if (!baseUrl) {
    message.warning(t('请输入独立服务地址'))
    return
  }
  registeringRemote.value = true
  try {
    await api.plugins.registerRemoteService({ base_url: baseUrl })
    message.success(t('独立服务插件已注册'))
    remoteBaseUrl.value = ''
    await refreshPlugins()
  } catch (err) {
    message.error(err?.message || t('独立服务插件注册失败'))
  } finally {
    registeringRemote.value = false
  }
}

async function registerDataSyncPlugin() {
  registeringDataSync.value = true
  try {
    await api.plugins.registerRemoteService({
      base_url: 'http://localhost:19081',
    })
    message.success(t('数据同步服务插件已加入主服务，可按需启用'))
    await refreshPlugins()
  } catch (err) {
    message.error(err?.message || t('数据同步服务插件加入失败'))
  } finally {
    registeringDataSync.value = false
  }
}

function togglePlugin(plugin) {
  if (!canTogglePlugin(plugin)) {
    message.warning(pluginToggleDisabledReason(plugin))
    return
  }
  const action = plugin.state_enabled === false ? t('启用') : t('停用')
  Modal.confirm({
    title: t('{0}插件', [action]),
    content: t('{0}「{1}」后会立即更新当前后端运行时。', [action, plugin.display_name || plugin.name]),
    okText: action,
    cancelText: t('取消'),
    async onOk() {
      if (plugin.state_enabled === false) {
        await api.plugins.enable(plugin.name)
        message.success(t('插件已启用并热加载生效'))
      } else {
        await api.plugins.disable(plugin.name)
        message.success(t('插件已停用并从运行时卸载'))
      }
      invalidatePluginManifestCache({ notify: true })
      await refreshPlugins()
    },
  })
}

// ===== 插件包版本管理（仅外部上传插件）=====
// 版本库以插件稳定身份 plugin_name 分组，内置/远程插件不参与，也不提供删除入口。

function packageGroupFor(pluginName) {
  return pluginPackages.value.find(item => item.plugin_name === pluginName) || null
}

function openVersionManager(pluginOrGroup) {
  const pluginName = pluginOrGroup?.plugin_name || pluginOrGroup?.name
  selectedPackageGroup.value = packageGroupFor(pluginName)
  if (!selectedPackageGroup.value) {
    // 版本库由后端 plugin_packages 提供；拿不到分组时明确提示，而不是弹空窗
    message.warning(t('未找到「{0}」的版本记录，请刷新后重试', [pluginName || '-']))
    return
  }
  versionModalOpen.value = true
}

/** 版本操作后按插件名重新取分组，让弹窗里的版本列表与运行版本跟随后端最新事实 */
function refreshSelectedPackageGroup() {
  if (!selectedPackageGroup.value?.plugin_name) return
  selectedPackageGroup.value = packageGroupFor(selectedPackageGroup.value.plugin_name)
  if (!selectedPackageGroup.value) versionModalOpen.value = false
}

async function activatePackageVersion(group, version) {
  const actionKey = `activate:${group.plugin_name}:${version}`
  packageActionLoading.value = actionKey
  try {
    await api.plugins.activatePackageVersion(group.plugin_name, version)
    message.success(t('已切换到版本 {0}', [version]))
    invalidatePluginManifestCache({ notify: true })
    await refreshPlugins()
    refreshSelectedPackageGroup()
  } catch (err) {
    message.error(err?.message || t('插件版本切换失败'))
  } finally {
    packageActionLoading.value = ''
  }
}

async function downloadPackageVersion(group, version) {
  const actionKey = `download:${group.plugin_name}:${version}`
  packageActionLoading.value = actionKey
  try {
    const payload = await api.plugins.downloadPackageVersion(group.plugin_name, version)
    saveBase64Archive(payload, `${group.plugin_name}-${version}.zip`)
    message.success(t('版本 {0} 已下载', [version]))
  } catch (err) {
    message.error(err?.message || t('插件版本下载失败'))
  } finally {
    packageActionLoading.value = ''
  }
}

function confirmDeletePackageVersion(group, version) {
  Modal.confirm({
    title: t('删除插件版本 {0}', [version]),
    content: t('将删除「{0}」该版本的源码与原始上传包，无法在平台内恢复；当前运行版本不能单独删除。', [group.display_name || group.plugin_name]),
    okText: t('删除版本'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      const actionKey = `delete:${group.plugin_name}:${version}`
      packageActionLoading.value = actionKey
      try {
        await api.plugins.deletePackageVersion(group.plugin_name, version)
        message.success(t('版本 {0} 已删除', [version]))
        await refreshPlugins()
        refreshSelectedPackageGroup()
      } catch (err) {
        message.error(err?.message || t('插件版本删除失败'))
      } finally {
        packageActionLoading.value = ''
      }
    },
  })
}

/**
 * 插件列表里的「删除」入口（唯一入口）。
 * 只有上传安装的外部插件和用户自己注册的独立服务插件可删（后端用
 * `removable` 标记），内置插件不显示按钮。
 * 插件包上传 / 版本动作统一从主服务插件列表进入，避免同一插件出现重复管理入口。
 */
function confirmDeletePluginRecord(record) {
  const isRemote = record.source === 'remote'
  Modal.confirm({
    title: isRemote
      ? t('注销独立服务插件「{0}」', [record.display_name || record.name])
      : t('删除插件「{0}」', [record.display_name || record.name]),
    content: isRemote
      ? t('只删除平台侧的注册信息，不会停止远端服务本身；需要时重新注册即可再次使用。')
      : t('将停用该插件并删除它的全部版本、运行目录与上传包，无法在平台内恢复。'),
    okText: isRemote ? t('注销') : t('删除'),
    okType: 'danger',
    cancelText: t('取消'),
    async onOk() {
      packageActionLoading.value = `delete-plugin-row:${record.name}`
      try {
        if (isRemote) {
          await api.plugins.deleteRemoteService(record.name)
          message.success(t('独立服务插件已注销'))
        } else {
          await api.plugins.deleteExternalPackage(record.name)
          message.success(t('插件及全部版本已删除'))
        }
        invalidatePluginManifestCache({ notify: true })
        await refreshPlugins()
      } catch (err) {
        message.error(err?.message || t('插件删除失败'))
      } finally {
        packageActionLoading.value = ''
      }
    },
  })
}

onMounted(refreshPlugins)
</script>

<template>
  <div class="plugin-panel">
    <div class="panel-header">
      <div>
        <h2>{{ $t('插件管理') }}</h2>
        <p>{{ $t('查看主服务插件与独立服务插件状态，上传 zip 插件包或注册远程服务并管理启停。') }}</p>
      </div>
      <div class="panel-actions">
        <!--
          开发相关入口一律放在页头：模板和手册是"写插件前就要看"的东西。
          上传弹窗里原来的问号入口（→开发规范弹窗）已移除：页头这两个按钮
          已经覆盖了同一批内容，手册还可以单独下载。
        -->
        <a-tooltip :title="canManagePluginPackages ? '' : $t('只有超级管理员可以管理插件包')">
          <a-button
            type="primary"
            :disabled="!canManagePluginPackages"
            @click="openUploadModal()"
          >{{ $t('上传插件包') }}</a-button>
        </a-tooltip>
        <a-button
          :loading="downloadingTemplate"
          @click="downloadPluginTemplate"
        >
          <DownloadOutlined /> {{ $t('下载插件模板') }}
        </a-button>
        <a-button
          :loading="downloadingManual"
          @click="downloadPluginManual"
        >
          <DownloadOutlined /> {{ $t('下载开发手册') }}
        </a-button>
        <a-button
          :loading="loading"
          @click="refreshPlugins"
        > {{ $t('刷新') }} </a-button>
      </div>
    </div>

    <div class="summary-strip">
      <div class="summary-item">
        <span class="summary-value">{{ displayPlugins.length }}</span>
        <span class="summary-label">{{ $t('插件总数') }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-value">{{ enabledCount }}</span>
        <span class="summary-label">{{ $t('运行中') }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-value">{{ hostPluginCount }}</span>
        <span class="summary-label">{{ $t('主服务插件') }}</span>
      </div>
      <div class="summary-item">
        <span class="summary-value">{{ remoteCount }}</span>
        <span class="summary-label">{{ $t('独立服务插件') }}</span>
      </div>
    </div>

    <div class="remote-register">
      <div>
        <strong>{{ $t('注册独立服务插件') }}</strong>
        <span>{{ $t('填写服务根地址，主服务会拉取') }} <code>/api/v1/plugin/manifest</code> {{ $t('并注册菜单、规则和远程页面能力。') }}</span>
      </div>
      <div class="remote-register-form">
        <a-input
          v-model:value="remoteBaseUrl"
          :placeholder="$t('例如：http://localhost:19081')"
          @press-enter="registerRemotePlugin"
        />
        <a-button
          type="primary"
          :loading="registeringRemote"
          @click="registerRemotePlugin"
        > {{ $t('注册独立服务') }} </a-button>
        <a-button
          :loading="registeringDataSync"
          @click="registerDataSyncPlugin"
        > {{ $t('加入数据同步服务') }} </a-button>
      </div>
    </div>

    <div class="plugin-table-wrap">
      <div class="plugin-table-section-header">
        <div>
          <h3>{{ $t('插件') }}</h3>
          <p>统一管理主服务、数据来源和数据同步插件，按类型区分用途。</p>
        </div>
      </div>
      <a-table
        :data-source="displayPlugins"
        :loading="loading"
        :pagination="false"
        row-key="name"
        size="middle"
        class="plugin-versioned-table"
      >
        <a-table-column
          :title="$t('插件')"
          key="plugin"
        >
          <template #default="{ record }">
            <div class="plugin-name-cell">
              <strong>{{ record.display_name || record.name }}</strong>
              <span>{{ record.name || record.target_type }}</span>
            </div>
          </template>
        </a-table-column>
        <a-table-column
          :title="$t('来源')"
          data-index="source"
          width="90"
        />
        <a-table-column
          :title="$t('类型')"
          width="140"
        >
          <template #default="{ record }">
            <a-tag>{{ pluginTypeText(record) }}</a-tag>
          </template>
        </a-table-column>
        <a-table-column
          :title="$t('版本')"
          width="90"
        >
          <template #default="{ record }">
            <span v-if="record.__dataSyncTarget">-</span>
            <span v-else-if="record.__dataSyncExtension">{{ record.version || '-' }}</span>
            <span v-else-if="record.runtime === 'remote_service'">-</span>
            <a-tooltip v-else-if="record.source === 'external'" :title="$t('运行版本')">
              <span>{{ record.active_version || record.version || '-' }}</span>
            </a-tooltip>
            <span v-else>{{ record.version || '-' }}</span>
          </template>
        </a-table-column>
        <a-table-column
          :title="$t('状态')"
          width="110"
        >
          <template #default="{ record }">
            <a-tooltip v-if="record.load_error" :title="record.load_error">
              <span
                class="status-pill"
                :class="record.__dataSyncTarget ? targetPluginStatusClass(record) : statusClass(record)"
              >
                {{ statusText(record) }}
              </span>
            </a-tooltip>
            <span
              v-else
              class="status-pill"
              :class="record.__dataSyncTarget ? targetPluginStatusClass(record) : statusClass(record)"
            >
              {{ record.__dataSyncTarget ? targetPluginStatusText(record) : record.__dataSyncExtension ? (!record.installed ? '未安装' : !record.enabled ? '已停用' : !record.runtime_available ? '等待执行器' : '可用') : statusText(record) }}
            </span>
          </template>
        </a-table-column>
        <a-table-column
          :title="$t('扩展点')"
          key="extension_points"
        >
          <template #default="{ record }">
            <div class="tag-list">
              <a-tag
                v-for="point in record.extension_points || []"
                :key="point"
              >
                {{ point }}
              </a-tag>
            </div>
          </template>
        </a-table-column>
        <a-table-column
          :title="$t('操作')"
          key="actions"
          width="320"
        >
          <template #default="{ record }">
            <a-space wrap>
              <a-tooltip v-if="!record.__dataSyncTarget && !record.__dataSyncExtension" :title="pluginToggleDisabledReason(record)">
                <a-button
                  size="small"
                  :disabled="!canTogglePlugin(record)"
                  @click="togglePlugin(record)"
                >
                  {{ record.state_enabled === false ? $t('启用') : $t('停用') }}
                </a-button>
              </a-tooltip>
              <a-button
                v-if="record.__dataSyncTarget"
                size="small"
                :disabled="!canManagePluginPackages || record.service_enabled === false || record.driver?.installed === false"
                @click="toggleTargetPlugin(record)"
              >{{ record.enabled === false || record.state_enabled === false ? $t('启用') : $t('停用') }}</a-button>
              <template v-if="record.__dataSyncExtension">
                <a-button v-if="!record.installed" size="small" :disabled="!userStore.userInfo?.is_superuser" @click="openUploadModal(record.name)">上传安装</a-button>
                <template v-else>
                  <a-button size="small" :disabled="!userStore.userInfo?.is_superuser" @click="toggleSyncExtension(record)">{{ record.enabled ? '停用' : '启用' }}</a-button>
                  <a-button size="small" :disabled="!userStore.userInfo?.is_superuser" @click="uninstallSyncExtension">卸载</a-button>
                  <a-button size="small" :disabled="!userStore.userInfo?.is_superuser" @click="openUploadModal(record.name)">上传新版本</a-button>
                </template>
              </template>
              <template v-if="record.source === 'external' && canManagePluginPackages">
                <a-button
                  size="small"
                  @click="openVersionManager(record)"
                >
                  {{ $t('版本管理') }}
                </a-button>
                <a-button
                  size="small"
                  @click="openUploadModal(record.name)"
                >
                  {{ $t('上传新版本') }}
                </a-button>
              </template>
              <!-- 删除入口：内置插件不显示（后端用 removable 标记可删性） -->
              <a-button
                v-if="record.removable && canManagePluginPackages"
                size="small"
                danger
                :loading="packageActionLoading === `delete-plugin-row:${record.name}`"
                @click="confirmDeletePluginRecord(record)"
              >
                {{ record.source === 'remote' ? $t('注销') : $t('删除') }}
              </a-button>
            </a-space>
          </template>
        </a-table-column>
      </a-table>
    </div>

    <a-modal
      v-model:open="versionModalOpen"
      :title="selectedPackageGroup
        ? $t('{0} · 版本管理', [selectedPackageGroup.display_name || selectedPackageGroup.plugin_name])
        : $t('版本管理')"
      width="860px"
      :footer="null"
    >
      <div v-if="selectedPackageGroup" class="plugin-version-manager">
        <div class="plugin-version-summary">
          <span>{{ $t('插件') }}：<code>{{ selectedPackageGroup.plugin_name }}</code></span>
          <span>{{ $t('当前运行') }}：<a-tag color="green">{{ selectedPackageGroup.active_version || '-' }}</a-tag></span>
          <a-button
            size="small"
            type="primary"
            @click="openUploadModal(selectedPackageGroup.plugin_name)"
          >
            {{ $t('上传新版本') }}
          </a-button>
        </div>
        <a-table
          :data-source="selectedPackageGroup.versions || []"
          :pagination="false"
          row-key="version"
          size="small"
        >
          <a-table-column
            :title="$t('版本')"
            data-index="version"
            width="110"
          />
          <a-table-column
            :title="$t('文件名')"
            data-index="file_name"
          />
          <a-table-column
            :title="$t('大小')"
            width="100"
          >
            <template #default="{ record }">
              {{ formatSize(record.size) }}
            </template>
          </a-table-column>
          <a-table-column
            :title="$t('更新时间')"
            width="180"
          >
            <template #default="{ record }">
              {{ formatDate(record.updated_at) }}
            </template>
          </a-table-column>
          <a-table-column
            :title="$t('状态')"
            width="100"
          >
            <template #default="{ record }">
              <a-tag :color="record.is_active ? 'green' : 'default'">
                {{ record.is_active ? $t('运行中') : $t('已保存') }}
              </a-tag>
            </template>
          </a-table-column>
          <a-table-column
            :title="$t('操作')"
            width="230"
          >
            <template #default="{ record }">
              <a-space wrap>
                <a-button
                  size="small"
                  :disabled="record.is_active"
                  :loading="packageActionLoading === `activate:${selectedPackageGroup.plugin_name}:${record.version}`"
                  @click="activatePackageVersion(selectedPackageGroup, record.version)"
                >
                  {{ $t('切换运行') }}
                </a-button>
                <a-button
                  size="small"
                  :disabled="!record.downloadable"
                  :loading="packageActionLoading === `download:${selectedPackageGroup.plugin_name}:${record.version}`"
                  @click="downloadPackageVersion(selectedPackageGroup, record.version)"
                >
                  {{ $t('下载') }}
                </a-button>
                <a-button
                  size="small"
                  danger
                  :disabled="record.is_active"
                  :loading="packageActionLoading === `delete:${selectedPackageGroup.plugin_name}:${record.version}`"
                  @click="confirmDeletePackageVersion(selectedPackageGroup, record.version)"
                >
                  {{ $t('删除') }}
                </a-button>
              </a-space>
            </template>
          </a-table-column>
        </a-table>
      </div>
    </a-modal>

    <a-modal
      v-model:open="uploadModalOpen"
      width="620px"
      :ok-text="$t('安装插件')"
      :cancel-text="$t('取消')"
      :confirm-loading="uploading"
      :ok-button-props="{ disabled: !selectedPluginFile }"
      @ok="confirmPluginUpload"
      @cancel="closeUploadModal"
    >
      <template #title>
        <span>{{ uploadPluginName ? $t('上传插件新版本') : $t('上传插件包') }}</span>
      </template>
      <div class="plugin-upload-identity">
        <label for="plugin-upload-name">{{ $t('插件名') }}</label>
        <a-input
          id="plugin-upload-name"
          v-model:value="uploadPluginName"
          :placeholder="$t('例如：custom.hello_plugin')"
          allow-clear
        />
        <p class="plugin-upload-identity-hint">
          <template v-if="uploadPluginName === 'sync.script_dag'">DAG 插件由数据同步服务管理，上传后启用，运行环境由共享执行器提供。</template>
          <template v-else>{{ $t('留空时按插件包内 plugin.json 的 name 安装；填写后必须与包内 name 一致（填错会被拒绝），同名新版本会进入版本库并切换运行，版本号必须递增。') }}</template>
        </p>
      </div>
      <a-upload-dragger
        accept=".zip,application/zip"
        :multiple="false"
        :max-count="1"
        :file-list="selectedPluginFileList"
        :before-upload="beforeUpload"
        @remove="removeSelectedPluginFile"
      >
        <p class="ant-upload-drag-icon"><InboxOutlined /></p>
        <p class="ant-upload-text">{{ $t('拖入插件 ZIP，或点击选择文件') }}</p>
        <p class="ant-upload-hint">{{ $t('仅支持经过评审的 DataGov 插件包，单包不超过 \u007b0\u007d', [pluginPackageLimitLabel]) }}</p>
      </a-upload-dragger>
      <a-alert
        v-if="uploadPluginName !== 'sync.script_dag'"
        class="plugin-upload-security"
        type="warning"
        show-icon
        :message="$t('插件会作为受信任的服务器端 Python 代码运行')"
        :description="$t('请勿安装来源不明的插件；上线前必须完成代码、依赖、权限、数据隔离和离线运行审查。')"
      />
    </a-modal>

  </div>
</template>

<style scoped>
.plugin-panel {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.panel-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.panel-header h2 {
  margin: 0;
  font-size: 20px;
  color: #1f2937;
}

.panel-header p {
  margin: 6px 0 0;
  color: #6b7280;
}

.panel-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.summary-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  min-height: 72px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #fff;
  overflow: hidden;
}

.summary-item {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 4px;
  min-width: 0;
  padding: 12px 18px;
  border-right: 1px solid #e2e8f0;
}

.summary-item:last-child {
  border-right: 0;
}

.summary-value {
  display: block;
  font-size: 24px;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
  font-weight: 600;
  color: #1e293b;
}

.summary-label {
  color: #64748b;
  font-size: 12px;
  white-space: nowrap;
}

.remote-register {
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 12px;
  background: #fff;
}

.plugin-table-wrap {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 8px;
  padding: 12px;
}

.plugin-table-section-header,
.target-plugin-section-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
}

.plugin-table-section-header h3,
.target-plugin-section-header h3 {
  margin: 0;
  font-size: 16px;
}

.plugin-table-section-header p,
.target-plugin-section-header p {
  margin: 4px 0 0;
  color: #6b7280;
  font-size: 12px;
}

.driver-missing {
  display: block;
  color: #b54708;
  font-size: 12px;
}

.remote-register {
  display: grid;
  grid-template-columns: minmax(240px, 1fr) minmax(320px, 520px);
  gap: 16px;
  align-items: center;
}

.remote-register strong,
.remote-register span {
  display: block;
}

.remote-register span {
  margin-top: 4px;
  color: #6b7280;
}

.remote-register-form {
  display: flex;
  gap: 8px;
}

.plugin-version-manager {
  display: grid;
  gap: 14px;
}

.plugin-version-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 14px;
  padding: 12px 14px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.plugin-version-summary .ant-btn {
  margin-left: auto;
}

.plugin-upload-identity {
  display: grid;
  gap: 6px;
  margin-bottom: 14px;
}

.plugin-upload-identity label {
  font-size: 13px;
  color: #334155;
}

.plugin-upload-identity-hint {
  margin: 0;
  color: #6b7280;
  font-size: 12px;
  line-height: 1.6;
}

.plugin-name-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.plugin-name-cell span {
  color: #6b7280;
  font-size: 12px;
}

.status-pill {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 8px;
  border-radius: 999px;
  font-size: 12px;
  background: #f3f4f6;
  color: #4b5563;
}

.status-pill.ok {
  background: #ecfdf3;
  color: #027a48;
}

.status-pill.warn {
  background: #fffaeb;
  color: #b54708;
}

.status-pill.muted {
  background: #f3f4f6;
  color: #667085;
}

.tag-list {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}




.plugin-upload-security {
  margin-top: 16px;
}






/* 开发规范弹窗顶部的下载入口：原来只有一个按钮压在弹窗最底部，很难发现 */

@media (max-width: 900px) {
  .panel-header,
  .panel-actions,
  .plugin-table-section-header,
  .target-plugin-section-header,
  .plugin-version-summary {
    flex-direction: column;
    align-items: stretch;
  }

  .plugin-version-summary .ant-btn {
    margin-left: 0;
  }

  .summary-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .summary-item:nth-child(2n) {
    border-right: 0;
  }

  .summary-item:nth-child(n + 3) {
    border-top: 1px solid #e2e8f0;
  }

  .remote-register,
  .remote-register-form {
    grid-template-columns: 1fr;
    flex-direction: column;
  }
}

/* 窄栏表格配方（docs/architecture/2026-09-30-页面与列表布局规范.md）：
   fixed 布局 + 逐列宽度 + 长内容省略。否则长路径会把
   「操作」列挤成竖排、按钮文字被截断（2026-10-16 真机截图实测）。 */
.plugin-versioned-table :deep(.ant-table) {
  table-layout: fixed;
}

.plugin-versioned-table :deep(.ant-table-thead > tr > th) {
  white-space: nowrap;
}

.plugin-versioned-table :deep(.ant-table-tbody > tr > td) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 插件名是"展示名 + 稳定身份"两行结构，别被 nowrap 吃掉换行 */
.plugin-versioned-table :deep(.plugin-name-cell) {
  white-space: normal;
}

.plugin-versioned-table :deep(.tag-list) {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
