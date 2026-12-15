import { expect, test } from '@playwright/test'

// 真实后端演示账号（backend/app/seed.py 初始化）
const ADMIN = { username: 'admin', password: 'admin123' }

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

// PR-10（G-15）：手机端底部快捷导航与高频场景可用
test.describe('手机端布局', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('底部快捷导航固定显示，6 个高频入口可切换且无横向溢出', async ({ page }) => {
    await login(page, ADMIN)
    await page.goto('/#/inbox')
    await expect(page.getByRole('heading', { name: /消息中心|待办/ }).first()).toBeVisible({ timeout: 30_000 })

    const tabbar = page.locator('.mobile-tabbar')
    await expect(tabbar).toBeVisible()

    const tabs = tabbar.locator('.mobile-tab')
    const count = await tabs.count()
    expect(count).toBeGreaterThanOrEqual(5)
    expect(count).toBeLessThanOrEqual(6)

    // 页面标签栏（桌面多页签）在手机上不渲染，避免占用高度
    await expect(page.locator('.page-tabs')).toHaveCount(0)

    // 库存入口
    await tabbar.getByRole('button', { name: '库存' }).click()
    await expect(page).toHaveURL(/inventory/, { timeout: 15_000 })
    await expect(page.getByRole('heading', { name: /库存管理/ }).first()).toBeVisible({ timeout: 30_000 })

    // 审批入口
    await tabbar.getByRole('button', { name: '审批' }).click()
    await expect(page).toHaveURL(/approvals/, { timeout: 15_000 })
    await expect(page.getByRole('heading', { name: /待办审批/ }).first()).toBeVisible({ timeout: 30_000 })

    // 页内标签（G-15）在手机上仍可用
    await expect(page.locator('.page-tabs-inline')).toBeVisible()

    // 横向不溢出：内容宽度不超过视口（允许 1px 舍入）
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    )
    expect(overflow).toBeLessThanOrEqual(1)
  })

  test('窄屏导航抽屉可打开与关闭', async ({ page }) => {
    await login(page, ADMIN)
    await page.getByRole('button', { name: '打开导航' }).click()
    const drawer = page.getByRole('dialog', { name: '主导航' })
    await expect(drawer).toBeVisible()
    await drawer.getByRole('button', { name: '关闭导航' }).click()
    await expect(drawer).toBeHidden()
  })
})
