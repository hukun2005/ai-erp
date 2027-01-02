import { expect, test } from '@playwright/test'

/**
 * 真实企业使用体验 11.0：岗位工作台与业务中心默认入口（真实后端 + 真实前端，不 mock 接口）。
 *
 * 覆盖本次真实使用审计修复点：
 * 1. 销售中心/采购中心默认展示主业务页签（销售订单/采购订单），而不是排在前的低频页签；
 * 2. 仓库岗位工作台「采购到货入库」直达仓储中心入库单（不再跳到无权限的采购中心）；
 * 3. 质检岗位工作台提供「待检任务 / 不合格品处理」入口，并带出真实质检待办；
 * 4. 待办审批菜单对所有单据审批权限开放（仓库管理员有盘点审批权限即可见，仓库操作员不可见）；
 * 5. 财务从创建中心 / 应收列表进入收款登记，弹窗内可独立选择客户。
 */

const ADMIN = { username: 'admin', password: 'admin123' }
const PASSWORD = '123456'
const SALES = { username: 'sales01', password: '123456' }
const WAREHOUSE = { username: 'wh01', password: '123456' }
const FINANCE = { username: 'fin01', password: '123456' }

const ACCOUNTS = {
  quality: { username: 'ru11_quality', fullName: '体验11质检员', role: 'quality' },
  whManager: { username: 'ru11_whm', fullName: '体验11仓库管理员', role: 'warehouse_manager' },
}

const state = { token: '', ids: {} }

function auth(token = state.token) {
  return { Authorization: `Bearer ${token}` }
}

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({ request }) => {
  const login = await request.post('/api/auth/login', { data: ADMIN })
  expect(login.ok(), await login.text()).toBeTruthy()
  state.token = (await login.json()).access_token

  const existing = await request.get('/api/users', {
    params: { keyword: 'ru11_', page_size: 100 },
    headers: auth(),
  })
  if (existing.ok()) {
    for (const row of (await existing.json()).items || []) {
      await request.delete(`/api/users/${row.id}`, { headers: auth() }).catch(() => {})
    }
  }
  for (const [key, account] of Object.entries(ACCOUNTS)) {
    const created = await request.post('/api/users', {
      headers: auth(),
      data: { username: account.username, password: PASSWORD, full_name: account.fullName, role: account.role },
    })
    expect(created.ok(), await created.text()).toBeTruthy()
    state.ids[key] = (await created.json()).id
  }
})

test.afterAll(async ({ request }) => {
  if (!state.token) return
  for (const id of Object.values(state.ids)) {
    await request.delete(`/api/users/${id}`, { headers: auth() }).catch(() => {})
  }
})

async function loginAs(page, account) {
  await page.goto('/#/login')
  await page.evaluate(() => {
    localStorage.clear()
    sessionStorage.clear()
  })
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByPlaceholder('用户名')).toBeVisible({ timeout: 20_000 })
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password || PASSWORD)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page.locator('.topbar')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('.sidebar')).toBeVisible({ timeout: 20_000 })
}

const activeTab = (page) => page.locator('.center-tabs .el-tabs__item.is-active')

test('业务中心默认展示主业务页签：销售订单 / 采购订单 / 入库单', async ({ page }) => {
  await loginAs(page, ADMIN)

  await page.goto('/#/sales-center')
  await expect(activeTab(page)).toHaveText('销售订单', { timeout: 20_000 })
  await expect(page.locator('.center-tab-stage')).toHaveAttribute('data-active-tab', 'orders')

  await page.goto('/#/purchase-center')
  await expect(activeTab(page)).toHaveText('采购订单', { timeout: 20_000 })
  await expect(page.locator('.center-tab-stage')).toHaveAttribute('data-active-tab', 'orders')

  await page.goto('/#/warehouse-center')
  await expect(activeTab(page)).toHaveText('入库单', { timeout: 20_000 })
  await expect(page.locator('.center-tab-stage')).toHaveAttribute('data-active-tab', 'inbounds')

  // 销售岗位进入销售中心同样默认落在销售订单（主业务），且工作台快捷入口可达
  await loginAs(page, SALES)
  await page.goto('/#/sales-center')
  await expect(activeTab(page)).toHaveText('销售订单', { timeout: 20_000 })
  await expect(page.locator('.center-tab-stage')).toHaveAttribute('data-active-tab', 'orders')
  await page.goto('/#/my-workbench')
  await expect(page.locator('[data-test="workbench-quick"]').filter({ hasText: '新建销售订单' })).toBeVisible()
})

test('仓库岗位工作台：采购到货入库直达入库单，销售出库发货可达', async ({ page }) => {
  await loginAs(page, WAREHOUSE)
  await page.goto('/#/my-workbench')
  const inboundEntry = page.locator('[data-test="workbench-quick"]').filter({ hasText: '采购到货入库' })
  await expect(inboundEntry).toBeVisible({ timeout: 20_000 })
  await inboundEntry.click()
  await expect(page).toHaveURL(/warehouse-center\?tab=inbounds/, { timeout: 20_000 })
  await expect(activeTab(page)).toHaveText('入库单')
  // 不再落到入库结算明细（仓库角色本无采购中心访问权限）
  await expect(page.locator('.center-tabs .el-tabs__item').filter({ hasText: '入库结算明细' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /登记入库/ }).first()).toBeVisible({ timeout: 20_000 })

  await page.goto('/#/my-workbench')
  const outboundEntry = page.locator('[data-test="workbench-quick"]').filter({ hasText: '销售出库发货' })
  await expect(outboundEntry).toBeVisible()
  await outboundEntry.click()
  await expect(page).toHaveURL(/sales-center\?tab=outbounds/, { timeout: 20_000 })
  await expect(activeTab(page)).toHaveText('销售出库')
})

