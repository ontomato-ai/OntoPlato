(function (window, document) {
  'use strict'

  /**
   * 启动前兜底字典（多语言）。
   *
   * 为什么内联在这里而不是读 `src/i18n/locales/**`：
   * 这个脚本负责「Vue 应用还没跑起来、甚至跑不起来」时显示兼容性/启动失败界面，
   * 必须在任何模块包加载之前同步可用，不能依赖打包产物或网络请求。
   * key 与主语言包口径一致（简体中文原文）；其中 '智能数据治理平台' 同时也是应用
   * 语言包里的 key（用于设置浏览器标签标题），`scripts/i18n/check.mjs` 会核对两处译文
   * 一致，避免漂移；其余条目只服务于本兜底界面，由 check.mjs 校验各语言齐全。
   *
   * 新增语言时：除 registry.js / 语言包目录之外，这里也要补一份，否则兜底界面回落中文。
   */
  /* BOOT_LOCALE_BEGIN */
  var BOOT_MESSAGES = {
    "zh-CN": {
      "智能数据治理平台": "智能数据治理平台",
      "当前浏览器无法运行本系统": "当前浏览器无法运行本系统",
      "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。": "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。",
      "最低兼容版本：": "最低兼容版本：",
      "建议使用 Chrome 120+ 或 Edge 120+": "建议使用 Chrome 120+ 或 Edge 120+",
      "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。": "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。",
      "系统启动失败": "系统启动失败",
      "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。": "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。",
      "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。": "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。",
      "检测到：{0}": "检测到：{0}",
      "缺少能力：{0}": "缺少能力：{0}",
      "未知浏览器（{0}）": "未知浏览器（{0}）",
      "无法识别": "无法识别",
      "、": "、"
    },
    "zh-TW": {
      "智能数据治理平台": "智慧資料治理平臺",
      "当前浏览器无法运行本系统": "當前瀏覽器無法執行本系統",
      "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。": "當前瀏覽器核心版本過低或缺少系統所需能力。請升級或更換瀏覽器後重新存取。",
      "最低兼容版本：": "最低相容版本：",
      "建议使用 Chrome 120+ 或 Edge 120+": "建議使用 Chrome 120+ 或 Edge 120+",
      "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。": "國產雙核瀏覽器請切換至極速模式，並確認 Chromium 核心版本不低於 98。",
      "系统启动失败": "系統啟動失敗",
      "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。": "前端應用程式未能完成載入，可能是瀏覽器相容性問題或靜態資源不完整。",
      "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。": "請重新整理頁面重試；如仍無法進入，請使用建議瀏覽器，並聯絡系統管理員檢查前端靜態資源。",
      "检测到：{0}": "偵測到：{0}",
      "缺少能力：{0}": "缺少能力：{0}",
      "未知浏览器（{0}）": "未知瀏覽器（{0}）",
      "无法识别": "無法辨識",
      "、": "、"
    },
    "en": {
      "智能数据治理平台": "Intelligent Data Governance Platform",
      "当前浏览器无法运行本系统": "This browser cannot run the system",
      "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。": "Your browser engine is too old or lacks required capabilities. Please upgrade or switch browsers and try again.",
      "最低兼容版本：": "Minimum supported versions: ",
      "建议使用 Chrome 120+ 或 Edge 120+": "Chrome 120+ or Edge 120+ is recommended",
      "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。": "For dual-core browsers, switch to the high-speed (Chromium) mode and make sure the Chromium engine is at least version 98.",
      "系统启动失败": "System failed to start",
      "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。": "The frontend application did not finish loading. This may be a browser compatibility issue or incomplete static assets.",
      "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。": "Refresh the page and try again. If it still fails, use a recommended browser and ask your administrator to check the frontend assets.",
      "检测到：{0}": "Detected: {0}",
      "缺少能力：{0}": "Missing capabilities: {0}",
      "未知浏览器（{0}）": "Unknown browser ({0})",
      "无法识别": "Not recognized",
      "、": ", "
    },
    "fr": {
      "智能数据治理平台": "Plateforme intelligente de gouvernance des données",
      "当前浏览器无法运行本系统": "Ce navigateur ne peut pas exécuter le système",
      "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。": "Le moteur de votre navigateur est trop ancien ou ne dispose pas des capacités requises. Veuillez le mettre à jour ou en changer, puis réessayer.",
      "最低兼容版本：": "Versions minimales prises en charge : ",
      "建议使用 Chrome 120+ 或 Edge 120+": "Chrome 120+ ou Edge 120+ est recommandé",
      "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。": "Pour les navigateurs à double moteur, passez en mode haute vitesse (Chromium) et vérifiez que le moteur Chromium est au moins en version 98.",
      "系统启动失败": "Échec du démarrage du système",
      "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。": "L'application front-end n'a pas terminé son chargement. Il peut s'agir d'un problème de compatibilité du navigateur ou de ressources statiques incomplètes.",
      "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。": "Actualisez la page et réessayez. Si le problème persiste, utilisez un navigateur recommandé et demandez à votre administrateur de vérifier les ressources statiques.",
      "检测到：{0}": "Détecté : {0}",
      "缺少能力：{0}": "Capacités manquantes : {0}",
      "未知浏览器（{0}）": "Navigateur inconnu ({0})",
      "无法识别": "Non identifié",
      "、": ", "
    },
    "ja": {
      "智能数据治理平台": "インテリジェントデータガバナンスプラットフォーム",
      "当前浏览器无法运行本系统": "このブラウザでは本システムを実行できません",
      "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。": "ブラウザのエンジンバージョンが古いか、必要な機能が不足しています。ブラウザを更新または変更してから再度アクセスしてください。",
      "最低兼容版本：": "最低対応バージョン：",
      "建议使用 Chrome 120+ 或 Edge 120+": "Chrome 120+ または Edge 120+ を推奨します",
      "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。": "デュアルコアブラウザをご利用の場合は高速（Chromium）モードに切り替え、Chromium エンジンが 98 以上であることを確認してください。",
      "系统启动失败": "システムの起動に失敗しました",
      "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。": "フロントエンドアプリの読み込みが完了しませんでした。ブラウザの互換性問題か、静的リソースが不完全である可能性があります。",
      "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。": "ページを再読み込みして再試行してください。それでも入れない場合は推奨ブラウザを使用し、管理者に静的リソースの確認を依頼してください。",
      "检测到：{0}": "検出：{0}",
      "缺少能力：{0}": "不足している機能：{0}",
      "未知浏览器（{0}）": "不明なブラウザ（{0}）",
      "无法识别": "判別できません",
      "、": "、"
    },
    "de": {
      "智能数据治理平台": "Intelligente Daten-Governance-Plattform",
      "当前浏览器无法运行本系统": "Dieser Browser kann das System nicht ausführen",
      "当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。": "Ihre Browser-Engine ist zu alt oder es fehlen erforderliche Funktionen. Bitte aktualisieren oder wechseln Sie den Browser und versuchen Sie es erneut.",
      "最低兼容版本：": "Mindestens unterstützte Versionen: ",
      "建议使用 Chrome 120+ 或 Edge 120+": "Chrome 120+ oder Edge 120+ wird empfohlen",
      "国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。": "Bei Dual-Core-Browsern bitte in den Hochgeschwindigkeitsmodus (Chromium) wechseln und sicherstellen, dass die Chromium-Engine mindestens Version 98 hat.",
      "系统启动失败": "Systemstart fehlgeschlagen",
      "前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。": "Die Frontend-Anwendung wurde nicht vollständig geladen. Ursache kann eine Browser-Inkompatibilität oder unvollständige statische Ressourcen sein.",
      "请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。": "Bitte laden Sie die Seite neu. Falls der Zugriff weiterhin scheitert, nutzen Sie einen empfohlenen Browser und lassen Sie die statischen Ressourcen vom Administrator prüfen.",
      "检测到：{0}": "Erkannt: {0}",
      "缺少能力：{0}": "Fehlende Funktionen: {0}",
      "未知浏览器（{0}）": "Unbekannter Browser ({0})",
      "无法识别": "Nicht erkannt",
      "、": ", "
    }
  }
  /* BOOT_LOCALE_END */

  var DEFAULT_LOCALE = 'zh-CN'
  var SUPPORTED_LOCALES = ['zh-CN', 'zh-TW', 'en', 'fr', 'ja', 'de']
  var LOCALE_ALIASES = {
    zh: 'zh-CN', 'zh-cn': 'zh-CN', 'zh-hans': 'zh-CN', 'zh-hans-cn': 'zh-CN', 'zh-sg': 'zh-CN',
    'zh-tw': 'zh-TW', 'zh-hant': 'zh-TW', 'zh-hk': 'zh-TW', 'zh-mo': 'zh-TW',
    'en-us': 'en', 'en-gb': 'en',
    'fr-fr': 'fr',
    'ja-jp': 'ja',
    'de-de': 'de'
  }

  function normalizeLocale(value) {
    if (!value) return null
    var raw = String(value).trim()
    if (!raw) return null
    if (SUPPORTED_LOCALES.indexOf(raw) >= 0) return raw
    var lower = raw.toLowerCase()
    if (SUPPORTED_LOCALES.indexOf(lower) >= 0) return lower
    if (LOCALE_ALIASES[lower]) return LOCALE_ALIASES[lower]
    var primary = lower.split(/[-_]/)[0]
    if (SUPPORTED_LOCALES.indexOf(primary) >= 0) return primary
    if (LOCALE_ALIASES[primary]) return LOCALE_ALIASES[primary]
    return null
  }

  function detectBootLocale() {
    var stored = null
    try {
      stored = window.localStorage ? window.localStorage.getItem('app_locale') : null
    } catch (error) {
      stored = null
    }
    var normalized = normalizeLocale(stored)
    if (normalized) return normalized
    var candidates = window.navigator && window.navigator.languages && window.navigator.languages.length
      ? window.navigator.languages
      : [window.navigator ? window.navigator.language : null]
    for (var index = 0; index < candidates.length; index += 1) {
      var matched = normalizeLocale(candidates[index])
      if (matched) return matched
    }
    return DEFAULT_LOCALE
  }

  var BOOT_LOCALE = detectBootLocale()

  function getElement(id) {
    return document.getElementById(id)
  }

  function setText(id, text) {
    var element = getElement(id)
    if (element) element.textContent = text
  }

  /** 取兜底文案，缺失时回落简体中文原文 */
  function bootText(key, params) {
    var pack = BOOT_MESSAGES[BOOT_LOCALE] || BOOT_MESSAGES[DEFAULT_LOCALE]
    var message = pack && pack[key] ? pack[key] : (BOOT_MESSAGES[DEFAULT_LOCALE][key] || key)
    if (!params) return message
    return message.replace(/\{(\d+)\}/g, function (match, position) {
      var value = params[Number(position)]
      return value === undefined || value === null ? match : String(value)
    })
  }

  /** html lang 用 BCP-47 全称，避免繁体中文被当成简体 */
  function htmlLangFor(locale) {
    if (locale === 'zh-TW') return 'zh-Hant-TW'
    return locale
  }

  /** 先把静态兜底界面与标签标题刷成本地语言（index.html 里写的是简体默认值） */
  function applyBootLocale() {
    // documentElement 在任何真实浏览器里都存在；这里做防御性判断，
    // 是为了让「用最小 DOM 打桩跑本脚本」的单测（tests/browserCompatibilityGate.test.js）也能通过。
    var root = document.documentElement
    if (root && typeof root.setAttribute === 'function') {
      root.setAttribute('lang', htmlLangFor(BOOT_LOCALE))
    }
    document.title = bootText('智能数据治理平台')
    setText('browser-compatibility-title', bootText('当前浏览器无法运行本系统'))
    setText(
      'browser-compatibility-description',
      bootText('当前浏览器内核版本过低或缺少系统所需能力。请升级或更换浏览器后重新访问。')
    )
    setText('browser-compatibility-min-label', bootText('最低兼容版本：'))
    setText('browser-compatibility-suggest', bootText('建议使用 Chrome 120+ 或 Edge 120+'))
    setText(
      'browser-compatibility-dual-core',
      bootText('国产双核浏览器请切换至极速模式，并确认 Chromium 内核版本不低于 98。')
    )
  }

  var checks = [
    ['ES Module', function () { return 'noModule' in document.createElement('script') }],
    ['Object.hasOwn', function () { return typeof Object.hasOwn === 'function' }],
    ['structuredClone', function () { return typeof window.structuredClone === 'function' }],
    ['Intl.Segmenter', function () { return typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function' }],
    ['Array.prototype.at', function () { return typeof Array.prototype.at === 'function' }],
    ['String.prototype.replaceAll', function () { return typeof String.prototype.replaceAll === 'function' }],
    ['Promise.allSettled', function () { return typeof Promise.allSettled === 'function' }],
    ['Object.fromEntries', function () { return typeof Object.fromEntries === 'function' }],
    ['ResizeObserver', function () { return typeof window.ResizeObserver === 'function' }],
    ['Fetch API', function () { return typeof window.fetch === 'function' }],
    ['URLSearchParams', function () { return typeof window.URLSearchParams === 'function' }],
    ['AbortController', function () { return typeof window.AbortController === 'function' }],
    ['WebSocket', function () { return typeof window.WebSocket === 'function' }]
  ]

  function detectBrowser() {
    var userAgent = window.navigator && window.navigator.userAgent
      ? window.navigator.userAgent
      : ''
    var match = userAgent.match(/Edg(?:A|iOS)?\/([\d.]+)/)
    if (match) return 'Microsoft Edge ' + match[1]

    match = userAgent.match(/(?:Chrome|CriOS)\/([\d.]+)/)
    if (match) return 'Google Chrome / Chromium ' + match[1]

    match = userAgent.match(/Firefox\/([\d.]+)/)
    if (match) return 'Mozilla Firefox ' + match[1]

    match = userAgent.match(/Version\/([\d.]+).*Safari\//)
    if (match) return 'Apple Safari ' + match[1]

    return userAgent
      ? bootText('未知浏览器（{0}）', [userAgent.slice(0, 160)])
      : bootText('无法识别')
  }

  function showPanel() {
    var app = getElement('app')
    var panel = getElement('browser-compatibility')
    if (app) app.hidden = true
    if (panel) panel.hidden = false
  }

  // 静态兜底界面先本地化，再跑能力探测
  applyBootLocale()

  var missing = []
  for (var index = 0; index < checks.length; index += 1) {
    try {
      if (!checks[index][1]()) missing.push(checks[index][0])
    } catch (error) {
      missing.push(checks[index][0])
    }
  }

  var browser = detectBrowser()
  var state = {
    compatible: missing.length === 0,
    locale: BOOT_LOCALE,
    missing: missing,
    browser: browser,
    showStartupFailure: function (error, context) {
      if (window.__APP_STARTUP_RECOVERY__) {
        return window.__APP_STARTUP_RECOVERY__.reportFailure(error, context || { phase: 'bootstrap' })
      }
      showPanel()
      setText('browser-compatibility-title', bootText('系统启动失败'))
      setText(
        'browser-compatibility-description',
        bootText('前端应用未能完成加载，可能是浏览器兼容性问题或静态资源不完整。')
      )
      setText('browser-compatibility-browser', bootText('检测到：{0}', [browser]))
      setText(
        'browser-compatibility-missing',
        bootText('请刷新页面重试；如仍无法进入，请使用建议浏览器，并联系系统管理员检查前端静态资源。')
      )
      if (window.console && typeof window.console.error === 'function') {
        window.console.error('Failed to start frontend application:', error)
      }
    }
  }

  window.__APP_BROWSER_COMPATIBILITY__ = state

  if (!state.compatible) {
    showPanel()
    setText('browser-compatibility-browser', bootText('检测到：{0}', [browser]))
    setText('browser-compatibility-missing', bootText('缺少能力：{0}', [missing.join(bootText('、'))]))
    return
  }

  var recovery = window.__APP_STARTUP_RECOVERY__
  if (recovery) {
    recovery.install({ onFailure: function (failure) {
      showPanel()
      setText('browser-compatibility-title', failure.title)
      setText('browser-compatibility-description', failure.description)
      setText('browser-compatibility-browser', bootText('检测到：{0}', [browser]))
      setText('browser-compatibility-missing', failure.code === 'storage'
        ? '请允许本站使用浏览器存储，或检查隐私设置；不会清除已有登录和偏好。'
        : '可重新加载最新页面；如仍失败，请复制诊断信息联系管理员。')
      var actions = getElement('startup-actions')
      var details = getElement('startup-diagnostics')
      var text = ['code=' + failure.code, 'build=' + failure.buildId,
        'resource=' + failure.resourcePath, failure.detail,
        failure.newBuildAvailable ? 'newBuild=' + failure.latestBuildId : ''].filter(Boolean).join('\n')
      if (actions) actions.hidden = false
      if (details) { details.hidden = false; details.textContent = text }
      var retry = getElement('startup-retry')
      if (retry) retry.onclick = function () { recovery.retry() }
      var copy = getElement('startup-copy')
      if (copy) copy.onclick = function () {
        if (window.navigator.clipboard && window.navigator.clipboard.writeText) {
          window.navigator.clipboard.writeText(text).catch(function () { if (details) details.hidden = false })
        }
      }
    } })
  }
  var entryMeta = document.querySelector ? document.querySelector('meta[name="app-entry-url"]') : null
  var appEntry = document.createElement('script')
  appEntry.type = 'module'
  appEntry.src = entryMeta ? entryMeta.content : '/app-entry.js'
  appEntry.onerror = function (error) {
    state.showStartupFailure(error, { phase: 'entry', resourceUrl: appEntry.src })
  }
  document.head.appendChild(appEntry)
})(window, document)
