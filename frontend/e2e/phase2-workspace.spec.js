import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function authHeaders(page) {
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  return { Authorization: `Bearer ${token}` }
}

test.describe.serial('UI/UX 2.0 业务工作台与企业表格', () => {
  test('业务中心待办数量来自当前账号真实接口，且能直达对应筛选', async ({ page, request }) => {
    await login(page)
    const headers = await authHeaders(page)
    const response = await request.get('/api/sales-orders?status=pending&page=1&page_size=1', {
      headers,
    })
    expect(response.ok()).toBeTruthy()
    const pending = await response.json()

    await page.goto('/#/sales-center?tab=orders')
    const workbench = page.locator('.center-workbench')
    await expect(workbench).toBeVisible()
    const task = workbench.locator('.task-item').filter({ hasText: '待审核销售订单' })
    await expect(task.locator('.task-count')).toHaveText(String(pending.total), { timeout: 20_000 })

    const filtered = page.waitForResponse(
      (item) => item.url().includes('/api/sales-orders') && item.url().includes('status=pending'),
    )
    await task.locator('.task-main').click()
    await filtered
    await expect(page).toHaveURL(/sales-center\?tab=orders&status=pending/)
    await expect(page.locator('.center-tabs > .el-tabs__header .el-tabs__item.is-active')).toHaveText(
      '销售订单',
    )
  })

  test('经营看板快速搜索调用全局搜索并携带真实单号跳转', async ({ page, request }) => {
    await login(page)
    const headers = await authHeaders(page)
    const response = await request.get('/api/sales-orders?page=1&page_size=1', { headers })
    expect(response.ok()).toBeTruthy()
    const data = await response.json()
    test.skip(!data.items?.length, '需要至少一条真实销售订单')
    const orderNo = data.items[0].order_no

    await page.getByPlaceholder('搜索单据号、客户、物料或批次').fill(orderNo)
    const results = page.getByRole('listbox', { name: '搜索结果' })
    const hit = results.getByRole('button').filter({ hasText: orderNo }).first()
    await expect(hit).toBeVisible({ timeout: 20_000 })
    await hit.click()
    await expect.poll(() => page.url()).toContain('/sales-center?')
    const search = new URL(page.url()).hash.split('?')[1] || ''
    const params = new URLSearchParams(search)
    expect(params.get('tab')).toBe('orders')
    expect(params.get('keyword')).toContain(orderNo)
  })

  test('ProTable 服务端高级筛选、方案持久化与恢复可用', async ({ page, request }) => {
    await login(page)

    await page.goto('/#/inventory-center?tab=detail')
    await expect(page.locator('.pro-table')).toBeVisible({ timeout: 20_000 })

    await page.getByRole('button', { name: /^高级筛选/ }).click()
    const panel = page.locator('.filter-panel')
    await expect(panel).toBeVisible()
    const statusField = panel.locator('.filter-field').filter({ hasText: '库存状态' })
    await statusField.locator('.el-select').click()
    await page.getByRole('option', { name: '有库存', exact: true }).click()

    const filtered = page.waitForResponse(
      (item) =>
        item.url().includes('/api/pro-data/inventory-lines') &&
        item.url().includes('stock_status=in_stock') &&
        item.status() === 200,
    )
    await panel.getByRole('button', { name: '应用筛选' }).click()
    await filtered
    await expect(page.locator('.pro-table .el-table__body-wrapper')).toBeVisible()

    await page.getByRole('button', { name: /^高级筛选/ }).click()
    await page.getByRole('button', { name: '保存当前方案' }).click()
    const dialog = page.getByRole('dialog').filter({ hasText: '保存筛选方案' })
    await dialog.getByRole('textbox').fill('E2E 库存方案')
    await dialog.getByRole('button', { name: '保存' }).click()
    await expect(page.locator('.saved-schemes')).toContainText('E2E 库存方案')

    await page.reload()
    await expect(page.locator('.pro-table')).toBeVisible({ timeout: 20_000 })
    await page.getByRole('button', { name: /^高级筛选/ }).click()
    const scheme = panel.locator('.scheme-chip').filter({ hasText: 'E2E 库存方案' })
    await expect(scheme).toBeVisible()
    const reapplied = page.waitForResponse(
      (item) =>
        item.url().includes('/api/pro-data/inventory-lines') &&
        item.url().includes('stock_status=in_stock') &&
        item.status() === 200,
    )
    await scheme.getByRole('button', { name: 'E2E 库存方案', exact: true }).click()
    await reapplied
    await expect(page.locator('.filter-panel')).toHaveCount(0)
  })

  test('系统管理中心作为统一入口聚合管理页面并保留权限裁剪', async ({ page }) => {
    await login(page)
    await page.goto('/#/system-center')
    await expect(page.getByRole('heading', { name: '系统管理中心' })).toBeVisible({ timeout: 20_000 })
    const tabs = page.locator('.center-tabs > .el-tabs__header .el-tabs__item')
    await expect(tabs).toContainText(['用户管理', '角色权限', '数据范围', '审计日志', '系统配置'])
    await expect(page.locator('.center-workbench')).toBeVisible()
    await page.getByRole('tab', { name: '审计日志' }).click()
    await expect(page).toHaveURL(/system-center\?tab=audit-logs/)
  })

  test('登录页演示账号仅显示管理员和仓管员', async ({ page }) => {
    await page.goto('/#/login')
    const buttons = page.locator('.demo-item')
    await expect(buttons).toHaveCount(2)
    await expect(buttons.nth(0)).toContainText('管理员')
    await expect(buttons.nth(0)).toContainText('admin')
    await expect(buttons.nth(1)).toContainText('仓管员')
    await expect(buttons.nth(1)).toContainText('wh01')
    await buttons.nth(1).click()
    await expect(page.getByPlaceholder('用户名')).toHaveValue('wh01')
    await expect(page.getByPlaceholder('密码')).toHaveValue('123456')
  })
})
