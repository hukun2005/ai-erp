import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * P0 业务操作权限 → 业务中心 / 菜单 / 标签自动联动（真实后端 + 真实前端 + fresh SQLite）。
 *
 * 覆盖任务书测试 A–H：
 * A 无采购业务权限自动隐藏；B 仅采购入库确认自动显示采购中心与对应页面；
 * C 完整采购权限显示完整授权范围；D 撤销最后一项权限自动隐藏并清理页签/最近/收藏（不删收藏数据）；
 * E 多角色权限并集；F 临时授权到期自动重新计算；G 账号切换隔离；H 权限边界（URL + 后端 API）。
 * 同时输出管理员权限配置页与各账号导航截图。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/PERMISSION_NAV_AUTO')

const ADMIN = { username: 'admin', password: 'admin123' }
const PASSWORD = '123456'
const ROLES = {
  full: 'auto_purchase_role',
}
const ACCOUNTS = {
  warehouse: { username: 'auto_warehouse', role: 'warehouse' },
  // 仓管账号 + 管理员仅授予采购入库确认（真实仓管角色模板，不另配任何标签权限）
  partial: { username: 'auto_partial', role: 'warehouse' },
  full: { username: 'auto_full', role: ROLES.full },
  revoke: { username: 'auto_revoke', role: 'warehouse' },
  temp: { username: 'auto_temp', role: 'warehouse' },
  multi: { username: 'auto_multi', role: 'warehouse' },
  sales: { username: 'auto_sales', role: 'sales' },
}

const FULL_ROLE_PERMS = [
  'dashboard:view',
  'purchase:view',
  'purchase:manage',
  'purchase:approve',
  'purchase:receive',
  'requisition:view',
  'requisition:manage',
  'requisition:approve',
  'inbound:view',
]

const state = { token: '', adminId: null, ids: {} }

function localIso(offsetSeconds = 0) {
  const d = new Date(Date.now() + offsetSeconds * 1000)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({ request }) => {
  mkdirSync(QA_DIR, { recursive: true })
  const login = await request.post('/api/auth/login', { data: ADMIN })
  expect(login.ok(), await login.text()).toBeTruthy()
  state.token = (await login.json()).access_token
  const headers = { Authorization: `Bearer ${state.token}` }
  state.adminId = (await (await request.get('/api/auth/me', { headers })).json()).id

  // 创建自定义测试角色（真实角色模板，不改动内置角色业务含义）
  const roles = await (await request.get('/api/access/roles', { headers })).json()
  const existingRoles = new Map((roles.items || []).map((row) => [row.role_key, row]))
  for (const [roleKey, name, permissions] of [
    [ROLES.full, '自动映射-完整采购', FULL_ROLE_PERMS],
  ]) {
    if (existingRoles.has(roleKey)) {
      const resp = await request.put(`/api/access/roles/${roleKey}`, {
        headers,
        data: { name, description: 'E2E 自动映射测试角色', data_scope: 'all', permissions },
      })
      expect(resp.ok(), await resp.text()).toBeTruthy()
    } else {
      const resp = await request.post('/api/access/roles', {
        headers,
        data: { role_key: roleKey, name, description: 'E2E 自动映射测试角色', data_scope: 'all', permissions },
      })
      expect(resp.ok(), await resp.text()).toBeTruthy()
    }
  }

  // 清理上次残留账号后重新创建
  const existing = await request.get('/api/users', { params: { keyword: 'auto_', page_size: 100 }, headers })
  if (existing.ok()) {
    for (const row of (await existing.json()).items || []) {
      await request.put(`/api/access/users/${row.id}/grants`, { headers, data: { grants: [] } })
      await request.delete(`/api/users/${row.id}`, { headers })
    }
  }
  for (const [key, account] of Object.entries(ACCOUNTS)) {
    const created = await request.post('/api/users', {
      headers,
      data: { username: account.username, password: PASSWORD, full_name: `Auto ${key}`, role: account.role },
    })
    expect(created.ok(), await created.text()).toBeTruthy()
    state.ids[account.username] = (await created.json()).id
  }
  // 多角色：仓管 + 采购协作（权限并集）
  const bound = await request.put(`/api/access/users/${state.ids[ACCOUNTS.multi.username]}/roles`, {
    headers,
    data: { role_keys: ['purchaser'] },
  })
  expect(bound.ok(), await bound.text()).toBeTruthy()
})

