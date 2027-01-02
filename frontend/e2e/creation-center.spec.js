import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * P0 统一业务创建中心 E2E（真实后端 + 真实前端，不 mock 接口）。
 *
 * - 通过管理员 API 创建/清理 ccx_ 前缀的测试账号，不污染演示账号的权限；
 * - 顶部只保留创建中心这一个「新建」入口（BusinessCreationCenter 自包含组件）；
 * - 账号权限全部由后端 /api/creation-center/actions 按最终有效权限计算；
 * - 手动新建验证跳转 query 与真实业务表单；智能导入验证复用全局导入抽屉；
 * - 截图输出到 docs/qa/PERMISSION_AWARE_CREATION/creation-*.png。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/PERMISSION_AWARE_CREATION')
const PASSWORD = '123456'
const ADMIN = { username: 'admin', password: 'admin123' }

const ACCOUNTS = {
  sales: { username: 'ccx_sales', fullName: '创建中心销售', role: 'sales' },
  purchaser: { username: 'ccx_buyer', fullName: '创建中心采购', role: 'purchaser' },
  warehouse: { username: 'ccx_wh', fullName: '创建中心仓管', role: 'warehouse' },
  warehouseManager: { username: 'ccx_whm', fullName: '创建中心仓库管理员', role: 'warehouse_manager' },
  production: { username: 'ccx_prod', fullName: '创建中心生产', role: 'production_staff' },
  finance: { username: 'ccx_fin', fullName: '创建中心财务', role: 'finance' },
  staff: { username: 'ccx_staff', fullName: '创建中心员工', role: 'staff' },
  multi: { username: 'ccx_multi', fullName: '创建中心多角色', role: 'quality' },
  grant: { username: 'ccx_grant', fullName: '创建中心授权员工', role: 'staff' },
}

const state = { token: '', ids: {}, prefsKeys: {} }

function auth(token = state.token) {
  return { Authorization: `Bearer ${token}` }
}

async function shot(page, name) {
  // 等登录欢迎/背景接口提示等临时消息消失，截图只保留创建中心本身
  await page.locator('.el-message').first().waitFor({ state: 'hidden', timeout: 6000 }).catch(() => {})
  return page.screenshot({ path: resolve(QA_DIR, name) })
}

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({ request }) => {
  mkdirSync(QA_DIR, { recursive: true })
  const login = await request.post('/api/auth/login', { data: ADMIN })
  expect(login.ok(), await login.text()).toBeTruthy()
  state.token = (await login.json()).access_token

  // 清理上次异常中断残留的 ccx_ 账号
  const existing = await request.get('/api/users', {
    params: { keyword: 'ccx_', page_size: 100 },
    headers: auth(),
  })
  if (existing.ok()) {
    for (const row of (await existing.json()).items || []) {
      await request.put(`/api/access/users/${row.id}/grants`, { headers: auth(), data: { grants: [] } }).catch(() => {})
      await request.delete(`/api/users/${row.id}`, { headers: auth() }).catch(() => {})
    }
  }

  for (const [key, account] of Object.entries(ACCOUNTS)) {
    const created = await request.post('/api/users', {
      headers: auth(),
      data: {
        username: account.username,
        password: PASSWORD,
        full_name: account.fullName,
        role: account.role,
      },
    })
    expect(created.ok(), await created.text()).toBeTruthy()
    state.ids[key] = (await created.json()).id
  }

  // 多角色：主角色 quality（质检）+ 附加 warehouse（仓库操作员）
  const bind = await request.put(`/api/access/users/${state.ids.multi}/roles`, {
    headers: auth(),
    data: { role_keys: ['warehouse'] },
  })
  expect(bind.ok(), await bind.text()).toBeTruthy()

  // 用户级 grant：普通员工 + 销售查看/新建 + 文档导入
  const grants = await request.put(`/api/access/users/${state.ids.grant}/grants`, {
    headers: auth(),
    data: {
      grants: [
        { permission: 'sales:view', effect: 'allow', reason: '创建中心 E2E' },
        { permission: 'sales:manage', effect: 'allow', reason: '创建中心 E2E' },
        { permission: 'document:import', effect: 'allow', reason: '创建中心 E2E' },
      ],
    },
  })
  expect(grants.ok(), await grants.text()).toBeTruthy()
})

