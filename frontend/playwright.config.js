import { defineConfig } from '@playwright/test'

// 端到端测试连接真实后端（uvicorn + 临时 SQLite，首次启动会写入演示数据）与真实前端 Vite 开发服务。
// 不使用任何 mock 接口。
export default defineConfig({
  testDir: './e2e',
  timeout: 90_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list'], ['html', { outputFolder: 'playwright-report', open: 'never' }]],
  use: {
    baseURL: 'http://localhost:5173',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  webServer: [
    {
      command:
        'python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --log-level info > uvicorn-e2e.log 2>&1',
      cwd: '../backend',
      url: 'http://127.0.0.1:8000/api/health',
      reuseExistingServer: true,
      timeout: 180_000,
      env: { SCHEDULER_ENABLED: '0', AI_ERP_SEED_DEMO: '1' },
    },
    {
      command: 'npm run dev -- --port 5173 --strictPort',
      cwd: '.',
      url: 'http://localhost:5173',
      reuseExistingServer: true,
      timeout: 180_000,
    },
  ],
})
