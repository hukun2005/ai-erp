import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const PHASE = process.env.UIUX3_PHASE || 'after'
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/UIUX_3_0', PHASE)
const VIEWPORTS = [
  { key: '1920x1080', width: 1920, height: 1080 },
  { key: '1600x900', width: 1600, height: 900 },
  { key: '1440x900', width: 1440, height: 900 },
  { key: '1366x768', width: 1366, height: 768 },
  { key: '1280x800', width: 1280, height: 800 },
]
const PAGES = [
  { key: 'dashboard', title: '经营看板', path: '/dashboard' },
  { key: 'decision-center', title: '经营驾驶舱', path: '/decision-center' },
  { key: 'ai-center', title: 'AI 智能中心', path: '/ai-hub' },
  { key: 'sales-center', title: '销售中心', path: '/sales-center' },
  { key: 'purchase-center', title: '采购中心', path: '/purchase-center' },
  { key: 'inventory-center', title: '库存中心', path: '/inventory-center' },
  { key: 'warehouse-center', title: '仓储中心', path: '/warehouse-center' },
  { key: 'production-center', title: '生产中心', path: '/production-center' },
  { key: 'finance-center', title: '财务中心', path: '/finance-center' },
  { key: 'bom-center', title: 'BOM 中心', path: '/bom-center' },
  { key: 'system-center', title: '系统管理中心', path: '/system-center' },
]

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

const overflowDelta = (page) =>
  page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)

test('UIUX 3.0 多分辨率业务页面截图与整体横向溢出检查', async ({ page }) => {
  test.setTimeout(300_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)

  for (const viewport of VIEWPORTS) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    for (const item of PAGES) {
      await page.goto(`/#${item.path}`)
      await expect(page.getByRole('heading', { name: item.title, exact: false }).first()).toBeVisible({ timeout: 30_000 })
      await page.waitForTimeout(250)
      await expect
        .poll(() => overflowDelta(page), { message: `${viewport.key} ${item.key} 整体横向溢出`, timeout: 15_000 })
        .toBeLessThanOrEqual(1)
      await page.screenshot({ path: resolve(QA_DIR, `${viewport.key}-${item.key}.png`), fullPage: true })
    }
  }
})

test('UIUX 3.0 深色主题关键页面可读且无整体横向溢出', async ({ page }) => {
  test.setTimeout(120_000)
  mkdirSync(QA_DIR, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })
  await login(page)
  await page.evaluate(() => localStorage.setItem('erp.ui.theme', 'dark'))
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  for (const item of PAGES.filter((p) => ['dashboard', 'sales-center', 'production-center', 'bom-center', 'finance-center', 'system-center'].includes(p.key))) {
    await page.goto(`/#${item.path}`)
    await expect(page.getByRole('heading', { name: item.title, exact: false }).first()).toBeVisible({ timeout: 30_000 })
    await page.waitForTimeout(250)
    await expect.poll(() => overflowDelta(page), { timeout: 15_000 }).toBeLessThanOrEqual(1)
    await page.screenshot({ path: resolve(QA_DIR, `dark-1440x900-${item.key}.png`), fullPage: true })
  }
})