test.afterAll(async ({ request }) => {
  if (!state.token) return
  for (const id of Object.values(state.ids)) {
    await request.put(`/api/access/users/${id}/grants`, { headers: auth(), data: { grants: [] } }).catch(() => {})
    await request.delete(`/api/users/${id}`, { headers: auth() }).catch(() => {})
  }
})

async function loginAs(page, account, { expectLanding = /dashboard/, keepPrefs = false } = {}) {
  await page.goto('/#/login')
  await page.evaluate((preservePrefs) => {
    if (preservePrefs) {
      for (const key of ['erp_token', 'erp_user', 'erp_menu', 'erp_perm_version', 'erp_next_expiry']) {
        localStorage.removeItem(key)
      }
    } else {
      localStorage.clear()
    }
    sessionStorage.clear()
  }, keepPrefs)
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByPlaceholder('用户名')).toBeVisible({ timeout: 20_000 })
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password || PASSWORD)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page.locator('.topbar')).toBeVisible({ timeout: 30_000 })
  if (expectLanding) await expect(page).toHaveURL(expectLanding, { timeout: 30_000 })
  await expect(page.locator('.sidebar')).toBeVisible({ timeout: 20_000 })
}

async function backendActions(page, token) {
  const response = await page.request.get('/api/creation-center/actions', { headers: auth(token) })
  expect(response.ok(), await response.text()).toBeTruthy()
  return (await response.json()).actions || []
}

async function userToken(page, username, password = PASSWORD) {
  const response = await page.request.post('/api/auth/login', { data: { username, password } })
  expect(response.ok(), await response.text()).toBeTruthy()
  return (await response.json()).access_token
}

const trigger = (page) => page.getByTestId('creation-center-trigger')
const dialog = (page) => page.locator('.creation-center-dialog')

async function openCenter(page) {
  await expect(trigger(page)).toBeVisible({ timeout: 20_000 })
  await trigger(page).click()
  await expect(dialog(page)).toBeVisible({ timeout: 10_000 })
  await expect(page.getByTestId('creation-center-search')).toBeVisible()
  return dialog(page)
}

async function closeCenter(page) {
  await page.keyboard.press('Escape')
  await expect(dialog(page)).toBeHidden({ timeout: 10_000 })
}

async function renderedActionKeys(page) {
  return dialog(page)
    .locator('[data-action-key]')
    .evaluateAll((nodes) => nodes.map((node) => node.getAttribute('data-action-key')))
}

async function trackHistory(page) {
  await page.evaluate(() => {
    window.__ccNav = []
    const push = history.pushState.bind(history)
    const replace = history.replaceState.bind(history)
    history.pushState = function (state, title, url) {
      window.__ccNav.push(String(url))
      return push(state, title, url)
    }
    history.replaceState = function (state, title, url) {
      window.__ccNav.push(String(url))
      return replace(state, title, url)
    }
  })
}

async function navUrls(page) {
  return page.evaluate(() => window.__ccNav || [])
}

