import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }

const VIEWPORTS = [
  { key: 'desktop-1920x1080', width: 1920, height: 1080 },
  { key: 'laptop-1440x900', width: 1440, height: 900 },
  { key: 'laptop-1366x768', width: 1366, height: 768 },
  { key: 'tablet-768x1024', width: 768, height: 1024 },
  { key: 'mobile-390x844', width: 390, height: 844 },
]

const PAGES = [
  { key: 'dashboard', title: '经营看板', path: '/dashboard' },
  { key: 'decision-center', title: '经营驾驶舱', path: '/decision-center' },
  { key: 'sales-center', title: '销售中心', path: '/sales-center' },
  { key: 'purchase-center', title: '采购中心', path: '/purchase-center' },
  { key: 'partner-center', title: '客户与供应商中心', path: '/partner-center' },
  { key: 'inventory-center', title: '库存中心', path: '/inventory-center' },
  { key: 'warehouse-center', title: '仓储中心', path: '/warehouse-center' },
  { key: 'bom-center', title: 'BOM 中心', path: '/bom-center' },
  { key: 'production-center', title: '生产中心', path: '/production-center' },
  { key: 'quality', title: '质量管理中心', path: '/quality' },
  { key: 'finance-center', title: '财务中心', path: '/finance-center' },
  { key: 'ai-hub', title: 'AI 智能中心', path: '/ai-hub' },
  { key: 'system-center', title: '系统管理中心', path: '/system-center' },
]

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function assertNoHorizontalOverflow(page) {
  await expect
    .poll(async () => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), {
      message: '页面不应出现横向溢出',
      timeout: 15_000,
    })
    .toBeLessThanOrEqual(1)
}

for (const viewport of VIEWPORTS) {
  test.describe(`视觉与响应式 ${viewport.key}`, () => {
    test.use({ viewport: { width: viewport.width, height: viewport.height } })

    test('主要业务中心无横向溢出并保存真实运行截图', async ({ page }, testInfo) => {
      test.setTimeout(240_000)
      await login(page)
      await assertNoHorizontalOverflow(page)

      for (const item of PAGES) {
        await page.goto(`/#${item.path}`)
        const heading = page.getByRole('heading', { name: item.title, exact: false }).first()
        await expect(heading).toBeVisible({ timeout: 30_000 })
        await page.waitForTimeout(250)
        await assertNoHorizontalOverflow(page)
        await page.screenshot({
          path: testInfo.outputPath(`${viewport.key}-${item.key}.png`),
          fullPage: true,
        })
      }
    })
  })
}
