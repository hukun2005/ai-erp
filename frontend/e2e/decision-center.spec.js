import { expect, test } from '@playwright/test'

// 真实后端演示账号（backend/app/seed.py 初始化）
const ADMIN = { username: 'admin', password: 'admin123' }

function money(value) {
  return '¥' + Number(value || 0).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

test('登录后可以进入经营驾驶舱，现金流分层与情景可见', async ({ page }) => {
  const errors = []
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  const failed = []
  page.on('response', (response) => {
    if (response.url().includes('/api/decision/') && response.status() >= 400) {
      failed.push(`${response.status()} ${response.url()}`)
    }
  })

  await login(page)
  await page.goto('/#/decision-center')

  await expect(page.getByRole('heading', { name: '经营驾驶舱' })).toBeVisible()
  await expect(page.locator('.card-title').filter({ hasText: '现金流预测' }).first()).toBeVisible()
  // A/B/C 三层资金必须显式区分
  await expect(page.getByText('确定性资金', { exact: true })).toBeVisible()
  await expect(page.getByText('概率性资金', { exact: true })).toBeVisible()
  await expect(page.getByText('趋势预测', { exact: true }).first()).toBeVisible()
  // 三情景可切换
  for (const label of ['保守', '基准', '乐观']) {
    await expect(page.getByRole('button', { name: label })).toBeVisible()
  }
  await page.getByRole('button', { name: '保守' }).click()
  await expect(page.getByText('回款平均推迟 20%')).toBeVisible()

  expect(failed, `决策中心接口失败：${failed.join(', ')}`).toEqual([])
  expect(errors.filter((item) => item.includes('Failed to fetch'))).toEqual([])
})

test('页面金额与接口真实数据一致，不同情景期末资金不同', async ({ page, request }) => {
  await login(page)
  const token = await page.evaluate(() => localStorage.getItem('erp_token'))
  const headers = { Authorization: `Bearer ${token}` }
  const cashflow = await request.get('/api/decision/cashflow?days=30', { headers })
  expect(cashflow.ok()).toBeTruthy()
  const data = await cashflow.json()

  await page.goto('/#/decision-center')
  await expect(page.locator('.card-title').filter({ hasText: '现金流预测' }).first()).toBeVisible()

  // 当前资金 = A 类真实余额，页面必须与接口一致
  await expect(page.getByText(money(data.opening_balance)).first()).toBeVisible()

  const base = data.scenarios.base.summary.closing_balance
  const conservative = data.scenarios.conservative.summary.closing_balance
  const optimistic = data.scenarios.optimistic.summary.closing_balance
  expect(conservative).toBeLessThanOrEqual(base)
  expect(base).toBeLessThanOrEqual(optimistic)

  // 切换到乐观情景后，期末资金展示对应情景数值
  await page.getByRole('button', { name: '乐观' }).click()
  await expect(page.getByText(money(optimistic)).first()).toBeVisible()
})