test('admin：顶部单一新建入口，创建中心按领域展示真实动作并区分手动/导入', async ({ page }) => {
  await loginAs(page, ADMIN)
  // 顶栏只有一个「新建」触发按钮
  await expect(trigger(page)).toHaveCount(1)
  await expect(page.locator('.topbar-center .create-btn')).toHaveCount(0)
  await expect(page.getByTestId('topbar-quick-create')).toHaveCount(0)
  await openCenter(page)

  const apiActions = await backendActions(page, state.token)
  const apiKeys = apiActions.map((item) => item.key).sort()
  const uiKeys = (await renderedActionKeys(page)).sort()
  expect(uiKeys).toEqual(apiKeys)
  expect(uiKeys).toEqual(expect.arrayContaining([
    'sales_order', 'purchase_order', 'requisition', 'inbound', 'product', 'customer',
    'supplier', 'quotation', 'sales_return', 'purchase_return', 'inquiry', 'outbound',
    'transfer', 'stocktake', 'stock_adjustment', 'production_order', 'bom', 'invoice',
    'payable_payment', 'receivable_payment', 'voucher', 'inventory_import',
  ]))
  // 22 个真实动作全部可用：登记收款已接入 ?new=1（弹窗内可独立选择客户）
  expect(uiKeys).toContain('transfer')
  expect(uiKeys).toContain('production_order')
  expect(uiKeys).toContain('voucher')
  expect(uiKeys).toContain('receivable_payment')
  // 分组标题（销售/采购/仓储/库存/生产/基础资料/其他）可见
  for (const group of ['销售', '采购', '仓储', '库存', '生产', '基础资料', '其他']) {
    await expect(dialog(page).locator('.creation-group-title', { hasText: group }).first()).toBeVisible()
  }

  await dialog(page).getByTestId('creation-action-sales_order').click()
  await expect(dialog(page).getByTestId('creation-detail-label')).toHaveText('销售订单')
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建销售订单')
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()

  // 智能文档导入搜索：只匹配当前账号可见且具备导入通道的动作
  await page.getByTestId('creation-center-search').fill('智能文档导入')
  const importKeys = await renderedActionKeys(page)
  expect(importKeys.sort()).toEqual(apiActions.filter((item) => item.importSupported).map((item) => item.key).sort())
  await expect(dialog(page).getByTestId('creation-action-transfer')).toHaveCount(0)
  await shot(page, 'creation-admin-center.png')
  await page.getByTestId('creation-center-search').fill('入库')
  await expect(dialog(page).getByTestId('creation-action-inbound')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-action-sales_order')).toHaveCount(0)
  await page.getByTestId('creation-center-search').fill('不存在的业务')
  await expect(dialog(page).getByTestId('creation-center-empty')).toBeVisible()
  await closeCenter(page)
})

test('销售：只显示销售/客户相关动作，搜索不暴露无权业务，手动新建打开真实销售订单表单', async ({ page }) => {
  await loginAs(page, ACCOUNTS.sales)
  const token = await userToken(page, ACCOUNTS.sales.username)
  const apiActions = await backendActions(page, token)
  const apiKeys = apiActions.map((item) => item.key).sort()
  expect(apiKeys).toEqual(['customer', 'quotation', 'sales_order', 'sales_return'])

  await openCenter(page)
  expect((await renderedActionKeys(page)).sort()).toEqual(apiKeys)
  await expect(dialog(page).getByTestId('creation-action-inbound')).toHaveCount(0)
  await expect(dialog(page).getByTestId('creation-action-purchase_order')).toHaveCount(0)

  // 搜索“入库/采购”不暴露无权业务
  await page.getByTestId('creation-center-search').fill('入库')
  await expect(dialog(page).getByTestId('creation-center-empty')).toBeVisible()
  await expect(dialog(page).locator('[data-action-key="inbound"]')).toHaveCount(0)
  await page.getByTestId('creation-center-search').fill('采购')
  await expect(dialog(page).getByTestId('creation-center-empty')).toBeVisible()
  await page.getByTestId('creation-center-search').fill('智能文档导入')
  expect((await renderedActionKeys(page)).sort()).toEqual(['customer', 'quotation', 'sales_order'])
  await expect(dialog(page).getByTestId('creation-action-inbound')).toHaveCount(0)
  await page.getByTestId('creation-center-search').fill('')

  // 报价：手动（?new=1 打开原报价弹窗）+ 导入均可用
  await dialog(page).getByTestId('creation-action-quotation').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建销售报价')
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-import-reason')).toHaveCount(0)

  // 销售退货：手动可用；退货导入模块当前 registry 未支持，显示原因且禁用
  await dialog(page).getByTestId('creation-action-sales_return').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建销售退货')
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()
  await expect(dialog(page).getByTestId('creation-import-reason')).toContainText('退货')

  // 客户：手动 + 导入都可用
  await dialog(page).getByTestId('creation-action-customer').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建客户档案')
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()

  await dialog(page).getByTestId('creation-action-sales_order').click()
  await shot(page, 'creation-sales-center.png')

  // 常用置顶 + 记住常用方式（写入当前销售 user_id 的 localStorage 偏好）
  await dialog(page).getByTestId('creation-favorite-sales_order').click()
  await trackHistory(page)
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/sales-center\?tab=orders/, { timeout: 15_000 })
  const urls = await navUrls(page)
  expect(urls.some((url) => url.includes('sales-center') && url.includes('tab=orders') && url.includes('new=1'))).toBeTruthy()
  // 原 SalesOrders 的表格录入工作区被 useQuickCreate 打开，且 query 被消费后清理掉 new
  const orderForm = page.getByRole('dialog', { name: '销售订单' })
  await expect(orderForm).toBeVisible({ timeout: 15_000 })
  await expect(orderForm.getByRole('button', { name: '保存草稿' })).toBeVisible()
  await expect(orderForm.getByText('客户', { exact: true }).first()).toBeVisible()
  await expect(page).not.toHaveURL(/[?&]new=1/)

  // 关闭表单后重新打开创建中心：最近使用/置顶生效，且记住上次方式
  await orderForm.getByRole('button', { name: '返回列表' }).click()
  await expect(orderForm).toBeHidden({ timeout: 10_000 })
  await openCenter(page)
  await expect(dialog(page).locator('.creation-group-title', { hasText: '常用与最近' })).toBeVisible()
  await expect(dialog(page).getByTestId('creation-action-sales_order')).toContainText('置顶')
  await dialog(page).getByTestId('creation-action-sales_order').click()
  await expect(dialog(page).getByTestId('creation-manual-card')).toContainText('上次使用')
  const prefsRaw = await page.evaluate(() => {
    const out = {}
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i)
      if (key && key.startsWith('erp.creationCenter.prefs.')) out[key] = localStorage.getItem(key)
    }
    return out
  })
  const ownKey = `erp.creationCenter.prefs.${await page.evaluate(() => JSON.parse(localStorage.getItem('erp_user')).id)}`
  expect(Object.keys(prefsRaw)).toContain(ownKey)
  const prefs = JSON.parse(prefsRaw[ownKey])
  expect(prefs.favorites).toContain('sales_order')
  expect(prefs.recent[0]).toBe('sales_order')
  expect(prefs.preferredModes.sales_order).toBe('manual')
})

