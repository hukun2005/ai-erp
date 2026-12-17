import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
  await page.goto('/#/setup-center')
}

test.describe.serial('企业初始化向导', () => {
  test('页面主体渲染 22 个步骤，并可保存后刷新恢复', async ({ page }) => {
    const errors = []
    page.on('pageerror', (error) => errors.push(String(error)))
    page.on('console', (message) => {
      if (message.type() === 'error') errors.push(message.text())
    })

    await login(page)
    await expect(page.getByRole('heading', { name: '企业初始化向导' })).toBeVisible()
    await expect(page.locator('.el-card')).toHaveCount(8)
    await expect(page.locator('.step')).toHaveCount(22)
    await expect(page.locator('#setup-step-opening_stock')).toContainText('必需')

    const currency = page.locator('.step').filter({ hasText: '币种' })
    const undo = currency.getByRole('button', { name: '撤销确认' })
    if (await undo.count()) await undo.click()
    await expect(currency).toContainText('待确认')
    await currency.getByRole('button', { name: '确认完成' }).click()
    await expect(currency).toContainText('已完成')

    await page.reload({ waitUntil: 'networkidle' })
    await expect(page.locator('.step')).toHaveCount(22)
    await expect(page.locator('.step').filter({ hasText: '币种' })).toContainText('已完成')
    expect(errors).toEqual([])
  })

  test('API 500 时显示错误与重试，不出现无提示空白', async ({ page }) => {
    await login(page)
    await page.route('**/api/setup/status', (route) =>
      route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: '初始化服务暂时不可用' }),
      }),
    )
    await page.goto('/#/setup-center')
    await expect(page.getByText('初始化进度加载失败')).toBeVisible()
    await expect(page.locator('.state-alert').getByText('初始化服务暂时不可用')).toBeVisible()
    await expect(page.locator('.step')).toHaveCount(0)

    await page.unroute('**/api/setup/status')
    await page.getByRole('button', { name: '重试' }).click()
    await expect(page.locator('.step')).toHaveCount(22)
  })

  test('网络中断时显示错误，恢复后可重新加载', async ({ page }) => {
    await login(page)
    await page.route('**/api/setup/status', (route) => route.abort('failed'))
    await page.goto('/#/setup-center')
    await expect(page.getByText('初始化进度加载失败')).toBeVisible()
    await expect(page.getByRole('button', { name: '重试' })).toBeVisible()

    await page.unroute('**/api/setup/status')
    await page.getByRole('button', { name: '重试' }).click()
    await expect(page.locator('.step')).toHaveCount(22)
  })
})