test.afterAll(async ({ request }) => {
  if (!state.token) return
  const headers = { Authorization: `Bearer ${state.token}` }
  for (const account of Object.values(ACCOUNTS)) {
    const id = state.ids[account.username]
    if (!id) continue
    await request.put(`/api/access/users/${id}/grants`, { headers, data: { grants: [] } })
    await request.delete(`/api/users/${id}`, { headers })
  }
})

async function waitToastsGone(page) {
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 8_000 })
}

async function uiLogin(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password || PASSWORD)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).not.toHaveURL(/login/, { timeout: 30_000 })
  await expect(page.locator('.sidenav')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({
    timeout: 30_000,
  })
  await waitToastsGone(page)
}

async function uiLogout(page) {
  await page.getByTestId('user-menu-trigger').click()
  await page.locator('.el-dropdown-menu__item').filter({ hasText: '退出登录' }).last().click()
  await page.locator('.el-message-box__btns .el-button--primary').click()
  await expect(page).toHaveURL(/\/login/, { timeout: 15_000 })
  await waitToastsGone(page)
}

function topTabTitles(page) {
  return page.locator('.page-tab .tab-title').allTextContents()
}

function outerTabLabels(page) {
  return page.locator('.center-tabs > .el-tabs__header .el-tabs__item').allTextContents()
}

async function visitCenter(page, path, expectedLabels) {
  await page.goto(`/#${path}`)
  await expect(page.locator('.business-center')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('.center-tabs')).toBeVisible({ timeout: 30_000 })
  if (expectedLabels) {
    await expect
      .poll(async () => (await outerTabLabels(page)).map((v) => v.trim()).filter(Boolean).sort(), { timeout: 30_000 })
      .toEqual([...expectedLabels].sort())
  }
}

async function expectDeniedRedirect(page, path) {
  await waitToastsGone(page)
  await page.goto(`/#${path}`)
  const name = path.replace(/^\//, '')
  await expect(page).not.toHaveURL(new RegExp(name), { timeout: 15_000 })
  await expect(page.locator('.el-message').filter({ hasText: '无权访问' }).first()).toBeVisible({ timeout: 8_000 })
  await expect(page.locator('.page-tab.active')).toContainText('经营看板')
}

async function apiToken(page) {
  return page.evaluate(() => localStorage.getItem('erp_token'))
}

async function refreshPermissions(page) {
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('erp-perm-changed')))
}

async function expandNavGroup(page, label) {
  const btn = page.locator('.sidenav button').filter({ hasText: label }).first()
  if (!(await btn.count())) return
  const expanded = await btn.getAttribute('aria-expanded')
  if (expanded === 'false') await btn.click()
}

test('AUTO-01 管理员权限配置页展示业务中心自动状态与触发权限，无独立标签授权', async ({ browser }) => {
  test.setTimeout(180_000)
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ADMIN)
  await page.goto('/#/access-control')
  await expect(page.getByText('账号与标签权限').first()).toBeVisible({ timeout: 20_000 })
  await page.getByRole('tab', { name: '标签权限' }).click()
  await expect(page.locator('.role-list')).toBeVisible()
  await page.locator('.role-list').getByText('仓库操作员').first().click()
  const autoStatus = page.locator('.center-auto-status:visible').first()
  await expect(autoStatus).toBeVisible({ timeout: 15_000 })
  await expect(autoStatus).toContainText('业务中心自动显示状态')
  await expect(autoStatus).toContainText('无需单独勾选标签权限')
  // 仓库操作员：采购中心自动隐藏；仓储/库存中心自动显示
  await expect(autoStatus.locator('[data-center="purchase"][data-visible="0"]')).toBeVisible()
  await expect(autoStatus.locator('[data-center="warehouse"][data-visible="1"]')).toBeVisible()
  // 权限树只列业务操作权限，不再出现「菜单可见」独立标签权限节点
  await expect(page.locator('.perm-tree')).toContainText('采购入库确认')
  await expect(page.locator('.perm-tree')).not.toContainText('菜单可见')
  // 搜索业务操作权限
  const search = page.getByPlaceholder(/搜索权限名称或标识/)
  await search.fill('purchase:receive')
  await expect(page.locator('.perm-tree').getByText(/采购入库确认/).first()).toBeVisible({ timeout: 8_000 })
  await page.screenshot({ path: resolve(QA_DIR, 'admin-access-control-auto-status.png') })
  await search.fill('')

  // 账号权限页：预览该账号最终有效权限自动计算出的业务中心状态
  await page.getByRole('tab', { name: '账号权限' }).click()
  await page.locator('.user-item').filter({ hasText: 'auto_partial' }).first().click()
  await expect(page.locator('.center-auto-status:visible').first()).toBeVisible({ timeout: 15_000 })
  await expect(page.locator('.center-auto-status:visible').first()).toContainText('按该账号最终有效权限自动计算')
  await page.screenshot({ path: resolve(QA_DIR, 'admin-user-preview-auto-centers.png') })
  await page.goto('/#/dashboard')
  await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 20_000 })
  await page.screenshot({ path: resolve(QA_DIR, 'nav-admin.png') })
  await context.close()
})

