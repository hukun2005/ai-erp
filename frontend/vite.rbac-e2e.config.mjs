import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

/** RBAC E2E 专用 Vite 配置：把 /api 代理到隔离后端端口 8010。 */
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5180,
    strictPort: true,
    open: false,
    // 并行 E2E 会在 e2e/ 下产生临时目录；忽略以免文件监听 EBUSY 影响本套用例
    watch: {
      ignored: [
        '**/e2e/**',
        '**/.tmp-*/**',
        '**/test-results/**',
        '**/playwright-report/**',
        '**/dist/**',
      ],
    },
    proxy: {
      '/api': { target: 'http://127.0.0.1:8010', changeOrigin: true },
      '/uploads': { target: 'http://127.0.0.1:8010', changeOrigin: true },
    },
  },
  define: { __AI_ERP_BUILD_FLAVOR__: JSON.stringify('modern') },
})