test('质检岗位工作台：待检任务/不合格品入口与真实质检待办，质检中心待检筛选生效', async ({ page }) => {
  await loginAs(page, ACCOUNTS.quality)
  await page.goto('/#/my-workbench')
  const pendingEntry = page.locator('[data-test="workbench-quick"]').filter({ hasText: '待检任务' })
  await expect(pendingEntry).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-test="workbench-quick"]').filter({ hasText: '不合格品处理' })).toBeVisible()
  // 质检总览来自真实 /api/quality/overview：有待检单时必须出现在本岗位待办里
  const qualityApi = await page.request.get('/api/quality/overview', { headers: auth(await tokenOf(page)) })
  expect(qualityApi.ok()).toBeTruthy()
  const overview = await qualityApi.json()
  if (Number(overview.pending_inspections || 0) > 0) {
    const todo = page.locator('[data-test="workbench-todo"]').filter({ hasText: '待检检验单' })
    await expect(todo).toBeVisible({ timeout: 20_000 })
    await expect(todo.locator('.todo-count')).toHaveText(String(overview.pending_inspections))
  }
  if (Number(overview.open_ncrs || 0) > 0) {
    await expect(page.locator('[data-test="workbench-todo"]').filter({ hasText: '不合格品待处理' })).toBeVisible()
  }

  await pendingEntry.click()
  await expect(page).toHaveURL(/quality\?tab=inspections&inspection_result=pending/, { timeout: 20_000 })
  await expect(page.locator('.el-tabs__item.is-active')).toHaveText('检验单')
  // 待检筛选已带入查询：工具条结果下拉显示「待检」
  await expect(page.locator('.filter-bar .el-select').nth(1)).toContainText('待检', { timeout: 20_000 })
})

async function tokenOf(page) {
  return page.evaluate(() => localStorage.getItem('erp_token') || '')
}

test('待办审批菜单按单据审批权限可见：仓库管理员可见，仓库操作员不可见', async ({ page }) => {
  const menuPages = () =>
    page.evaluate(() =>
      JSON.parse(localStorage.getItem('erp_menu') || '[]').flatMap((group) => group.pages.map((item) => item.name)),
    )

  await loginAs(page, ACCOUNTS.whManager)
  await page.goto('/#/approvals')
  await expect(page).toHaveURL(/approvals/, { timeout: 20_000 })
  await expect(page.getByText('待办审批').first()).toBeVisible({ timeout: 20_000 })
  await expect.poll(menuPages, { timeout: 15_000 }).toContain('approvals')

  await loginAs(page, WAREHOUSE)
  await page.goto('/#/my-workbench')
  await expect.poll(async () => (await menuPages()).length, { timeout: 15_000 }).toBeGreaterThan(0)
  expect(await menuPages()).not.toContain('approvals')
})

test('财务岗位：/receivables?new=1 直接打开登记收款弹窗并可独立选择客户', async ({ page }) => {
  await loginAs(page, FINANCE)
  const token = await tokenOf(page)
  const summaryResp = await page.request.get('/api/receivables', { headers: auth(token) })
  expect(summaryResp.ok()).toBeTruthy()
  const summary = await summaryResp.json()
  const withBalance = (summary.items || []).find((item) => Number(item.balance || 0) > 0)

  await page.goto('/#/finance-center?tab=receivables&new=1')
  const dialog = page.locator('.el-dialog:visible').filter({ hasText: '登记收款' })
  await expect(dialog).toBeVisible({ timeout: 20_000 })
  const select = dialog.getByTestId('receivable-pay-customer')
  await expect(select).toBeVisible()
  await select.click()
  const options = page.locator('.el-select-dropdown__item:visible')
  await expect(options.first()).toBeVisible({ timeout: 15_000 })
  let customerName = ''
  if (withBalance) {
    const target = options.filter({ hasText: withBalance.customer }).first()
    customerName = withBalance.customer
    await target.click()
  } else {
    const option = options.first()
    customerName = (await option.textContent())?.trim() || ''
    await option.click()
  }
  await expect(dialog).toContainText(`登记收款 · ${customerName}`, { timeout: 15_000 })
  // 有未收余额的客户：选客户后自动带出未收余额，避免手工回查
  if (withBalance) {
    const amountInput = dialog.locator('.el-input-number input').first()
    await expect
      .poll(async () => Number(await amountInput.inputValue()), { timeout: 15_000 })
      .toBeGreaterThan(0)
  }
  await dialog.locator('.el-dialog__headerbtn').click()
  await expect(dialog).toBeHidden({ timeout: 10_000 })
})

test('多分辨率（1366×768 / 1440×900 / 1920×1080 / 2560×1440）关键页面无横向溢出', async ({ page }) => {
  await loginAs(page, ADMIN)
  for (const [width, height] of [
    [1366, 768],
    [1440, 900],
    [1920, 1080],
    [2560, 1440],
  ]) {
    await page.setViewportSize({ width, height })
    for (const path of ['/#/dashboard', '/#/sales-center', '/#/purchase-center', '/#/warehouse-center', '/#/quality']) {
      await page.goto(path)
      await expect(page.locator('.topbar')).toBeVisible({ timeout: 20_000 })
      await expect(page.locator('.sidebar')).toBeVisible()
      const overflow = await page.evaluate(() => ({
        doc: document.documentElement.scrollWidth,
        win: window.innerWidth,
      }))
      // 允许 2px 的子像素误差，不允许页面级横向滚动条
      expect(overflow.doc, `${width}x${height} ${path} 出现横向溢出`).toBeLessThanOrEqual(overflow.win + 2)
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 })
})