test('AUTO-02 测试A：无采购业务权限的仓管账号不显示采购中心（菜单/标签/搜索/URL/API）', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ACCOUNTS.warehouse)
  const sidenav = page.locator('.sidenav')
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(0)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])

  // 全局搜索不返回采购中心 / 采购新建入口
  await page.getByTestId('topbar-search').click()
  const palette = page.locator('.cmd-panel')
  await expect(palette).toBeVisible()
  const paletteText = await palette.innerText()
  expect(paletteText).not.toContain('采购中心')
  expect(paletteText).not.toContain('新建采购订单')
  await palette.locator('.cmd-input input').fill('采购')
  await page.waitForTimeout(600)
  await expect(palette.locator('.cmd-item-title').filter({ hasText: '采购中心' })).toHaveCount(0)
  await expect(palette.locator('.cmd-item-title').filter({ hasText: '新建采购订单' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(palette).toBeHidden()

  // 统一新建入口不出现采购相关创建项
  await page.getByTestId('creation-center-trigger').click()
  const creation = page.getByTestId('creation-center')
  await expect(creation).toBeVisible()
  await expect(creation).not.toContainText('新建采购订单')
  await expect(creation).not.toContainText('采购入库确认')
  await page.keyboard.press('Escape')

  // 直接输入采购中心 URL 被拒绝
  await expectDeniedRedirect(page, '/purchase-center')
  await page.screenshot({ path: resolve(QA_DIR, 'nav-warehouse.png') })

  // 后端 API 不返回也无权写入采购数据
  const token = await apiToken(page)
  const headers = { Authorization: `Bearer ${token}` }
  expect((await request.get('/api/purchase-orders', { headers })).status()).toBe(403)
  expect(
    (await request.post('/api/purchase-orders', { headers, data: { supplier_id: 1, items: [] } })).status(),
  ).toBe(403)
  await context.close()
})

test('AUTO-03 测试B：仅授予采购入库确认后自动显示采购中心与获准页面，无权入口与 API 被拒绝', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const adminHeaders = { Authorization: `Bearer ${state.token}` }
  const userId = state.ids[ACCOUNTS.partial.username]
  let saved = await request.put(`/api/access/users/${userId}/grants`, {
    headers: adminHeaders,
    data: { grants: [{ permission: 'purchase:receive', effect: 'allow', reason: 'E2E 部分权限' }] },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ACCOUNTS.partial)
  const sidenav = page.locator('.sidenav')
  // 管理员未配置任何标签权限，仅授予采购入库确认 → 采购中心自动显示
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expandNavGroup(page, '采购管理')
  await expect(sidenav.locator('[data-page="purchase-center"]').first()).toBeVisible({ timeout: 15_000 })
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('[data-page="system-center"]')).toHaveCount(0)

  const token = await apiToken(page)
  const headers = { Authorization: `Bearer ${token}` }
  // 允许读取完成入库确认所需的采购单信息，但创建 / 审核 / 编辑 / 删除全部拒绝
  expect((await request.get('/api/purchase-orders', { headers })).status()).toBe(200)
  expect(
    (await request.post('/api/purchase-orders', { headers, data: { supplier_id: 1, items: [] } })).status(),
  ).toBe(403)
  expect((await request.put('/api/purchase-orders/999999', { headers, data: {} })).status()).toBe(403)
  expect((await request.delete('/api/purchase-orders/999999', { headers })).status()).toBe(403)
  expect(
    [403, 404],
  ).toContain(
    (await request.post('/api/purchase-orders/999999/status', { headers, data: { action: 'approve' } })).status(),
  )

  await visitCenter(page, '/purchase-center', ['采购订单', '入库结算明细'])
  await expect(page.locator('.center-tabs .el-tabs__item').filter({ hasText: '采购申请' })).toHaveCount(0)
  await expect(page.locator('.center-tabs .el-tabs__item').filter({ hasText: '采购询价' })).toHaveCount(0)
  await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('采购订单')
  // 不显示无权的创建/审核/编辑入口
  await expect(page.getByRole('button', { name: /新建采购单/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^审核$/ })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^编辑$/ })).toHaveCount(0)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toContain('采购中心')
  await page.screenshot({ path: resolve(QA_DIR, 'nav-partial-purchase-receive.png') })
  await context.close()
})

