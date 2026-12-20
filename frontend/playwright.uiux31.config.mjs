import { defineConfig } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * UI/UX 3.1 视觉/密度/多分辨率验收专用配置：
 * 独立端口（5187 → 8017）+ 每次运行全新的临时 SQLite 数据目录，真实 FastAPI + 真实前端。
 * 运行：npx playwright test -c playwright.uiux31.config.mjs
 * 修改前截图：UIUX31_PHASE=before；修改后：UIUX31_PHASE=after（默认）。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const DATA_DIR = join(tmpdir(), `ai-erp-uiux31-e2e-${process.pid}-${Date.now()}`)
mkdirSync(DATA_DIR, { recursive: true })
const DB_FILE = join(DATA_DIR, 'uiux31-e2e.db').replace(/\\/g, '/')
const PYTHON = process.env.AI_ERP_PYTHON || 'python'

export default defineConfig({
  testDir: './e2e',
  testMatch: 'uiux3-1-*.spec.js',
  outputDir: './.tmp-uiux31-e2e/test-results',
  timeout: 600_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  reporter: [['list']],
  use: {
    baseURL: 'http://localhost:5187',
    viewport: { width: 1440, height: 900 },
    screenshot: 'only-on-failure',
    trace: 'off',
  },
  webServer: [
    {
      command: `${PYTHON} -m uvicorn app.main:app --host 127.0.0.1 --port 8017 --log-level warning > uiux31-uvicorn.log 2>&1`,
      cwd: resolve(HERE, '../backend'),
      url: 'http://127.0.0.1:8017/api/health',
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
      command: 'npx vite --config vite.uiux31.config.mjs --port 5187 --strictPort',
      cwd: HERE,
      url: 'http://localhost:5187',
      reuseExistingServer: false,
      timeout: 180_000,
      env: { ...process.env },
    },
  ],
})
