import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'
import path from 'path'

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, __dirname, '')
  const apiProxyTarget = process.env.VITE_API_PROXY_TARGET || env.VITE_API_PROXY_TARGET || 'http://localhost:19081'
  const pluginName = process.env.VITE_PLUGIN_NAME || env.VITE_PLUGIN_NAME || 'remote.data_sync_service'
  const proxyBasePath = `/api/v1/plugins/remote-ui/${encodeURIComponent(pluginName)}/ui/`
  const basePath = process.env.VITE_BASE_PATH || env.VITE_BASE_PATH || (mode === 'production' ? proxyBasePath : '/')

  return {
    // 本机可能通过junction复用主前端依赖，必须使用独立的依赖预构建目录。
    cacheDir: path.resolve(__dirname, 'node_modules/.vite-data-sync-frontend'),
    base: basePath,
    plugins: [vue()],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src')
      }
    },
    server: {
      port: parseInt(process.env.VITE_PORT || env.VITE_PORT || '13081'),
      host: '0.0.0.0',
      allowedHosts: true,
      // Manual refresh/restart is required so long-running operations are not interrupted.
      watch: null,
      hmr: false,
      proxy: {
        '/api': {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true
        }
      }
    },
    preview: {
      port: parseInt(process.env.VITE_PREVIEW_PORT || env.VITE_PREVIEW_PORT || '18081'),
      host: '0.0.0.0',
      proxy: {
        '/api': {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true
        }
      }
    }
  }
})
