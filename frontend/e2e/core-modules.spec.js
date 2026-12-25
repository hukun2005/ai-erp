import { expect, test } from '@playwright/test'

// 真实后端演示账号（backend/app/seed.py 初始化）
const ADMIN = { username: 'admin', password: 'admin123' }
const SALES = { username: 'sales01', password: '123456' }

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

const MODULES = [
  { path: '/#/sales-orders', api: '/api/sales-orders', title: '销售订单' },
  { path: '/#/purchase-orders', api: '/api/purchase-orders', title: '采购订单' },
  { path: '/#/customers', api: '/api/customers', title: '客户管理' },
  { path: '/#/inventory', api: '/api/inventory/stock', title: '库存管理' },
  { path: '/#/quality', api: '/api/quality/overview', title: '质量管理' },
  { path: '/#/approvals', api: '/api/approvals/pending', title: '待办审批' },
]

test('核心业务模块均可加载真实数据，无前端崩溃', async ({ page }) => {
  const failures = []
  page.on('console', (message) => {
    if (message.type() === 'error' && message.text().includes('Failed to fetch')) {
      failures.push(message.text())
    }
  })

  await login(page, ADMIN)

  for (const module of MODULES) {
    const apiResponses = []
    const listener = (response) => {
      if (response.url().includes(module.api)) apiResponses.push(response.status())
    }
    page.on('response', listener)
    await page.goto(module.path)
    await expect(page.getByText(module.title).first()).toBeVisible({ timeout: 30_000 })
    // 页面标题可能早于首个列表请求的 response 事件出现；用条件等待替代固定
    // 800ms 延迟，避免慢机器/冷启动下成功请求晚到被误判为“未请求”。
    await expect
      .poll(
        () => apiResponses.some((status) => status >= 200 && status < 400),
        { timeout: 30_000, message: `${module.title} 等待 ${module.api} 成功响应超时` },
      )
      .toBeTruthy()
    page.off('response', listener)
    expect(
      apiResponses.some((status) => status >= 200 && status < 400),
      `${module.title} 未成功请求 ${module.api}（${apiResponses.join(',')}）`,
    ).toBeTruthy()
    expect(apiResponses.every((status) => status < 500), `${module.title} 接口 5xx`).toBeTruthy()
  }

  expect(failures).toEqual([])
})

test('销售角色无法直接调用财务敏感接口，管理员可以', async ({ page, request }) => {
  await login(page, SALES)
  const salesToken = await page.evaluate(() => localStorage.getItem('erp_token'))
  const denied = await request.get('/api/payables', {
    headers: { Authorization: `Bearer ${salesToken}` },
  })
  expect([401, 403]).toContain(denied.status())

  await page.evaluate(() => localStorage.clear())
  await login(page, ADMIN)
  const adminToken = await page.evaluate(() => localStorage.getItem('erp_token'))
  const allowed = await request.get('/api/payables', {
    headers: { Authorization: `Bearer ${adminToken}` },
  })
  expect(allowed.ok()).toBeTruthy()
})
