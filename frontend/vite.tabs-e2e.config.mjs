import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

/** P0 权限感知标签 E2E 专用 Vite 配置：把 /api 代理到隔离后端端口 8016。 */
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5186,
    strictPort: true,
    open: false,
    watch: {
      // 并行协作时其他 agent 会以原子写方式在 src 下生成 .*.tmpdir 临时目录；
      // 轮询 + 忽略临时目录，避免 Windows 上 chokidar EBUSY 把 E2E 的 Vite 服务带崩。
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
      '/api': { target: 'http://127.0.0.1:8016', changeOrigin: true },
      '/uploads': { target: 'http://127.0.0.1:8016', changeOrigin: true },
    },
  },
  define: { __AI_ERP_BUILD_FLAVOR__: JSON.stringify('modern') },
})
