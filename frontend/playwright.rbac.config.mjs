import { defineConfig } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * RBAC 动态导航 E2E 专用配置：独立端口 + 独立临时 SQLite 库，
 * 避免与开发库/其他并行 E2E 实例共用端口或污染演示数据。
 * 运行：npx playwright test -c playwright.rbac.config.mjs
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
// 每次运行使用新的临时数据目录（系统临时目录），从干净演示库开始且不影响开发库
const DATA_DIR = join(tmpdir(), `ai-erp-rbac-e2e-data-${process.pid}-${Date.now()}`)
mkdirSync(DATA_DIR, { recursive: true })
const DB_FILE = join(DATA_DIR, 'rbac-e2e.db').replace(/\\/g, '/')

export default defineConfig({
  testDir: './e2e',
  testMatch: 'rbac-dynamic.spec.js',
  outputDir: './.tmp-rbac-e2e/test-results',
  timeout: 150_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5180',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'off',
  },
  webServer: [
    {
      command:
        'python -m uvicorn app.main:app --host 127.0.0.1 --port 8010 --log-level warning > rbac-uvicorn-e2e.log 2>&1',
      cwd: resolve(HERE, '../backend'),
      url: 'http://127.0.0.1:8010/api/health',
      reuseExistingServer: false,
      timeout: 180_000,
      env: {
        ...process.env,
        SCHEDULER_ENABLED: '0',
        AI_ERP_SEED_DEMO: '1',
        AI_ERP_DATA_DIR: DATA_DIR,
        DATABASE_URL: `sqlite:///${DB_FILE}`,
      },
    },
    {
      command: 'npx vite --config vite.rbac-e2e.config.mjs --port 5180 --strictPort',
      cwd: HERE,
      url: 'http://localhost:5180',
      reuseExistingServer: false,
      timeout: 180_000,
      env: { ...process.env },
    },
  ],
})
