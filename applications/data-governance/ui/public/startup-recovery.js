(function (window, document) {
  'use strict'

  var installed = false
  var mounted = false
  var buildId = ''
  var onFailure = null
  var failurePromise = null
  var timeoutMs = 5000
  var modulePattern = /Failed to fetch dynamically imported module|error loading dynamically imported module|Importing a module script failed|Failed to load module script|Loading (?:CSS )?chunk [\w-]+ failed|ChunkLoadError/i

  function messageOf(error) {
    try { return String(error && error.message || error || '').slice(0, 4000) } catch (ignored) { return '' }
  }

  function safeText(value, limit) {
    return String(value || '')
      .replace(/(?:https?:)?\/\/[^\s"'<>]+/gi, '[URL]')
      .replace(/[?#][^\s"'<>]*/g, '[参数已隐藏]')
      .replace(/\b(?:bearer\s+\S+|eyJ[\w.-]+)\b/gi, '[已隐藏]')
      .replace(/((?:access[_-]?token|refresh[_-]?token|token|password|passwd|secret|api[_-]?key|authorization)\s*[=:]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi, '$1[已隐藏]')
      .replace(/[\x00-\x1f\x7f]/g, ' ').slice(0, limit || 180)
  }

  function resourceOf(value) {
    if (!value) return null
    try {
      var url = new window.URL(String(value), window.location.href)
      var origin = new window.URL(window.location.href).origin
      if (url.protocol !== 'http:' && url.protocol !== 'https:') return null
      return { pathname: url.pathname, sameOrigin: url.origin === origin, hasCredentials: !!(url.username || url.password) }
    } catch (ignored) { return null }
  }

  function pathForDisplay(resource) {
    if (!resource) return ''
    return safeText(resource.pathname.replace(/\/(token|password|secret|api[_-]?key)\/[^/]+/gi, '/$1/[已隐藏]'), 240)
  }

  function inferredResource(message) {
    var match = message.match(/(?:https?:\/\/|\/)[^\s"'<>]+\.(?:m?js|css)(?:[?#][^\s"'<>]*)?/i)
    return match ? match[0] : ''
  }

  // 每次诊断请求都有终点；超时后即使旧浏览器不能取消请求，也不再等待它。
  function request(path, method, readJson) {
    return new window.Promise(function (resolve) {
      var done = false
      var controller = typeof window.AbortController === 'function' ? new window.AbortController() : null
      var timer = window.setTimeout(function () {
        finish(null)
        if (controller) controller.abort()
      }, timeoutMs)
      function finish(value) {
        if (done) return
        done = true
        window.clearTimeout(timer)
        resolve(value)
      }
      var options = { method: method, cache: 'no-store', credentials: 'same-origin', redirect: 'manual', referrerPolicy: 'no-referrer' }
      if (controller) options.signal = controller.signal
      try {
        window.Promise.resolve(window.fetch(path, options)).then(function (response) {
          if (!response || response.type === 'opaqueredirect' || response.redirected) return finish(null)
          if (!readJson) return finish(response)
          if (!response.ok) return finish(null)
          // 版本探针只消费 JSON；不把响应体、错误文本或远端秘密带进详情。
          return window.Promise.resolve(response.json()).then(function (data) { finish(data) }, function () { finish(null) })
        }, function () { finish(null) }).then(null, function () { finish(null) })
      } catch (ignored) { finish(null) }
    })
  }

  var labels = {
    offline: ['网络处于离线状态', '请恢复网络连接后点击重试。', true],
    module_load: ['应用模块加载失败', '浏览器未能加载应用模块。请重试；若持续出现，请联系管理员检查静态资源。', true],
    resource404: ['应用资源不存在', '服务器未找到当前页面引用的静态资源，请重试获取最新页面。', true],
    html_mime: ['应用资源类型异常', '静态资源返回了 HTML 页面，请联系管理员检查资源路径和代理配置。', false],
    network_or_tls: ['资源连接失败', '无法完成资源请求，可能涉及网络、代理或证书。请检查浏览器网络提示后重试。', true],
    storage: ['浏览器存储访问失败', '请检查站点存储权限或浏览器隐私设置；系统不会清除登录信息或本地数据。', false],
    script_error: ['应用启动执行失败', '应用执行时发生错误，请联系管理员并提供下方诊断信息。', false]
  }

  function currentBuild() {
    if (buildId) return buildId
    var meta = document.querySelector && document.querySelector('meta[name="app-build-id"]')
    return meta ? meta.getAttribute('content') || '' : ''
  }

  function diagnose(error, context) {
    context = context || {}
    var message = messageOf(error)
    var htmlMime = /(?:module script|JavaScript|stylesheet).*MIME.*(?:text\/html|application\/xhtml\+xml)/i.test(message)
    var isModule = modulePattern.test(message) || htmlMime
    var resource = resourceOf(context.resourceUrl || (isModule ? inferredResource(message) : ''))
    var code = 'script_error'
    var status = ''
    var phase = /^(bootstrap|import|mount|resource|preload|entry|startup)$/.test(context.phase || '') ? context.phase : 'startup'
    var storage = /QuotaExceededError|NS_ERROR_DOM_QUOTA_REACHED|(?:localStorage|sessionStorage|indexedDB).*(?:denied|disabled|quota|access)|(?:access|read).*(?:localStorage|sessionStorage).*denied/i.test(message) || (error && /QuotaExceededError/.test(error.name || ''))
    if (storage) code = 'storage'
    else if (window.navigator && window.navigator.onLine === false) code = 'offline'
    else if (htmlMime) code = 'html_mime'
    else if (isModule) code = 'module_load'
    else if (resource || /ERR_(?:CERT_|SSL_|CONNECTION_|NAME_NOT_RESOLVED)|certificate.*(?:expired|invalid)|SSL_ERROR/i.test(message)) code = 'network_or_tls'

    var canProbe = code !== 'offline' && code !== 'storage' && (isModule || resource)
    var probe = canProbe && resource && resource.sameOrigin && !resource.hasCredentials && resource.pathname.indexOf('//') !== 0 && typeof window.fetch === 'function'
      ? request(resource.pathname, 'HEAD', false) : window.Promise.resolve(null)
    var manifestMeta = document.querySelector && document.querySelector('meta[name="app-build-info-url"]')
    var manifestPath = manifestMeta && /^\/(?:[A-Za-z0-9_-]+\/)*build-info\.json$/.test(manifestMeta.content)
      ? manifestMeta.content : '/build-info.json'
    var manifest = canProbe && typeof window.fetch === 'function' ? request(manifestPath, 'GET', true) : window.Promise.resolve(null)
    return window.Promise.all([probe, manifest]).then(function (results) {
      var response = results[0]
      var info = results[1]
      if (response) {
        status = String(response.status || '')
        var mime = response.headers && response.headers.get ? response.headers.get('content-type') || '' : ''
        if (response.status === 404 || response.status === 410) code = 'resource404'
        else if (/\b(?:text\/html|application\/xhtml\+xml)\b/i.test(mime)) code = 'html_mime'
        else if (response.status >= 400) code = 'network_or_tls'
      }
      var current = currentBuild()
      var latest = info && typeof info.buildId === 'string' ? info.buildId : ''
      // 仅使用构建标识，不展示任意远端 JSON 字段。没有有效当前标识时不能证明版本变更。
      var validId = /^[a-zA-Z0-9._-]{1,128}$/
      var changed = validId.test(current) && validId.test(latest) && latest !== current
      var label = labels[code]
      var result = {
        code: code,
        title: label[0],
        description: label[1],
        detail: 'phase=' + phase + '; code=' + code + (status ? '; HTTP=' + status : ''),
        recoverable: label[2],
        resourcePath: pathForDisplay(resource),
        buildId: validId.test(current) ? current : '',
        newBuildAvailable: !!changed
      }
      if (changed) {
        result.latestBuildId = latest
        if (code !== 'script_error' && code !== 'storage' && code !== 'offline') {
          result.description = '检测到服务器已有新版本，请点击重试加载最新页面。'
          result.recoverable = true
        }
      }
      return result
    })
  }

  function reportFailure(error, context) {
    if (mounted) return window.Promise.resolve(null)
    if (failurePromise) return failurePromise
    failurePromise = diagnose(error, context).then(function (failure) {
      if (!mounted && typeof onFailure === 'function') {
        try { onFailure(failure) } catch (ignored) { /* 展示失败不产生递归启动错误。 */ }
      }
      return failure
    })
    return failurePromise
  }

  function captureResource(event) {
    if (mounted) return
    var target = event.target || event.srcElement
    var tag = target && String(target.tagName || '').toLowerCase()
    if (tag !== 'script' && tag !== 'link') return
    if (tag === 'link' && !/^(stylesheet|modulepreload)$/i.test(String(target.rel || ''))) return
    var url = tag === 'script' ? target.src : target.href
    var resource = resourceOf(url)
    if (!resource || !resource.sameOrigin || resource.hasCredentials) return
    reportFailure(new Error('Resource load failed'), { phase: 'resource', resourceUrl: url })
  }

  function capturePreload(event) {
    if (!mounted) reportFailure(event.payload || new Error('Failed to load module script'), { phase: 'preload' })
    // 不阻止默认行为，模块运行时错误仍交给原本的异常链处理。
  }

  function install(options) {
    options = options || {}
    if (typeof options.buildId === 'string') buildId = options.buildId
    if (typeof options.onFailure === 'function') onFailure = options.onFailure
    if (!installed) {
      installed = true
      window.addEventListener('error', captureResource, true)
      window.addEventListener('vite:preloadError', capturePreload)
    }
    return api
  }

  function markMounted() {
    mounted = true
    if (installed) {
      window.removeEventListener('error', captureResource, true)
      window.removeEventListener('vite:preloadError', capturePreload)
    }
  }

  function retry() {
    // 只在显式操作时导航，保留路由上下文；绝不输出含查询参数/片段的 URL。
    var url = new window.URL(window.location.href)
    url.searchParams.set('__app_reload', String(new Date().getTime()))
    window.location.replace(url.href)
  }

  var api = { install: install, diagnose: diagnose, reportFailure: reportFailure, retry: retry, markMounted: markMounted }
  window.__APP_STARTUP_RECOVERY__ = api
})(window, document)
