import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 只面向当前支持的现代环境（Windows 10/11 桌面端 Electron 45+ 与主流浏览器）。
// Windows 7 / Chromium 108 专项构建已移除，不再降级编译目标。
export default defineConfig(() => {
  return {
    plugins: [vue()],
    server: {
      port: 5173,
      open: true,
      proxy: {
        '/api': {
          target: 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
        '/uploads': {
          target: 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
      },
    },
    build: {
      target: 'modules',
      // 图表库与组件库单独成块：应用代码改动时这两个大依赖不用重复下载
      rollupOptions: {
        output: {
          manualChunks: {
            echarts: ['echarts'],
            'element-plus': ['element-plus', '@element-plus/icons-vue'],
          },
        },
      },
      chunkSizeWarningLimit: 1200,
    },
    define: {
      __AI_ERP_BUILD_FLAVOR__: JSON.stringify('modern'),
    },
  }
})
