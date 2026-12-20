import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * P0 RBAC 动态导航与权限隔离（真实后端 + 真实前端，不 mock）。
 *
 * - 通过管理员 API 临时创建 4 个测试账号（销售 / 仓库 / 生产 / 多角色），结束后删除；
 * - 菜单、直接 URL 拦截只依据后端 /auth/menus 最终有效权限；
 * - 管理员在账号权限页只读预览指定账号的最终菜单/动作；
 * - 用户级授权/回收（allow / deny）在用户不重新登录的情况下，下一次导航即生效。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/RBAC_UPGRADE')

const ADMIN = { username: 'admin', password: 'admin123' }
const PASSWORD = '123456'
const SALES = { username: 'rbt_sales', password: PASSWORD, fullName: 'RBAC销售' }
const WAREHOUSE = { username: 'rbt_wh', password: PASSWORD, fullName: 'RBAC仓管' }
const PRODUCTION = { username: 'rbt_prod', password: PASSWORD, fullName: 'RBAC生产' }
const MULTI = { username: 'rbt_multi', password: PASSWORD, fullName: 'RBAC多角色' }
const TEST_ACCOUNTS = [SALES, WAREHOUSE, PRODUCTION, MULTI]

const adminState = { token: '', ids: {} }

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({ request }) => {
  mkdirSync(QA_DIR, { recursive: true })
  const login = await request.post('/api/auth/login', { data: ADMIN })
  expect(login.ok(), await login.text()).toBeTruthy()
  adminState.token = (await login.json()).access_token
  const headers = { Authorization: `Bearer ${adminState.token}` }

  // 清理上一次异常中断残留的同名测试账号
  const existing = await request.get('/api/users', { params: { keyword: 'rbt_', page_size: 100 }, headers })
  if (existing.ok()) {
    for (const row of (await existing.json()).items || []) {
      await request.delete(`/api/users/${row.id}`, { headers })
    }
  }

  for (const account of [SALES, WAREHOUSE, PRODUCTION]) {
    const roleKey = account === SALES ? 'sales' : account === WAREHOUSE ? 'warehouse' : 'production_staff'
    const created = await request.post('/api/users', {
      headers,
      data: { username: account.username, password: account.password, full_name: account.fullName, role: roleKey },
    })
    expect(created.ok(), await created.text()).toBeTruthy()
    adminState.ids[account.username] = (await created.json()).id
  }
  // 多角色：主角色 quality（质量）+ 附加 warehouse（仓库）
  const createdMulti = await request.post('/api/users', {
    headers,
    data: { username: MULTI.username, password: MULTI.password, full_name: MULTI.fullName, role: 'quality' },
  })
  expect(createdMulti.ok(), await createdMulti.text()).toBeTruthy()
  adminState.ids[MULTI.username] = (await createdMulti.json()).id
  const bind = await request.put(`/api/access/users/${adminState.ids[MULTI.username]}/roles`, {
    headers,
    data: { role_keys: ['warehouse'] },
  })
  expect(bind.ok(), await bind.text()).toBeTruthy()
})

test.afterAll(async ({ request }) => {
  if (!adminState.token) return
  const headers = { Authorization: `Bearer ${adminState.token}` }
  for (const account of TEST_ACCOUNTS) {
    const id = adminState.ids[account.username]
    if (!id) continue
    // 先清空用户级授权，再删除账号
    await request.put(`/api/access/users/${id}/grants`, { headers, data: { grants: [] } })
    await request.delete(`/api/users/${id}`, { headers })
  }
})

async function relogin(page, account) {
  // 先进入站点取得同源上下文，再清缓存并刷新，避免在 about:blank 读取 localStorage
  await page.goto('/#/login')
  await page.evaluate(() => localStorage.clear())
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page).toHaveURL(/login/, { timeout: 15_000 })
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
  await expect(page.locator('.sidebar')).toBeVisible({ timeout: 20_000 })
}