test('AUTO-04 测试C：完整采购业务权限显示完整授权范围，未授权业务仍不可访问', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ACCOUNTS.full)
  const sidenav = page.locator('.sidenav')
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expandNavGroup(page, '采购管理')
  await expect(sidenav.locator('[data-page="purchase-center"]').first()).toBeVisible({ timeout: 15_000 })
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('[data-page="system-center"]')).toHaveCount(0)

  await visitCenter(page, '/purchase-center', ['采购申请', '采购询价', '采购订单', '入库结算明细'])
  await page.locator('.center-tabs .el-tabs__item').filter({ hasText: '采购订单' }).click()
  await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('采购订单')
  await expect(page.getByRole('button', { name: /新建采购单/ }).first()).toBeVisible({ timeout: 15_000 })
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toContain('采购中心')
  await page.screenshot({ path: resolve(QA_DIR, 'nav-full-purchase.png') })

  // 未授权的其他业务仍然不可访问
  await expectDeniedRedirect(page, '/finance-center')
  const token = await apiToken(page)
  const headers = { Authorization: `Bearer ${token}` }
  expect((await request.get('/api/sales-orders', { headers })).status()).toBe(403)
  // 有 purchase:manage 时编辑/删除不存在的单据进入业务校验（404），证明权限校验已通过
  expect((await request.put('/api/purchase-orders/999999', { headers, data: {} })).status()).toBe(404)
  await context.close()
})