test('采购：采购动作可用但入库不出现（采购人员不获得采购管理外权限）', async ({ page }) => {
  await loginAs(page, ACCOUNTS.purchaser)
  const token = await userToken(page, ACCOUNTS.purchaser.username)
  const apiKeys = (await backendActions(page, token)).map((item) => item.key).sort()
  expect(apiKeys).toEqual(['inquiry', 'purchase_order', 'purchase_return', 'requisition', 'supplier'])

  await openCenter(page)
  expect((await renderedActionKeys(page)).sort()).toEqual(apiKeys)
  await expect(dialog(page).getByTestId('creation-action-inbound')).toHaveCount(0)
  await expect(dialog(page).getByTestId('creation-action-sales_order')).toHaveCount(0)
  await expect(dialog(page).getByTestId('creation-action-product')).toHaveCount(0)
  // “入库”会命中允许的采购订单说明（到货入库），但绝不能出现入库单动作
  await page.getByTestId('creation-center-search').fill('入库')
  await expect(dialog(page).getByTestId('creation-action-inbound')).toHaveCount(0)
  expect((await renderedActionKeys(page)).sort()).toEqual(['purchase_order'])
  // 搜索完全无权的“调拨/盘点”不暴露任何动作
  await page.getByTestId('creation-center-search').fill('调拨')
  await expect(dialog(page).getByTestId('creation-center-empty')).toBeVisible()
  await page.getByTestId('creation-center-search').fill('')

  // 采购订单：手动 + 导入
  await dialog(page).getByTestId('creation-action-purchase_order').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建采购订单')
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()

  // 供应商：手动 + 导入均可用
  await dialog(page).getByTestId('creation-action-supplier').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建供应商档案')
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-action-supplier')).toBeVisible()

  // 采购询价：手动可用，无导入通道
  await dialog(page).getByTestId('creation-action-inquiry').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建采购询价')
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()
  // 采购退货：手动可用（?new=1&kind=purchase），退货导入暂不支持
  await dialog(page).getByTestId('creation-action-purchase_return').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建采购退货')
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()

  await dialog(page).getByTestId('creation-action-purchase_order').click()
  await shot(page, 'creation-purchaser-center.png')
  await trackHistory(page)
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/purchase-center\?tab=orders/, { timeout: 15_000 })
  const urls = await navUrls(page)
  expect(urls.some((url) => url.includes('purchase-center') && url.includes('tab=orders') && url.includes('new=1'))).toBeTruthy()
  const purchaseForm = page.getByRole('dialog', { name: '采购订单' })
  await expect(purchaseForm).toBeVisible({ timeout: 15_000 })
  await expect(purchaseForm.getByRole('button', { name: '保存草稿' })).toBeVisible()
})