async function apiLogin(request, account) {
  const response = await request.post('/api/auth/login', { data: account })
  expect(response.ok(), await response.text()).toBeTruthy()
  return (await response.json()).access_token
}

async function openGroup(page, name) {
  const head = page.locator('.sidebar .group-head').filter({ hasText: name }).first()
  await expect(head).toBeVisible({ timeout: 15_000 })
  if ((await head.getAttribute('aria-expanded')) !== 'true') await head.click()
  return head
}

test('RBAC-01 销售账号看不到财务/系统菜单，直接访问无权限 URL 被拦截', async ({ page }) => {
  await relogin(page, SALES)
  const nav = page.locator('.sidebar')
  await openGroup(page, '销售管理')
  await expect(nav.locator('[data-page="sales-center"]').first()).toBeVisible()
  await expect(nav.locator('.group-name', { hasText: '销售管理' })).toBeVisible()
  await expect(nav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(nav.locator('[data-page="access-control"]')).toHaveCount(0)
  await expect(nav.locator('.group-name', { hasText: '财务管理' })).toHaveCount(0)
  await expect(nav.locator('.group-name', { hasText: '系统设置' })).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, '01-sales-menu.png') })

  await page.goto('/#/finance-center')
  await expect(page).not.toHaveURL(/finance-center/, { timeout: 15_000 })
  await expect(page.locator('.el-message').filter({ hasText: '无权访问' }).first()).toBeVisible()
  await page.screenshot({ path: resolve(QA_DIR, '02-sales-direct-url-denied.png') })

  await page.goto('/#/access-control')
  await expect(page).not.toHaveURL(/access-control/, { timeout: 15_000 })
})

test('RBAC-02 仓库账号隐藏财务/系统/客户档案菜单，直接访问无权限 URL 被拦截', async ({ page }) => {
  await relogin(page, WAREHOUSE)
  const nav = page.locator('.sidebar')
  await openGroup(page, '库存仓储')
  await expect(nav.locator('[data-page="warehouse-center"]').first()).toBeVisible()
  await expect(nav.locator('.group-name', { hasText: '库存仓储' })).toBeVisible()
  // 仓库角色因 outbound:view / return:view 可进销售中心的出库/退货页签（后端允许）；
  // 但没有客户/供应商档案、财务、系统管理权限，这些菜单必须隐藏
  await expect(nav.locator('[data-page="partner-center"]')).toHaveCount(0)
  await expect(nav.locator('.group-name', { hasText: '客户与供应商' })).toHaveCount(0)
  await expect(nav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, '03-warehouse-menu.png') })

  await page.goto('/#/access-control')
  await expect(page).not.toHaveURL(/access-control/, { timeout: 15_000 })
  await expect(page.locator('.el-message').filter({ hasText: '无权访问' }).first()).toBeVisible()
  await page.goto('/#/finance-center')
  await expect(page).not.toHaveURL(/finance-center/, { timeout: 15_000 })
})

test('RBAC-03 生产账号菜单来自后端：有 BOM/生产/库存，无财务/系统管理', async ({ page }) => {
  await relogin(page, PRODUCTION)
  const nav = page.locator('.sidebar')
  await openGroup(page, '生产管理')
  await openGroup(page, 'BOM 与工程')
  await expect(nav.locator('[data-page="production-center"]').first()).toBeVisible()
  await expect(nav.locator('[data-page="bom-center"]').first()).toBeVisible()
  await expect(nav.locator('.group-name', { hasText: '生产管理' })).toBeVisible()
  await expect(nav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(nav.locator('[data-page="access-control"]')).toHaveCount(0)
  await expect(nav.locator('.group-name', { hasText: '财务管理' })).toHaveCount(0)
  await expect(nav.locator('.group-name', { hasText: '系统设置' })).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, '04-production-menu.png') })

  await page.goto('/#/finance-center')
  await expect(page).not.toHaveURL(/finance-center/, { timeout: 15_000 })
})

