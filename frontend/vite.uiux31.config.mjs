import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

/** UI/UX 3.1 视觉验收 E2E 专用 Vite 配置：/api 代理到隔离后端端口 8017。 */
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5187,
    strictPort: true,
    open: false,
    watch: {
      usePolling: true,
      interval: 400,
      binaryInterval: 400,
      ignored: [
        '**/e2e/**',
        '**/.tmp-*/**',
        '**/.*.tmpdir/**',
        '**/*.tmpdir/**',
        '**/test-results/**',
        '**/playwright-report/**',
        '**/dist/**',
      ],
    },
    proxy: {
      '/api': { target: 'http://127.0.0.1:8017', changeOrigin: true },
      '/uploads': { target: 'http://127.0.0.1:8017', changeOrigin: true },
    },
  },
  define: { __AI_ERP_BUILD_FLAVOR__: JSON.stringify('modern') },
})