test('仓库操作员：入库/出库/调拨/盘点可手动新建；入库导入因缺 document:import 禁用并说明原因', async ({ page }) => {
  await loginAs(page, ACCOUNTS.warehouse)
  const token = await userToken(page, ACCOUNTS.warehouse.username)
  const apiActions = await backendActions(page, token)
  expect(apiActions.map((item) => item.key).sort()).toEqual(['inbound', 'outbound', 'stocktake', 'transfer'])
  const inbound = apiActions.find((item) => item.key === 'inbound')
  expect(inbound.manual_allowed).toBe(true)
  expect(inbound.import_allowed).toBe(false)
  expect(inbound.import_denied_reason).toContain('document:import')

  await openCenter(page)
  expect((await renderedActionKeys(page)).sort()).toEqual(['inbound', 'outbound', 'stocktake', 'transfer'])
  await dialog(page).getByTestId('creation-action-inbound').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建入库单')
  await expect(dialog(page).getByTestId('creation-import-submit')).toHaveCount(0)
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()
  await expect(dialog(page).getByTestId('creation-import-reason')).toContainText('document:import')
  await shot(page, 'creation-warehouse-operator-center.png')

  await trackHistory(page)
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/warehouse-center\?tab=inbounds/, { timeout: 15_000 })
  const urls = await navUrls(page)
  expect(urls.some((url) => url.includes('warehouse-center') && url.includes('tab=inbounds') && url.includes('new=1'))).toBeTruthy()
  // 真实入库单表单工作区打开（保存草稿按钮是 InboundEntryWorkspace 的真实入口）
  await expect(page.locator('[data-test="save-inbound"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.getByTestId('creation-center-dialog')).toBeHidden()
  await expect(page).not.toHaveURL(/[?&]new=1/)
})

test('仓库管理员：入库手动+导入均可用，导入打开现有全局抽屉并带仓储中心上下文；用户级 deny 即时生效', async ({ page, request }) => {
  await loginAs(page, ACCOUNTS.warehouseManager)
  const token = await userToken(page, ACCOUNTS.warehouseManager.username)
  const apiActions = await backendActions(page, token)
  const inbound = apiActions.find((item) => item.key === 'inbound')
  expect(inbound.manual_allowed).toBe(true)
  expect(inbound.importSupported).toBe(true)
  expect(inbound.import_allowed).toBe(true)

  await openCenter(page)
  await dialog(page).getByTestId('creation-action-inbound').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-import-reason')).toHaveCount(0)
  await shot(page, 'creation-warehouse-manager-import.png')

  // 智能导入打开现有 PR99 全局抽屉并带 module/docType/center/context
  await dialog(page).getByTestId('creation-import-submit').click()
  const drawer = page.locator('.global-doc-import-drawer')
  await expect(drawer).toBeVisible({ timeout: 15_000 })
  await expect(drawer.locator('.page-title')).toContainText('智能文档导入')
  await expect(drawer.getByTestId('document-import-embedded-context')).toContainText('仓储中心')
  await drawer.getByTestId('global-doc-import-close').click()
  await expect(drawer).toBeHidden({ timeout: 10_000 })
  await expect(dialog(page)).toBeHidden({ timeout: 10_000 })

  // 用户级 deny inbound:manage：不重新登录，权限快照刷新后入库动作立即消失（库存导入等其他授权动作仍在）；allow 后恢复
  const deny = await request.put(`/api/access/users/${state.ids.warehouseManager}/grants`, {
    headers: auth(),
    data: { grants: [{ permission: 'inbound:manage', effect: 'deny', reason: 'E2E 即时回收' }] },
  })
  expect(deny.ok(), await deny.text()).toBeTruthy()
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect.poll(async () => {
    const current = await page.request.get('/api/creation-center/actions', { headers: auth(token) })
    return (await current.json()).actions.map((item) => item.key)
  }, { timeout: 20_000 }).not.toContain('inbound')
  await openCenter(page)
  const afterDenyKeys = await renderedActionKeys(page)
  expect(afterDenyKeys).not.toContain('inbound')
  expect(afterDenyKeys).toContain('inventory_import')
  expect(afterDenyKeys).toContain('transfer')
  await expect(dialog(page).getByTestId('creation-action-inbound')).toHaveCount(0)
  await closeCenter(page)
  const deniedApi = await page.request.get('/api/creation-center/actions', { headers: auth(token) })
  expect((await deniedApi.json()).actions.map((item) => item.key)).not.toContain('inbound')

  const allow = await request.put(`/api/access/users/${state.ids.warehouseManager}/grants`, {
    headers: auth(),
    data: { grants: [] },
  })
  expect(allow.ok(), await allow.text()).toBeTruthy()
  await page.evaluate(() => window.dispatchEvent(new Event('focus')))
  await expect.poll(async () => {
    const current = await page.request.get('/api/creation-center/actions', { headers: auth(token) })
    return (await current.json()).actions.map((item) => item.key)
  }, { timeout: 20_000 }).toContain('inbound')
  await openCenter(page)
  await expect(dialog(page).getByTestId('creation-action-inbound')).toBeVisible()
  await dialog(page).getByTestId('creation-action-inbound').click()
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()
  await closeCenter(page)
})

test('多角色 + 用户级 grant：动作按最终有效权限并集/授权计算，偏好按 user_id 隔离', async ({ page }) => {
  // 多角色 quality + warehouse：只有仓库操作员带来的入库手动新建；没有 document:import
  await loginAs(page, ACCOUNTS.multi)
  const multiToken = await userToken(page, ACCOUNTS.multi.username)
  const multiKeys = (await backendActions(page, multiToken)).map((item) => item.key).sort()
  expect(multiKeys).toEqual(['inbound', 'outbound', 'stocktake', 'transfer'])
  await openCenter(page)
  expect((await renderedActionKeys(page)).sort()).toEqual(['inbound', 'outbound', 'stocktake', 'transfer'])
  await dialog(page).getByTestId('creation-action-inbound').click()
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()
  await expect(dialog(page).getByTestId('creation-import-reason')).toContainText('document:import')
  await shot(page, 'creation-multi-role-center.png')
  await closeCenter(page)

  // 用户级 grant 员工：只获得销售订单（手动+导入）
  await loginAs(page, ACCOUNTS.grant)
  const grantToken = await userToken(page, ACCOUNTS.grant.username)
  const grantKeys = (await backendActions(page, grantToken)).map((item) => item.key)
  expect(grantKeys).toEqual(['sales_order'])
  await openCenter(page)
  expect(await renderedActionKeys(page)).toEqual(['sales_order'])
  await dialog(page).getByTestId('creation-action-sales_order').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()
  await shot(page, 'creation-user-grant-center.png')
  await page.getByTestId('creation-center-search').fill('智能文档导入')
  expect(await renderedActionKeys(page)).toEqual(['sales_order'])
  await page.getByTestId('creation-center-search').fill('')
  // 置顶并记录最近使用（记在 grant 的 user_id 偏好下）
  await dialog(page).getByTestId('creation-favorite-sales_order').click()
  await dialog(page).getByTestId('creation-manual-submit').click()
  const grantOrderForm = page.getByRole('dialog', { name: '销售订单' })
  await expect(grantOrderForm).toBeVisible({ timeout: 15_000 })
  await grantOrderForm.getByRole('button', { name: '返回列表' }).click()
  await expect(grantOrderForm).toBeHidden({ timeout: 10_000 })
  await openCenter(page)
  await expect(dialog(page).locator('.creation-group-title', { hasText: '常用与最近' })).toBeVisible()
  await expect(dialog(page).getByTestId('creation-action-sales_order')).toContainText('置顶')
  await closeCenter(page)

  // 切换到多角色账号（只清登录态，保留本地偏好）：看不到 grant 账号的常用/最近（localStorage 按 user_id 隔离）
  await loginAs(page, ACCOUNTS.multi, { keepPrefs: true })
  await openCenter(page)
  await expect(dialog(page).getByTestId('creation-action-inbound')).toBeVisible()
  await expect(dialog(page).locator('.creation-group-title', { hasText: '常用与最近' })).toHaveCount(0)
  // 多角色账号置顶自己的入库动作，写入自己的偏好 key
  await dialog(page).getByTestId('creation-action-inbound').click()
  await dialog(page).getByTestId('creation-favorite-inbound').click()
  await closeCenter(page)
  const prefKeys = await page.evaluate(() => {
    const keys = []
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i)
      if (key && key.startsWith('erp.creationCenter.prefs.')) keys.push(key)
    }
    return keys.sort()
  })
  const multiId = await page.evaluate(() => JSON.parse(localStorage.getItem('erp_user')).id)
  const grantId = state.ids.grant
  expect(prefKeys).toContain(`erp.creationCenter.prefs.${multiId}`)
  expect(prefKeys).toContain(`erp.creationCenter.prefs.${grantId}`)
  const stored = await page.evaluate(
    ({ grantKey, multiKey }) => ({
      grant: JSON.parse(localStorage.getItem(grantKey) || '{}'),
      multi: JSON.parse(localStorage.getItem(multiKey) || '{}'),
    }),
    { grantKey: `erp.creationCenter.prefs.${grantId}`, multiKey: `erp.creationCenter.prefs.${multiId}` },
  )
  expect(stored.grant.favorites).toContain('sales_order')
  expect(stored.grant.favorites).not.toContain('inbound')
  expect(stored.multi.favorites).toEqual(['inbound'])
  expect(stored.multi.recent || []).not.toContain('sales_order')
})

