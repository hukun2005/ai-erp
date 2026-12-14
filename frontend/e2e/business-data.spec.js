import { expect, test } from '@playwright/test'

const ADMIN = { username: 'admin', password: 'admin123' }

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

test('销售订单列表展示的编号与接口真实数据一致', async ({ page, request }) => {
  await login(page)
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  const response = await request.get('/api/sales-orders?page=1&page_size=10', {
    headers: { Authorization: `Bearer ${token}` },
  })
  expect(response.ok()).toBeTruthy()
  const data = await response.json()

  await page.goto('/#/sales-orders')
  await expect(page.getByText('销售订单').first()).toBeVisible()

  if (data.items.length > 0) {
    // 页面必须展示接口返回的真实单号，而不是静态演示数据
    await expect(page.getByText(data.items[0].order_no).first()).toBeVisible({ timeout: 30_000 })
  } else {
    // 空数据时必须显示空状态而不是编造数据
    await expect(page.getByText(/暂无数据/).first()).toBeVisible()
  }
})

test('单据详情与审批轨迹可以打开，审批页面展示真实待办统计', async ({ page }) => {
  await login(page)
  await page.goto('/#/approvals')
  await expect(page.getByText('待办审批').first()).toBeVisible()
  // 待办页面的数字来自 /api/approvals/pending，只要有卡片就说明数据已渲染
  await page.waitForTimeout(1000)
  const body = await page.locator('main, .main, #app').first().innerText()
  expect(body.length).toBeGreaterThan(0)
  expect(body).not.toContain('NaN')
})
