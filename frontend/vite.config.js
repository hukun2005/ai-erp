import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 两套运行环境共用同一份前端源码，只有编译目标不同：
//   production（默认）—— Windows 10/11 主版本，Electron 45（Chromium 140+），
//                        沿用 Vite 默认目标（modules），对局域网浏览器访问也保持较宽兼容。
//   win7                —— Windows 7 兼容版，Electron 22（Chromium 108），显式声明
//                        chrome108，防止后续引入 108 不支持的语法。
// 业务页面里不要写任何系统/内核判断，差异只存在于构建配置。
export default defineConfig(({ mode }) => {
  const isWin7 = mode === 'win7'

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
      target: isWin7 ? 'chrome108' : 'modules',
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
      __AI_ERP_BUILD_FLAVOR__: JSON.stringify(isWin7 ? 'win7' : 'modern'),
    },
  }
})