test('普通员工隐藏入口；生产人员与财务：创建中心显示有权动作并打开各自真实新建表单', async ({ page }) => {
  // 普通员工：无 manage 权限，没有可创建动作
  await loginAs(page, ACCOUNTS.staff)
  const staffToken = await userToken(page, ACCOUNTS.staff.username)
  expect(await backendActions(page, staffToken)).toEqual([])
  await expect(page.locator('.topbar')).toBeVisible()
  await expect(trigger(page)).toHaveCount(0)
  // 直接调接口也是 403（后端权限未变）
  const staffCreate = await page.request.post('/api/inbounds', {
    headers: auth(staffToken),
    data: { supplier_id: 1, warehouse_id: 1, items: [{ product_id: 1, quantity: 1, unit_price: 1 }] },
  })
  expect(staffCreate.status()).toBe(403)
  await shot(page, 'creation-staff-hidden.png')

  // 生产人员：production:manage 的真实工单表单由 ?new=1 打开；没有导入通道，只显示手动
  await loginAs(page, ACCOUNTS.production)
  const prodToken = await userToken(page, ACCOUNTS.production.username)
  const prodActions = await backendActions(page, prodToken)
  expect(prodActions.map((item) => item.key)).toEqual(['production_order'])
  expect(prodActions[0].manual_allowed).toBe(true)
  expect(prodActions[0].manualRoute).toBe('/production')
  expect(prodActions[0].query).toEqual({ new: '1' })
  expect(prodActions[0].import_allowed).toBe(false)
  await openCenter(page)
  expect(await renderedActionKeys(page)).toEqual(['production_order'])
  await dialog(page).getByTestId('creation-action-production_order').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建生产订单')
  await expect(dialog(page).getByTestId('creation-import-submit')).toHaveCount(0)
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()
  await expect(dialog(page).getByTestId('creation-import-reason')).toContainText('暂无智能文档导入通道')
  await trackHistory(page)
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/production-center\?tab=orders/, { timeout: 15_000 })
  const prodUrls = await navUrls(page)
  expect(prodUrls.some((url) => url.includes('production-center') && url.includes('tab=orders') && url.includes('new=1'))).toBeTruthy()
  const prodForm = page.getByRole('dialog', { name: '生产订单执行' })
  await expect(prodForm).toBeVisible({ timeout: 15_000 })
  await expect(prodForm.locator('[data-test="create-production"]')).toBeVisible()
  await expect(page).not.toHaveURL(/[?&]new=1/)
  await prodForm.getByRole('button', { name: '返回列表' }).click()
  await expect(prodForm).toBeHidden({ timeout: 10_000 })

  // 财务：发票登记 / 付款登记 / 收款登记 / 手工凭证 四个真实新建入口
  await loginAs(page, ACCOUNTS.finance)
  const finToken = await userToken(page, ACCOUNTS.finance.username)
  const finKeys = (await backendActions(page, finToken)).map((item) => item.key).sort()
  expect(finKeys).toEqual(['invoice', 'payable_payment', 'receivable_payment', 'voucher'])
  await openCenter(page)
  expect((await renderedActionKeys(page)).sort()).toEqual(['invoice', 'payable_payment', 'receivable_payment', 'voucher'])
  await dialog(page).getByTestId('creation-action-invoice').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建发票登记')
  await expect(dialog(page).getByTestId('creation-import-unavailable')).toBeDisabled()
  await trackHistory(page)
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/finance-center\?tab=invoices/, { timeout: 15_000 })
  const finUrls = await navUrls(page)
  expect(finUrls.some((url) => url.includes('finance-center') && url.includes('tab=invoices') && url.includes('new=1'))).toBeTruthy()
  const invoiceDialog = page.locator('.el-dialog:visible').filter({ hasText: '登记发票' })
  await expect(invoiceDialog).toBeVisible({ timeout: 15_000 })
  await page.keyboard.press('Escape')
  await expect(invoiceDialog).toBeHidden({ timeout: 10_000 })

  await openCenter(page)
  // 已有最近使用后其余动作折叠在“展开全部”后；用搜索直接找到付款登记
  await page.getByTestId('creation-center-search').fill('付款')
  await dialog(page).getByTestId('creation-action-payable_payment').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建付款登记')
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/finance-center\?tab=payables/, { timeout: 15_000 })
  const payDialog = page.locator('.el-dialog:visible').filter({ hasText: '登记付款' })
  await expect(payDialog).toBeVisible({ timeout: 15_000 })
  await page.keyboard.press('Escape')
  await expect(payDialog).toBeHidden({ timeout: 10_000 })

  // 收款登记：从创建中心直达应收与对账并打开登记收款弹窗（弹窗内独立选择客户）
  await openCenter(page)
  await page.getByTestId('creation-center-search').fill('收款')
  await dialog(page).getByTestId('creation-action-receivable_payment').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建收款登记')
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/finance-center\?tab=receivables/, { timeout: 15_000 })
  const recvDialog = page.locator('.el-dialog:visible').filter({ hasText: '登记收款' })
  await expect(recvDialog).toBeVisible({ timeout: 15_000 })
  const recvCustomer = recvDialog.getByTestId('receivable-pay-customer')
  await expect(recvCustomer).toBeVisible()
  // 弹窗打开后焦点自动进入客户选择框，Esc 关闭弹窗
  await expect(recvCustomer.locator('input').first()).toBeFocused({ timeout: 5_000 })
  await page.keyboard.press('Escape')
  await expect(recvDialog).toBeHidden({ timeout: 10_000 })

  await openCenter(page)
  await page.getByTestId('creation-center-search').fill('凭证')
  await dialog(page).getByTestId('creation-action-voucher').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toContainText('手动新建手工凭证')
  await dialog(page).getByTestId('creation-manual-submit').click()
  await expect(page).toHaveURL(/finance-center\?tab=ledger/, { timeout: 15_000 })
  const voucherForm = page.getByRole('dialog', { name: '手工记账凭证' })
  await expect(voucherForm).toBeVisible({ timeout: 15_000 })
  await expect(voucherForm.getByRole('button', { name: /保存/ }).first()).toBeVisible()
})

