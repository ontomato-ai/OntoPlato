// vite.config.js
import { defineConfig, loadEnv } from "file:///E:/AiProject/data-gov-0.2.0/data-sync-service/frontend/node_modules/vite/dist/node/index.js";
import vue from "file:///E:/AiProject/data-gov-0.2.0/data-sync-service/frontend/node_modules/@vitejs/plugin-vue/dist/index.mjs";
import path from "path";
var __vite_injected_original_dirname = "E:\\AiProject\\data-gov-0.2.0\\data-sync-service\\frontend";
var vite_config_default = defineConfig(({ mode }) => {
  const env = loadEnv(mode, __vite_injected_original_dirname, "");
  const apiProxyTarget = process.env.VITE_API_PROXY_TARGET || env.VITE_API_PROXY_TARGET || "http://localhost:19081";
  const pluginName = process.env.VITE_PLUGIN_NAME || env.VITE_PLUGIN_NAME || "remote.data_sync_service";
  const proxyBasePath = `/api/v1/plugins/remote-ui/${encodeURIComponent(pluginName)}/ui/`;
  const basePath = process.env.VITE_BASE_PATH || env.VITE_BASE_PATH || (mode === "production" ? proxyBasePath : "/");
  return {
    base: basePath,
    plugins: [vue()],
    resolve: {
      alias: {
        "@": path.resolve(__vite_injected_original_dirname, "./src")
      }
    },
    server: {
      port: parseInt(process.env.VITE_PORT || env.VITE_PORT || "13081"),
      host: "0.0.0.0",
      allowedHosts: true,
      // Manual refresh/restart is required so long-running operations are not interrupted.
      watch: null,
      hmr: false,
      proxy: {
        "/api": {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true
        }
      }
    },
    preview: {
      port: parseInt(process.env.VITE_PREVIEW_PORT || env.VITE_PREVIEW_PORT || "18081"),
      host: "0.0.0.0",
      proxy: {
        "/api": {
          target: apiProxyTarget,
          changeOrigin: true,
          ws: true
        }
      }
    }
  };
});
export {
  vite_config_default as default
};
//# sourceMappingURL=data:application/json;base64,ewogICJ2ZXJzaW9uIjogMywKICAic291cmNlcyI6IFsidml0ZS5jb25maWcuanMiXSwKICAic291cmNlc0NvbnRlbnQiOiBbImNvbnN0IF9fdml0ZV9pbmplY3RlZF9vcmlnaW5hbF9kaXJuYW1lID0gXCJFOlxcXFxBaVByb2plY3RcXFxcZGF0YS1nb3YtMC4yLjBcXFxcZGF0YS1zeW5jLXNlcnZpY2VcXFxcZnJvbnRlbmRcIjtjb25zdCBfX3ZpdGVfaW5qZWN0ZWRfb3JpZ2luYWxfZmlsZW5hbWUgPSBcIkU6XFxcXEFpUHJvamVjdFxcXFxkYXRhLWdvdi0wLjIuMFxcXFxkYXRhLXN5bmMtc2VydmljZVxcXFxmcm9udGVuZFxcXFx2aXRlLmNvbmZpZy5qc1wiO2NvbnN0IF9fdml0ZV9pbmplY3RlZF9vcmlnaW5hbF9pbXBvcnRfbWV0YV91cmwgPSBcImZpbGU6Ly8vRTovQWlQcm9qZWN0L2RhdGEtZ292LTAuMi4wL2RhdGEtc3luYy1zZXJ2aWNlL2Zyb250ZW5kL3ZpdGUuY29uZmlnLmpzXCI7aW1wb3J0IHsgZGVmaW5lQ29uZmlnLCBsb2FkRW52IH0gZnJvbSAndml0ZSdcbmltcG9ydCB2dWUgZnJvbSAnQHZpdGVqcy9wbHVnaW4tdnVlJ1xuaW1wb3J0IHBhdGggZnJvbSAncGF0aCdcblxuZXhwb3J0IGRlZmF1bHQgZGVmaW5lQ29uZmlnKCh7IG1vZGUgfSkgPT4ge1xuICBjb25zdCBlbnYgPSBsb2FkRW52KG1vZGUsIF9fZGlybmFtZSwgJycpXG4gIGNvbnN0IGFwaVByb3h5VGFyZ2V0ID0gcHJvY2Vzcy5lbnYuVklURV9BUElfUFJPWFlfVEFSR0VUIHx8IGVudi5WSVRFX0FQSV9QUk9YWV9UQVJHRVQgfHwgJ2h0dHA6Ly9sb2NhbGhvc3Q6MTkwODEnXG4gIGNvbnN0IHBsdWdpbk5hbWUgPSBwcm9jZXNzLmVudi5WSVRFX1BMVUdJTl9OQU1FIHx8IGVudi5WSVRFX1BMVUdJTl9OQU1FIHx8ICdyZW1vdGUuZGF0YV9zeW5jX3NlcnZpY2UnXG4gIGNvbnN0IHByb3h5QmFzZVBhdGggPSBgL2FwaS92MS9wbHVnaW5zL3JlbW90ZS11aS8ke2VuY29kZVVSSUNvbXBvbmVudChwbHVnaW5OYW1lKX0vdWkvYFxuICBjb25zdCBiYXNlUGF0aCA9IHByb2Nlc3MuZW52LlZJVEVfQkFTRV9QQVRIIHx8IGVudi5WSVRFX0JBU0VfUEFUSCB8fCAobW9kZSA9PT0gJ3Byb2R1Y3Rpb24nID8gcHJveHlCYXNlUGF0aCA6ICcvJylcblxuICByZXR1cm4ge1xuICAgIGJhc2U6IGJhc2VQYXRoLFxuICAgIHBsdWdpbnM6IFt2dWUoKV0sXG4gICAgcmVzb2x2ZToge1xuICAgICAgYWxpYXM6IHtcbiAgICAgICAgJ0AnOiBwYXRoLnJlc29sdmUoX19kaXJuYW1lLCAnLi9zcmMnKVxuICAgICAgfVxuICAgIH0sXG4gICAgc2VydmVyOiB7XG4gICAgICBwb3J0OiBwYXJzZUludChwcm9jZXNzLmVudi5WSVRFX1BPUlQgfHwgZW52LlZJVEVfUE9SVCB8fCAnMTMwODEnKSxcbiAgICAgIGhvc3Q6ICcwLjAuMC4wJyxcbiAgICAgIGFsbG93ZWRIb3N0czogdHJ1ZSxcbiAgICAgIC8vIE1hbnVhbCByZWZyZXNoL3Jlc3RhcnQgaXMgcmVxdWlyZWQgc28gbG9uZy1ydW5uaW5nIG9wZXJhdGlvbnMgYXJlIG5vdCBpbnRlcnJ1cHRlZC5cbiAgICAgIHdhdGNoOiBudWxsLFxuICAgICAgaG1yOiBmYWxzZSxcbiAgICAgIHByb3h5OiB7XG4gICAgICAgICcvYXBpJzoge1xuICAgICAgICAgIHRhcmdldDogYXBpUHJveHlUYXJnZXQsXG4gICAgICAgICAgY2hhbmdlT3JpZ2luOiB0cnVlLFxuICAgICAgICAgIHdzOiB0cnVlXG4gICAgICAgIH1cbiAgICAgIH1cbiAgICB9LFxuICAgIHByZXZpZXc6IHtcbiAgICAgIHBvcnQ6IHBhcnNlSW50KHByb2Nlc3MuZW52LlZJVEVfUFJFVklFV19QT1JUIHx8IGVudi5WSVRFX1BSRVZJRVdfUE9SVCB8fCAnMTgwODEnKSxcbiAgICAgIGhvc3Q6ICcwLjAuMC4wJyxcbiAgICAgIHByb3h5OiB7XG4gICAgICAgICcvYXBpJzoge1xuICAgICAgICAgIHRhcmdldDogYXBpUHJveHlUYXJnZXQsXG4gICAgICAgICAgY2hhbmdlT3JpZ2luOiB0cnVlLFxuICAgICAgICAgIHdzOiB0cnVlXG4gICAgICAgIH1cbiAgICAgIH1cbiAgICB9XG4gIH1cbn0pXG4iXSwKICAibWFwcGluZ3MiOiAiO0FBQThWLFNBQVMsY0FBYyxlQUFlO0FBQ3BZLE9BQU8sU0FBUztBQUNoQixPQUFPLFVBQVU7QUFGakIsSUFBTSxtQ0FBbUM7QUFJekMsSUFBTyxzQkFBUSxhQUFhLENBQUMsRUFBRSxLQUFLLE1BQU07QUFDeEMsUUFBTSxNQUFNLFFBQVEsTUFBTSxrQ0FBVyxFQUFFO0FBQ3ZDLFFBQU0saUJBQWlCLFFBQVEsSUFBSSx5QkFBeUIsSUFBSSx5QkFBeUI7QUFDekYsUUFBTSxhQUFhLFFBQVEsSUFBSSxvQkFBb0IsSUFBSSxvQkFBb0I7QUFDM0UsUUFBTSxnQkFBZ0IsNkJBQTZCLG1CQUFtQixVQUFVLENBQUM7QUFDakYsUUFBTSxXQUFXLFFBQVEsSUFBSSxrQkFBa0IsSUFBSSxtQkFBbUIsU0FBUyxlQUFlLGdCQUFnQjtBQUU5RyxTQUFPO0FBQUEsSUFDTCxNQUFNO0FBQUEsSUFDTixTQUFTLENBQUMsSUFBSSxDQUFDO0FBQUEsSUFDZixTQUFTO0FBQUEsTUFDUCxPQUFPO0FBQUEsUUFDTCxLQUFLLEtBQUssUUFBUSxrQ0FBVyxPQUFPO0FBQUEsTUFDdEM7QUFBQSxJQUNGO0FBQUEsSUFDQSxRQUFRO0FBQUEsTUFDTixNQUFNLFNBQVMsUUFBUSxJQUFJLGFBQWEsSUFBSSxhQUFhLE9BQU87QUFBQSxNQUNoRSxNQUFNO0FBQUEsTUFDTixjQUFjO0FBQUE7QUFBQSxNQUVkLE9BQU87QUFBQSxNQUNQLEtBQUs7QUFBQSxNQUNMLE9BQU87QUFBQSxRQUNMLFFBQVE7QUFBQSxVQUNOLFFBQVE7QUFBQSxVQUNSLGNBQWM7QUFBQSxVQUNkLElBQUk7QUFBQSxRQUNOO0FBQUEsTUFDRjtBQUFBLElBQ0Y7QUFBQSxJQUNBLFNBQVM7QUFBQSxNQUNQLE1BQU0sU0FBUyxRQUFRLElBQUkscUJBQXFCLElBQUkscUJBQXFCLE9BQU87QUFBQSxNQUNoRixNQUFNO0FBQUEsTUFDTixPQUFPO0FBQUEsUUFDTCxRQUFRO0FBQUEsVUFDTixRQUFRO0FBQUEsVUFDUixjQUFjO0FBQUEsVUFDZCxJQUFJO0FBQUEsUUFDTjtBQUFBLE1BQ0Y7QUFBQSxJQUNGO0FBQUEsRUFDRjtBQUNGLENBQUM7IiwKICAibmFtZXMiOiBbXQp9Cg==