test('AUTO-05 测试D：撤销最后一项采购权限后菜单/标签/最近/收藏自动隐藏且旧缓存无法恢复，收藏数据保留', async ({ browser, request }) => {
  test.setTimeout(240_000)
  const adminHeaders = { Authorization: `Bearer ${state.token}` }
  const userId = state.ids[ACCOUNTS.revoke.username]
  let saved = await request.put(`/api/access/users/${userId}/grants`, {
    headers: adminHeaders,
    data: { grants: [{ permission: 'purchase:receive', effect: 'allow', reason: 'E2E 撤销测试' }] },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ACCOUNTS.revoke)
  const sidenav = page.locator('.sidenav')
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expandNavGroup(page, '采购管理')
  await expect(sidenav.locator('[data-page="purchase-center"]').first()).toBeVisible({ timeout: 15_000 })
  await visitCenter(page, '/purchase-center', ['采购订单', '入库结算明细'])
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toContain('采购中心')

  // 写入该账号收藏（采购中心），验证撤销后仅隐藏、不删除收藏数据
  await page.evaluate((uid) => {
    localStorage.setItem(`erp.nav.favorites.${uid}`, JSON.stringify(['purchase-center', 'dashboard']))
  }, userId)
  await page.goto('/#/dashboard')
  await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.sidenav')).toBeVisible({ timeout: 20_000 })
  await waitToastsGone(page)
  await expect(sidenav.locator('.nav-favorite [data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })

  // 管理员撤销最后一项采购权限
  saved = await request.put(`/api/access/users/${userId}/grants`, {
    headers: adminHeaders,
    data: { grants: [] },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  await refreshPermissions(page)
  await expect(page).not.toHaveURL(/purchase-center/, { timeout: 15_000 })
  await expect(page).toHaveURL(/dashboard/, { timeout: 15_000 })
  await waitToastsGone(page)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-favorite [data-page="purchase-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-recent [data-page="purchase-center"]')).toHaveCount(0)
  const favoritesStored = await page.evaluate((uid) => JSON.parse(localStorage.getItem(`erp.nav.favorites.${uid}`) || '[]'), userId)
  expect(favoritesStored).toContain('purchase-center')
  await page.screenshot({ path: resolve(QA_DIR, 'nav-revoked-purchase-hidden.png') })

  // 刷新 / 直达 URL / 旧 API 均无法恢复页面
  await page.reload()
  await expect(page.locator('.sidenav')).toBeVisible({ timeout: 20_000 })
  await waitToastsGone(page)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])
  await expectDeniedRedirect(page, '/purchase-center')
  const token = await apiToken(page)
  expect((await request.get('/api/purchase-orders', { headers: { Authorization: `Bearer ${token}` } })).status()).toBe(403)

  // 权限恢复后原收藏自动恢复显示
  saved = await request.put(`/api/access/users/${userId}/grants`, {
    headers: adminHeaders,
    data: { grants: [{ permission: 'purchase:receive', effect: 'allow', reason: 'E2E 恢复授权' }] },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  await refreshPermissions(page)
  await expect(sidenav.locator('.nav-favorite [data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expect(sidenav.locator('.nav-favorite [data-page="purchase-center"]')).toBeVisible()
  await context.close()
})

test('AUTO-06 测试E：多角色权限并集自动合并，不因单角色缺失而覆盖已获授权', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ACCOUNTS.multi)
  const sidenav = page.locator('.sidenav')
  // 仓管角色 + 采购角色：两个中心都自动显示
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expect(sidenav.locator('[data-page="warehouse-center"]')).toHaveCount(1)
  await expandNavGroup(page, '采购管理')
  await expect(sidenav.locator('[data-page="purchase-center"]').first()).toBeVisible({ timeout: 15_000 })
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await visitCenter(page, '/purchase-center', ['采购申请', '采购询价', '采购订单', '入库结算明细'])
  const token = await apiToken(page)
  expect((await request.get('/api/purchase-orders', { headers: { Authorization: `Bearer ${token}` } })).status()).toBe(200)
  await page.screenshot({ path: resolve(QA_DIR, 'nav-multi-role.png') })
  await context.close()
})

test('AUTO-07 测试F：临时授权生效自动显示采购中心，到期后自动重新计算并隐藏', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const adminHeaders = { Authorization: `Bearer ${state.token}` }
  const userId = state.ids[ACCOUNTS.temp.username]
  const expiresAt = localIso(25)
  let saved = await request.put(`/api/access/users/${userId}/grants`, {
    headers: adminHeaders,
    data: {
      grants: [{ permission: 'purchase:receive', effect: 'allow', expires_at: expiresAt, reason: 'E2E 临时授权' }],
    },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  await uiLogin(page, ACCOUNTS.temp)
  const sidenav = page.locator('.sidenav')
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expandNavGroup(page, '采购管理')
  await expect(sidenav.locator('[data-page="purchase-center"]').first()).toBeVisible({ timeout: 15_000 })
  // 不手动刷新/不派发事件，等待前端按 next_expiry 定时自动刷新后隐藏
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(0, { timeout: 60_000 })
  await waitToastsGone(page)
  await expectDeniedRedirect(page, '/purchase-center')
  const token = await apiToken(page)
  expect((await request.get('/api/purchase-orders', { headers: { Authorization: `Bearer ${token}` } })).status()).toBe(403)
  await context.close()
})

test('AUTO-08 测试G：同一浏览器切换管理员/仓管/销售/部分权限账号，无标签/最近/收藏/缓存串号', async ({ browser }) => {
  test.setTimeout(300_000)
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()

  // 管理员：打开财务中心、采购中心并写入收藏
  await uiLogin(page, ADMIN)
  await visitCenter(page, '/finance-center')
  await visitCenter(page, '/purchase-center')
  await page.evaluate((uid) => {
    localStorage.setItem(`erp.nav.favorites.${uid}`, JSON.stringify(['finance-center', 'purchase-center', 'dashboard']))
  }, state.adminId)
  await uiLogout(page)

  // 仓管账号：只显示自己的业务中心，无管理员页签/收藏/最近
  await uiLogin(page, ACCOUNTS.warehouse)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])
  const sidenav = page.locator('.sidenav')
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-favorite [data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-recent [data-page="finance-center"]')).toHaveCount(0)
  const warehouseStorage = await page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith('erp.tabs.')))
  expect(warehouseStorage).toContain(`erp.tabs.${state.ids[ACCOUNTS.warehouse.username]}`)
  const warehouseTabs = await page.evaluate(
    (uid) => JSON.parse(sessionStorage.getItem(`erp.tabs.${uid}`) || '[]'),
    state.ids[ACCOUNTS.warehouse.username],
  )
  expect(warehouseTabs.map((tab) => tab.path)).toEqual(['/dashboard'])
  await uiLogout(page)

  // 销售账号
  await uiLogin(page, ACCOUNTS.sales)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])
  await expect(sidenav.locator('[data-page="sales-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expandNavGroup(page, '销售管理')
  await expect(sidenav.locator('[data-page="sales-center"]').first()).toBeVisible({ timeout: 15_000 })
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(0)
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-favorite')).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, 'nav-sales.png') })
  await uiLogout(page)

  // 部分权限账号：只显示采购中心
  await uiLogin(page, ACCOUNTS.partial)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])
  await expect(sidenav.locator('[data-page="purchase-center"]')).toHaveCount(1, { timeout: 15_000 })
  await expandNavGroup(page, '采购管理')
  await expect(sidenav.locator('[data-page="purchase-center"]').first()).toBeVisible({ timeout: 15_000 })
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('[data-page="system-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-favorite [data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-recent [data-page="finance-center"]')).toHaveCount(0)
  await context.close()
})

test('AUTO-09 测试H：权限边界——只读所需信息不代替修改/审核，入库不代替出库', async ({ browser, request }) => {
  test.setTimeout(180_000)
  const partialContext = await browser.newContext()
  const partialPage = await partialContext.newPage()
  await uiLogin(partialPage, ACCOUNTS.partial)
  const partialToken = await apiToken(partialPage)
  const partialHeaders = { Authorization: `Bearer ${partialToken}` }
  // 有采购入库确认：可读采购订单；编辑/删除/审核均被后端拒绝
  expect((await request.get('/api/purchase-orders', { headers: partialHeaders })).status()).toBe(200)
  expect((await request.put('/api/purchase-orders/999999', { headers: partialHeaders, data: {} })).status()).toBe(403)
  expect((await request.delete('/api/purchase-orders/999999', { headers: partialHeaders })).status()).toBe(403)
  expect([403, 404]).toContain(
    (await request.post('/api/purchase-orders/999999/status', { headers: partialHeaders, data: { action: 'approve' } })).status(),
  )
  await partialContext.close()

  const warehouseContext = await browser.newContext()
  const warehousePage = await warehouseContext.newPage()
  await uiLogin(warehousePage, ACCOUNTS.warehouse)
  const warehouseToken = await apiToken(warehousePage)
  const warehouseHeaders = { Authorization: `Bearer ${warehouseToken}` }
  // 仓管有入库/出库查看权限；采购审核与销售审核仍被拒绝
  expect((await request.get('/api/inbounds', { headers: warehouseHeaders })).status()).toBe(200)
  expect((await request.get('/api/outbounds', { headers: warehouseHeaders })).status()).toBe(200)
  expect((await request.get('/api/purchase-orders', { headers: warehouseHeaders })).status()).toBe(403)
  expect([403, 404]).toContain(
    (await request.post('/api/purchase-orders/999999/status', { headers: warehouseHeaders, data: { action: 'approve' } })).status(),
  )
  await warehouseContext.close()

  // 销售账号无采购权限
  const salesContext = await browser.newContext()
  const salesPage = await salesContext.newPage()
  await uiLogin(salesPage, ACCOUNTS.sales)
  const salesToken = await apiToken(salesPage)
  expect((await request.get('/api/purchase-orders', { headers: { Authorization: `Bearer ${salesToken}` } })).status()).toBe(403)
  await salesContext.close()
})