test('弹层/窄屏/明暗主题/键盘可用：admin 在深色与 390px 宽度下可打开、搜索、选择并用 Esc 关闭', async ({ page }) => {
  await loginAs(page, ADMIN)
  // 深色主题
  await page.getByTestId('theme-toggle').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await openCenter(page)
  await expect(dialog(page)).toBeVisible()
  // 键盘：焦点在搜索框，回车/输入不丢焦点，Escape 关闭弹层
  const search = page.getByTestId('creation-center-search')
  await expect(search).toBeFocused()
  await search.fill('入库')
  await expect(dialog(page).getByTestId('creation-action-inbound')).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(dialog(page)).toBeHidden({ timeout: 10_000 })

  // 再切回浅色 + 窄屏（390x844）：入口仍只有一个、图标化显示，弹层可操作
  await page.getByTestId('theme-toggle').click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(trigger(page)).toBeVisible()
  const box = await dialog(page).count() // 弹层当前关闭
  expect(box).toBeGreaterThanOrEqual(0)
  await trigger(page).click()
  await expect(dialog(page)).toBeVisible({ timeout: 10_000 })
  const dialogBox = await dialog(page).boundingBox()
  expect(dialogBox).not.toBeNull()
  expect(dialogBox.width).toBeLessThanOrEqual(390)
  await page.getByTestId('creation-center-search').fill('销售订单')
  await expect(dialog(page).getByTestId('creation-action-sales_order')).toBeVisible()
  await dialog(page).getByTestId('creation-action-sales_order').click()
  await expect(dialog(page).getByTestId('creation-manual-submit')).toBeVisible()
  await expect(dialog(page).getByTestId('creation-import-submit')).toBeVisible()
  await closeCenter(page)
})