test('RBAC-04 多角色账号菜单/权限并集（质量 + 仓库），API 与侧栏一致', async ({ page, request }) => {
  const token = await apiLogin(request, MULTI)
  const menusResp = await request.get('/api/auth/menus', { headers: { Authorization: `Bearer ${token}` } })
  expect(menusResp.ok()).toBeTruthy()
  const menus = await menusResp.json()
  const pages = (menus.menu || []).flatMap((group) => group.pages.map((p) => p.name))
  expect(pages).toContain('quality')
  expect(pages).toContain('warehouse-center')
  expect(pages).not.toContain('finance-center')
  expect(menus.permissions).toContain('quality:manage')
  expect(menus.permissions).toContain('inbound:manage')
  expect(menus.permissions).not.toContain('finance:view')

  await relogin(page, MULTI)
  const nav = page.locator('.sidebar')
  await openGroup(page, '质量管理')
  await openGroup(page, '库存仓储')
  await expect(nav.locator('[data-page="quality"]').first()).toBeVisible()
  await expect(nav.locator('[data-page="warehouse-center"]').first()).toBeVisible()
  await expect(nav.locator('.group-name', { hasText: '质量管理' })).toBeVisible()
  await expect(nav.locator('.group-name', { hasText: '库存仓储' })).toBeVisible()
  await expect(nav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, '05-multirole-menu.png') })

  await page.goto('/#/finance-center')
  await expect(page).not.toHaveURL(/finance-center/, { timeout: 15_000 })
})

test('RBAC-05 管理员在账号权限页只读预览指定账号的最终菜单/动作', async ({ page, request }) => {
  await relogin(page, ADMIN)
  await page.goto('/#/access-control')
  await expect(page.getByRole('heading', { name: '账号与标签权限' })).toBeVisible({ timeout: 20_000 })
  const search = page.getByPlaceholder('搜索用户名 / 姓名')
  await search.fill(SALES.username)
  await search.press('Enter')
  const userItem = page.locator('.user-item').filter({ hasText: SALES.username }).first()
  await expect(userItem).toBeVisible({ timeout: 15_000 })
  await userItem.click()

  const card = page.locator('.card').filter({ hasText: '菜单与动作预览（只读）' }).first()
  await expect(card).toBeVisible({ timeout: 15_000 })
  await expect(card).toContainText('销售中心')
  await expect(card).toContainText('sales:manage')
  await expect(card).not.toContainText('财务管理')
  // 业务中心自动状态会列出所有中心（含自动隐藏项），因此按预览菜单条目与自动状态断言
  await expect(card.locator('.scope-line').filter({ hasText: '系统管理中心' })).toHaveCount(0)
  await expect(page.locator('.center-auto-status [data-center="system"]').first()).toHaveAttribute('data-visible', '0')
  await expect(page.locator('.center-auto-status [data-center="purchase"]').first()).toHaveAttribute('data-visible', '0')
  await expect(card).toContainText('不切换当前登录身份')
  await card.scrollIntoViewIfNeeded()
  await page.screenshot({ path: resolve(QA_DIR, '06-admin-preview-sales.png') })

  // 普通用户调用预览接口必须被后端拒绝
  const salesToken = await apiLogin(request, SALES)
  const denied = await request.get(`/api/access/users/${adminState.ids[SALES.username]}/preview`, {
    headers: { Authorization: `Bearer ${salesToken}` },
  })
  expect(denied.status()).toBe(403)
})

