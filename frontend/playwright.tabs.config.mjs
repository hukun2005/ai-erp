import { defineConfig } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * P0 权限感知标签 / 账号隔离 E2E 专用配置：
 * 独立端口（5186 → 8016）+ 每次运行全新的临时 SQLite 数据目录，真实 FastAPI + 真实前端（不 mock 业务接口）。
 * 运行：npx playwright test -c playwright.tabs.config.mjs
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const DATA_DIR = join(tmpdir(), `ai-erp-tabs-e2e-data-${process.pid}-${Date.now()}`)
mkdirSync(DATA_DIR, { recursive: true })
const DB_FILE = join(DATA_DIR, 'tabs-e2e.db').replace(/\\/g, '/')

export default defineConfig({
  testDir: './e2e',
  testMatch: 'uiux-tabs-*.spec.js',
  outputDir: './.tmp-tabs-e2e/test-results',
  timeout: 240_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5186',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'off',
  },
  webServer: [
    {
      command:
        'python -m uvicorn app.main:app --host 127.0.0.1 --port 8016 --log-level warning > tabs-uvicorn-e2e.log 2>&1',
      cwd: resolve(HERE, '../backend'),
      url: 'http://127.0.0.1:8016/api/health',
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
      command: 'npx vite --config vite.tabs-e2e.config.mjs --port 5186 --strictPort',
      cwd: HERE,
      url: 'http://localhost:5186',
      reuseExistingServer: false,
      timeout: 180_000,
      env: { ...process.env },
    },
  ],
})