test('RBAC-06 用户级授权/回收无需退出登录：allow 后菜单出现并可直达，deny 后被拦截', async ({
  page,
  request,
}) => {
  const adminHeaders = { Authorization: `Bearer ${adminState.token}` }
  const salesId = adminState.ids[SALES.username]
  await relogin(page, SALES)
  const nav = page.locator('.sidebar')
  await expect(nav.locator('[data-page="finance-center"]')).toHaveCount(0)

  // 管理员授予 finance:view（用户级 allow）
  let saved = await request.put(`/api/access/users/${salesId}/grants`, {
    headers: adminHeaders,
    data: { grants: [{ permission: 'finance:view', effect: 'allow', reason: 'E2E 临时授权' }] },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()

  // 不退出登录、不刷新页面；等待路由守卫的菜单同步节流窗口后直接进入财务中心
  await page.waitForTimeout(3300)
  await page.goto('/#/finance-center')
  await expect(page).toHaveURL(/finance-center/, { timeout: 15_000 })
  await openGroup(page, '财务管理')
  await expect(nav.locator('[data-page="finance-center"]').first()).toBeVisible({ timeout: 15_000 })
  await expect(nav.locator('.group-name', { hasText: '财务管理' })).toBeVisible()
  await page.screenshot({ path: resolve(QA_DIR, '07-grant-finance-without-relogin.png') })

  // 管理员回收 finance:view（用户级 deny 优先于已授予的 allow 与角色权限）
  saved = await request.put(`/api/access/users/${salesId}/grants`, {
    headers: adminHeaders,
    data: {
      grants: [
        { permission: 'finance:view', effect: 'deny', reason: 'E2E 临时回收' },
      ],
    },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()

  await page.waitForTimeout(3300)
  await page.goto('/#/finance-center')
  await expect(page).not.toHaveURL(/finance-center/, { timeout: 15_000 })
  await expect(page.locator('.el-message').filter({ hasText: '无权访问' }).first()).toBeVisible()
  await expect(nav.locator('[data-page="finance-center"]')).toHaveCount(0, { timeout: 15_000 })
  await page.screenshot({ path: resolve(QA_DIR, '08-deny-finance-redirect.png') })

  // 后端接口同样立即拒绝（前端跳转不是安全边界）
  const status = await page.evaluate(async () => {
    const token = localStorage.getItem('erp_token')
    const response = await fetch('/api/decision/cashflow?days=30', {
      headers: { Authorization: `Bearer ${token}` },
    })
    return response.status
  })
  expect(status).toBe(403)

  // 还原用户级授权，避免遗留临时授权
  await request.put(`/api/access/users/${salesId}/grants`, { headers: adminHeaders, data: { grants: [] } })
})

test('RBAC-07 后端菜单驱动的侧栏仍支持搜索/收藏/折叠', async ({ page }) => {
  await relogin(page, SALES)
  const nav = page.locator('.sidebar')
  await expect(nav.locator('.nav-group').first()).toBeVisible()
  const groupCount = await nav.locator('.nav-group').count()
  await openGroup(page, '销售管理')

  // 搜索过滤：只剩命中分组/页面
  const filter = page.getByPlaceholder('筛选菜单')
  await filter.fill('销售中心')
  await expect(nav.locator('[data-page="sales-center"]').first()).toBeVisible()
  await expect.poll(async () => nav.locator('.nav-group').count()).toBeLessThan(groupCount)
  await filter.fill('')
  await expect.poll(async () => nav.locator('.nav-group').count()).toBe(groupCount)

  // 收藏：悬停导航行点击星标，出现“收藏”分组
  const row = nav.locator('.nav-row').filter({ has: page.locator('[data-page="sales-center"]') }).first()
  await row.hover()
  await row.locator('.star-btn').click()
  await expect(nav.locator('.nav-favorite')).toBeVisible()
  await expect(nav.locator('.nav-favorite [data-page="sales-center"]').first()).toBeVisible()
  // 取消收藏
  await nav.locator('.nav-favorite .star-btn.on').first().click()
  await expect(nav.locator('.nav-favorite')).toHaveCount(0)

  // 折叠：点击顶栏按钮后侧栏只显示图标
  await page.getByRole('button', { name: '收起侧栏' }).click()
  await expect(page.locator('.sidenav.collapsed')).toBeVisible()
  await page.getByRole('button', { name: '展开侧栏' }).click()
  await expect(page.locator('.sidenav.collapsed')).toHaveCount(0)
})
