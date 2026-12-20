import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

/**
 * P0 权限感知标签 / 账号隔离（真实后端 + 真实前端 + fresh SQLite，无业务接口 mock）。
 *
 * 覆盖：
 * - admin / 销售 / 采购 / 仓库 / 生产 / 财务 / 多角色 登录后顶部页签与各业务中心内部标签；
 * - 切换账号后页签、最近访问、收藏、命令面板、首页常用入口不残留/不越权；
 * - 用户级 deny 撤销权限：顶部页签清理、当前页自动跳首个可访问页、内部标签自动切换、
 *   合法中心 KeepAlive 实例保留、被撤销页签缓存版本 bump（重新授权后是新实例）；
 * - 历史 sessionStorage 中的越权页签（及旧全局 erp.tabs）在恢复时被过滤；
 * - 后端成功返回空菜单时绝不回退本地全量菜单；菜单同步失败时不使用旧账号菜单。
 */
const HERE = fileURLToPath(new URL('.', import.meta.url))
const QA_DIR = resolve(HERE, '../../docs/qa/PERMISSION_AWARE_CREATION')

const ADMIN = { username: 'admin', password: 'admin123' }
const PASSWORD = '123456'
const ACCOUNTS = {
  sales: { username: 'tabs_sales', role: 'sales' },
  purchaser: { username: 'tabs_purchaser', role: 'purchaser' },
  warehouse: { username: 'tabs_warehouse', role: 'warehouse' },
  production: { username: 'tabs_production', role: 'production_staff' },
  finance: { username: 'tabs_finance', role: 'finance' },
  revoke: { username: 'tabs_revoke', role: 'warehouse' },
  multi: { username: 'tabs_multi', role: 'sales' },
}

const CENTER_TITLES = {
  '/sales-center': '销售中心',
  '/purchase-center': '采购中心',
  '/partner-center': '客户与供应商中心',
  '/inventory-center': '库存中心',
  '/warehouse-center': '仓储中心',
  '/bom-center': 'BOM 中心',
  '/production-center': '生产中心',
  '/finance-center': '财务中心',
  '/ai-hub': 'AI 智能中心',
  '/system-center': '系统管理中心',
}

const PRODUCTION_ALL = [
  '生产总览', 'AI 智能排程', '生产订单', '生产线管理', 'BOM 与工艺', '设备维护', '批次追溯',
  '交接班', '成本与利润', 'MRP 与采购协同', '备料与领料', '生产超领', '损坏与退料', '异常中心',
  'AI 生产知识', 'AI 学习与分析',
]
const PRODUCTION_VIEW_ONLY = [
  '生产总览', '生产订单', '批次追溯', '交接班', 'MRP 与采购协同', '异常中心', 'AI 生产知识', 'AI 学习与分析',
]

// 每个角色：可访问的中心 → 期望内部标签；forbidden 为后端菜单里不存在的中心。
const ROLE_CASES = [
  {
    key: 'admin',
    account: ADMIN,
    centers: {
      '/sales-center': ['销售报价', '销售订单', '销售出库', '退货管理'],
      '/purchase-center': ['采购申请', '采购询价', '采购订单', '入库结算明细'],
      '/partner-center': ['客户管理', '供应商管理'],
      '/inventory-center': ['库存总览', '库存明细', '库存预警', '批次追溯'],
      '/warehouse-center': ['入库单', '库存调拨', '库存调整', '库存盘点', '仓库与库位'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/finance-center': [
        '财务分析', '应收与对账', '应付与付款', '对账总览', '发票管理',
        '发票三单匹配', '总账与报表', '税务报表', '银行对账',
      ],
      '/ai-hub': ['AI 经营分析', 'AI 助手', 'AI 自动工作', 'AI 模型中心', '风险预警', '自动化规则', '智能文档导入'],
      '/system-center': ['用户管理', '角色权限', '数据范围', '审计日志', '系统配置', '自动化管理', '数据交换', '审批与信用', '备份与恢复', '初始化向导'],
    },
    productionTabs: PRODUCTION_ALL,
    forbidden: [],
  },
  {
    key: 'sales',
    account: ACCOUNTS.sales,
    centers: {
      '/sales-center': ['销售报价', '销售订单', '销售出库', '退货管理'],
      '/partner-center': ['客户管理'],
      '/warehouse-center': ['库存调拨'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/ai-hub': ['AI 经营分析', 'AI 助手', 'AI 自动工作', '风险预警', '智能文档导入'],
    },
    productionTabs: PRODUCTION_VIEW_ONLY,
    forbidden: ['/finance-center', '/system-center', '/inventory-center', '/purchase-center'],
  },
  {
    key: 'purchaser',
    account: ACCOUNTS.purchaser,
    centers: {
      '/sales-center': ['销售出库', '退货管理'],
      '/purchase-center': ['采购申请', '采购询价', '采购订单', '入库结算明细'],
      '/partner-center': ['供应商管理'],
      '/warehouse-center': ['入库单', '库存调拨'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/ai-hub': ['AI 经营分析', 'AI 助手', 'AI 自动工作', '风险预警', '智能文档导入'],
    },
    productionTabs: PRODUCTION_VIEW_ONLY,
    forbidden: ['/finance-center', '/system-center', '/inventory-center'],
  },
  {
    key: 'warehouse',
    account: ACCOUNTS.warehouse,
    centers: {
      '/sales-center': ['销售出库'],
      '/purchase-center': ['入库结算明细'],
      '/inventory-center': ['库存总览', '库存明细', '库存预警', '批次追溯'],
      '/warehouse-center': ['入库单', '库存调拨', '库存调整', '库存盘点'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/ai-hub': ['AI 助手', '风险预警', '智能文档导入'],
    },
    productionTabs: PRODUCTION_VIEW_ONLY,
    forbidden: ['/partner-center', '/finance-center', '/system-center'],
  },
  {
    key: 'production',
    account: ACCOUNTS.production,
    centers: {
      '/inventory-center': ['库存总览', '库存明细', '库存预警', '批次追溯'],
      '/warehouse-center': ['库存调整'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/ai-hub': ['风险预警', '智能文档导入'],
    },
    productionTabs: PRODUCTION_ALL.filter((label) => label !== 'AI 智能排程'),
    forbidden: ['/sales-center', '/purchase-center', '/partner-center', '/finance-center', '/system-center'],
  },
  {
    key: 'finance',
    account: ACCOUNTS.finance,
    centers: {
      '/sales-center': ['销售订单', '销售出库', '退货管理'],
      '/purchase-center': ['采购申请', '采购询价', '采购订单', '入库结算明细'],
      '/partner-center': ['客户管理', '供应商管理'],
      '/warehouse-center': ['入库单', '库存调拨'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/finance-center': [
        '财务分析', '应收与对账', '应付与付款', '对账总览', '发票管理',
        '发票三单匹配', '总账与报表', '税务报表', '银行对账',
      ],
      '/ai-hub': ['AI 经营分析', 'AI 助手', 'AI 自动工作', '风险预警', '智能文档导入'],
      '/system-center': ['数据交换'],
    },
    productionTabs: [
      '生产总览', '生产订单', 'BOM 与工艺', '批次追溯', '交接班', '成本与利润',
      'MRP 与采购协同', '生产超领', '异常中心', 'AI 生产知识', 'AI 学习与分析',
    ],
    forbidden: ['/inventory-center'],
  },
  {
    key: 'multi',
    account: ACCOUNTS.multi,
    centers: {
      '/sales-center': ['销售报价', '销售订单', '销售出库', '退货管理'],
      '/purchase-center': ['入库结算明细'],
      '/partner-center': ['客户管理'],
      '/inventory-center': ['库存总览', '库存明细', '库存预警', '批次追溯'],
      '/warehouse-center': ['入库单', '库存调拨', '库存调整', '库存盘点'],
      '/bom-center': ['BOM 清单', 'BOM 工作台'],
      '/production-center': ['生产订单', '生产协同'],
      '/ai-hub': ['AI 经营分析', 'AI 助手', 'AI 自动工作', '风险预警', '智能文档导入'],
    },
    productionTabs: PRODUCTION_VIEW_ONLY,
    forbidden: ['/finance-center', '/system-center'],
  },
]

const adminState = { token: '', ids: {}, adminId: null }

test.describe.configure({ mode: 'serial' })

test.beforeAll(async ({ request }) => {
  mkdirSync(QA_DIR, { recursive: true })
  const login = await request.post('/api/auth/login', { data: ADMIN })
  expect(login.ok(), await login.text()).toBeTruthy()
  adminState.token = (await login.json()).access_token
  const headers = { Authorization: `Bearer ${adminState.token}` }
  adminState.adminId = (await (await request.get('/api/auth/me', { headers })).json()).id

  // 清理上一次异常中断残留的同名测试账号
  const existing = await request.get('/api/users', { params: { keyword: 'tabs_', page_size: 100 }, headers })
  if (existing.ok()) {
    for (const row of (await existing.json()).items || []) {
      await request.put(`/api/access/users/${row.id}/grants`, { headers, data: { grants: [] } })
      await request.delete(`/api/users/${row.id}`, { headers })
    }
  }
  for (const [key, account] of Object.entries(ACCOUNTS)) {
    if (key === 'revoke') continue
    const created = await request.post('/api/users', {
      headers,
      data: { username: account.username, password: PASSWORD, full_name: `Tabs ${key}`, role: account.role },
    })
    expect(created.ok(), await created.text()).toBeTruthy()
    adminState.ids[account.username] = (await created.json()).id
  }
  // 多角色：主角色 sales + 附加 warehouse（权限/菜单取并集）
  const bound = await request.put(`/api/access/users/${adminState.ids[ACCOUNTS.multi.username]}/roles`, {
    headers,
    data: { role_keys: ['warehouse'] },
  })
  expect(bound.ok(), await bound.text()).toBeTruthy()

  // 撤销权限流程专用账号（独立，避免影响其他用例）
  const created = await request.post('/api/users', {
    headers,
    data: {
      username: ACCOUNTS.revoke.username,
      password: PASSWORD,
      full_name: 'Tabs Revoke',
      role: ACCOUNTS.revoke.role,
    },
  })
  expect(created.ok(), await created.text()).toBeTruthy()
  adminState.ids[ACCOUNTS.revoke.username] = (await created.json()).id
})

test.afterAll(async ({ request }) => {
  if (!adminState.token) return
  const headers = { Authorization: `Bearer ${adminState.token}` }
  for (const account of Object.values(ACCOUNTS)) {
    const id = adminState.ids[account.username]
    if (!id) continue
    await request.put(`/api/access/users/${id}/grants`, { headers, data: { grants: [] } })
    await request.delete(`/api/users/${id}`, { headers })
  }
})

function sorted(values) {
  return [...values].map((value) => String(value).trim()).filter(Boolean).sort()
}

async function waitToastsGone(page) {
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 8_000 })
}

async function uiLogin(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password || PASSWORD)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).not.toHaveURL(/login/, { timeout: 30_000 })
  await expect(page.locator('.sidebar')).toBeVisible({ timeout: 20_000 })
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

function outerTabLabels(page) {
  return page.locator('.center-tabs > .el-tabs__header .el-tabs__item').allTextContents()
}

function topTabTitles(page) {
  return page.locator('.page-tab .tab-title').allTextContents()
}

async function visitCenter(page, path, expectedLabels = null) {
  await page.goto(`/#${path}`)
  await expect(page.locator('.business-center')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('.center-tabs')).toBeVisible({ timeout: 30_000 })
  if (expectedLabels) {
    // KeepAlive + 路由过渡期间上一中心的 .business-center 会短暂仍在 DOM 中；
    // 必须轮询到本中心自己的内部标签（等待新实例真正接管），避免读到旧中心的标签。
    await expect
      .poll(async () => sorted(await outerTabLabels(page)), { timeout: 30_000 })
      .toEqual(sorted(expectedLabels))
  }
  return outerTabLabels(page)
}

async function productionInnerLabels(page) {
  await expect(page.locator('[data-testid="production-center"]')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('.cgt .cgt-pinned').first()).toBeVisible({ timeout: 20_000 })
  const pinned = await page.locator('.cgt .cgt-pinned').allTextContents()
  const items = await page.locator('.cgt .cgt-item .cgt-item-label').allTextContents()
  return [...pinned, ...items]
}

async function expectDeniedRedirect(page, path) {
  await waitToastsGone(page)
  await page.goto(`/#${path}`)
  const name = path.replace(/^\//, '')
  await expect(page).not.toHaveURL(new RegExp(name), { timeout: 15_000 })
  await expect(page.locator('.el-message').filter({ hasText: '无权访问' }).first()).toBeVisible({ timeout: 8_000 })
  await expect(page.locator('.page-tab.active')).toContainText('经营看板')
}

test('P0-TABS-01 各角色顶部页签 + 业务中心内部标签严格按最终有效权限过滤', async ({ browser }) => {
  test.setTimeout(600_000)
  for (const roleCase of ROLE_CASES) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
    const page = await context.newPage()
    const pageErrors = []
    const failedRequests = []
    page.on('pageerror', (error) => pageErrors.push(String(error)))
    page.on('response', (response) => {
      if (response.status() >= 400) failedRequests.push(`${response.status()} ${response.request().method()} ${response.url()}`)
    })

    await uiLogin(page, roleCase.account)

    // 登录后可访问中心的内部标签必须独立按权限过滤（不是中心可访问就全部展示）
    for (const [path, expectedLabels] of Object.entries(roleCase.centers)) {
      const labels = await visitCenter(page, path, expectedLabels)
      expect.soft(sorted(labels), `${roleCase.key} ${path} 内部标签`).toEqual(sorted(expectedLabels))
      if (path === '/production-center') {
        await page.locator('.center-tabs .el-tabs__item').filter({ hasText: '生产协同' }).click()
        // 等内部 tab 切换的 router.replace 真正完成（守卫会先同步菜单），避免与下一次 page.goto 竞争
        await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('生产协同')
        await expect(page).toHaveURL(/production-center\?tab=collab/, { timeout: 15_000 })
        const inner = await productionInnerLabels(page)
        expect.soft(sorted(inner), `${roleCase.key} 生产中心内部标签`).toEqual(sorted(roleCase.productionTabs))
      }
    }

    // 顶部已打开页签 == 经营看板 + 访问过的可访问中心；没有越权页签
    const expectedTop = ['经营看板', ...Object.keys(roleCase.centers).map((path) => CENTER_TITLES[path])]
    await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(expectedTop)

    // sessionStorage 页签 key 含稳定 user_id，且不含旧全局 erp.tabs
    const uid = roleCase.key === 'admin' ? adminState.adminId : adminState.ids[roleCase.account.username]
    const storage = await page.evaluate(() => {
      const keys = Object.keys(sessionStorage).filter((key) => key.startsWith('erp.tabs'))
      const items = {}
      for (const key of keys) items[key] = sessionStorage.getItem(key)
      return { keys, items }
    })
    expect(storage.keys).toContain(`erp.tabs.${uid}`)
    expect(storage.keys).not.toContain('erp.tabs')
    const storedTabs = JSON.parse(storage.items[`erp.tabs.${uid}`] || '[]')
    expect(storedTabs.some((tab) => tab.path === '/dashboard')).toBe(true)

    await page.goto('/#/dashboard')
    await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 30_000 })
    await page.screenshot({ path: resolve(QA_DIR, `tags-${roleCase.key}-tabs-before-create.png`) })

    // 无权限中心：直达 URL 被守卫拦回首个可访问页（经营看板），并给出明确提示；不新增页签
    for (const path of roleCase.forbidden) {
      await expectDeniedRedirect(page, path)
      if (path === roleCase.forbidden[0]) {
        await page.screenshot({ path: resolve(QA_DIR, `tags-${roleCase.key}-no-permission.png`) })
      }
    }
    await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(expectedTop)

    // 403 来自部分页面内部的辅助数据加载（后端正确拒绝）；此处只断言没有其他未捕获脚本错误。
    const unexpectedErrors = pageErrors.filter((message) => !/status code 403/.test(message))
    expect(unexpectedErrors, `${roleCase.key} page errors; failed=${failedRequests.join(' | ')}`).toEqual([])
    await context.close()
  }
})

test('P0-TABS-02 切换账号不残留页签/菜单/最近访问/收藏/命令面板/首页入口；历史越权页签恢复时被过滤', async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()

  // 管理员先打开财务/系统等敏感中心并写入收藏
  await uiLogin(page, ADMIN)
  await visitCenter(page, '/sales-center', ['销售报价', '销售订单', '销售出库', '退货管理'])
  await visitCenter(page, '/production-center', ['生产订单', '生产协同'])
  await visitCenter(page, '/finance-center', [
    '财务分析', '应收与对账', '应付与付款', '对账总览', '发票管理',
    '发票三单匹配', '总账与报表', '税务报表', '银行对账',
  ])
  await visitCenter(page, '/system-center', ['用户管理', '角色权限', '数据范围', '审计日志', '系统配置', '自动化管理', '数据交换', '审批与信用', '备份与恢复', '初始化向导'])
  // 3.1：导航收藏/最近访问按 user_id 隔离存储（erp.nav.favorites.<userId>）
  await page.evaluate((uid) => {
    localStorage.setItem(
      `erp.nav.favorites.${uid}`,
      JSON.stringify(['finance-center', 'access-control', 'sales-center', 'inbox', 'dashboard']),
    )
  }, adminState.adminId)
  const adminTabsBefore = await topTabTitles(page)
  expect(adminTabsBefore).toEqual(['经营看板', '销售中心', '生产中心', '财务中心', '系统管理中心'])

  await uiLogout(page)
  await expect(page.locator('.page-tabs')).toHaveCount(0)

  // 切换为销售账号（同一浏览器上下文：sessionStorage 中仍有管理员页签，最近访问/收藏也是同一 localStorage）
  await uiLogin(page, ACCOUNTS.sales)

  // 1) 内存/存储页签无残留：销售账号首屏只有经营看板
  await expect.poll(() => topTabTitles(page), { timeout: 10_000 }).toEqual(['经营看板'])
  const storageAfterSwitch = await page.evaluate(() => {
    const out = {}
    for (const key of Object.keys(sessionStorage).filter((k) => k.startsWith('erp.tabs.'))) {
      out[key] = JSON.parse(sessionStorage.getItem(key) || '[]')
    }
    return out
  })
  expect(storageAfterSwitch[`erp.tabs.${adminState.adminId}`].length).toBeGreaterThanOrEqual(4)
  const salesId = adminState.ids[ACCOUNTS.sales.username]
  expect(storageAfterSwitch[`erp.tabs.${salesId}`].map((tab) => tab.path)).toEqual(['/dashboard'])

  // 2) 侧栏菜单 + 收藏 + 最近访问：无财务/系统管理越权入口；管理员收藏不泄漏到销售账号
  const sidenav = page.locator('.sidenav')
  await expect(sidenav.locator('[data-page="finance-center"]')).toHaveCount(0)
  await expect(sidenav.locator('[data-page="access-control"]')).toHaveCount(0)
  await expect(sidenav.locator('.nav-favorite')).toHaveCount(0)
  const navKeysAfterSwitch = await page.evaluate((uid) => {
    const adminFavorites = JSON.parse(localStorage.getItem(`erp.nav.favorites.${uid}`) || '[]')
    const salesKeys = Object.keys(localStorage).filter((key) => key.startsWith('erp.nav.'))
    return { adminFavorites, salesKeys }
  }, adminState.adminId)
  expect(navKeysAfterSwitch.adminFavorites).toContain('finance-center')
  expect(navKeysAfterSwitch.salesKeys.some((key) => key.startsWith(`erp.nav.favorites.${salesId}`))).toBe(false)
  const recentPages = await sidenav.locator('.nav-recent:not(.nav-favorite) [data-page]').evaluateAll((nodes) => nodes.map((n) => n.getAttribute('data-page')))
  expect(recentPages).not.toContain('finance-center')
  expect(recentPages).not.toContain('access-control')
  expect(recentPages).not.toContain('system-center')
  expect(recentPages).not.toContain('sales-center')
  expect(recentPages).not.toContain('production-center')
  await page.screenshot({ path: resolve(QA_DIR, 'tags-switch-sales-no-residue.png') })

  // 3) 全局命令面板：无越权菜单/快捷操作；远程搜索不出现敏感入口
  await page.getByTestId('topbar-search').click()
  const palette = page.locator('.cmd-panel')
  await expect(palette).toBeVisible()
  const initialPaletteText = await palette.innerText()
  expect(initialPaletteText).not.toContain('财务中心')
  expect(initialPaletteText).not.toContain('系统管理中心')
  // 3.1：最近访问按 user_id 隔离，管理员最近访问的销售中心不再泄漏给销售账号
  expect(initialPaletteText).not.toContain('销售中心')
  const quickGroup = palette.locator('.cmd-group').filter({ hasText: '快捷操作' })
  await expect(quickGroup.locator('.cmd-item-title')).toHaveText(['新建销售订单', '新增客户'])
  await palette.locator('.cmd-input input').fill('财务')
  await page.waitForTimeout(600)
  await expect(palette.locator('.cmd-item-title').filter({ hasText: '财务中心' })).toHaveCount(0)
  await page.keyboard.press('Escape')
  await expect(palette).toBeHidden()

  // 4) 首页常用入口（经营看板 quick-bar）只展示有权限且菜单允许的操作
  await expect(page.locator('.quick-bar .quick-item')).toHaveText(['新建销售订单', '问 AI 一句'])
  await expect(page.locator('.quick-bar .quick-item').filter({ hasText: '新建采购订单' })).toHaveCount(0)
  await expect(page.locator('.quick-bar .quick-item').filter({ hasText: '登记入库' })).toHaveCount(0)
  await expect(page.getByTestId('topbar-ai')).toBeVisible()
  await expect(page.getByTestId('creation-center-trigger')).toBeVisible()

  // 5) 历史 sessionStorage 被写入越权页签 + 旧全局 erp.tabs：恢复后按最新权限过滤，不显示、不点击
  await page.evaluate((uid) => {
    const key = `erp.tabs.${uid}`
    const list = JSON.parse(sessionStorage.getItem(key) || '[]')
    list.push(
      { name: 'finance-center', path: '/finance-center?tab=finance', title: '财务中心', fixed: false },
      { name: 'system-center', path: '/system-center?tab=users', title: '系统管理中心', fixed: false },
    )
    sessionStorage.setItem(key, JSON.stringify(list))
    sessionStorage.setItem(
      'erp.tabs',
      JSON.stringify([{ name: 'finance-center', path: '/finance-center?tab=finance', title: '财务中心', fixed: false }]),
    )
  }, salesId)
  await page.reload()
  await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 30_000 })
  await waitToastsGone(page)
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板'])
  const filtered = await page.evaluate((uid) => JSON.parse(sessionStorage.getItem(`erp.tabs.${uid}`) || '[]'), salesId)
  expect(filtered.map((tab) => tab.path)).toEqual(['/dashboard'])
  // 旧全局 erp.tabs 页面名不会再出现在页面上
  await expect(page.locator('.page-tab').filter({ hasText: '财务中心' })).toHaveCount(0)

  // 6) 历史页签点击 / 直达 URL 不能绕过守卫
  await expectDeniedRedirect(page, '/finance-center')
  await page.screenshot({ path: resolve(QA_DIR, 'tags-history-tab-denied.png') })
  await context.close()
})

test('P0-TABS-03 撤销权限：已开页签清理/缓存版本 bump/当前页跳转/内部标签自动切换，合法页面缓存保留', async ({ browser, request }) => {
  test.setTimeout(240_000)
  const adminHeaders = { Authorization: `Bearer ${adminState.token}` }
  const userId = adminState.ids[ACCOUNTS.revoke.username]
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()

  await uiLogin(page, { username: ACCOUNTS.revoke.username, password: PASSWORD })
  const revokeId = userId

  // 先打开仓储中心「库存调整」并打上 DOM 标记（证明合法页面缓存不被权限变化误伤）
  await visitCenter(page, '/warehouse-center?tab=adjustments', ['入库单', '库存调拨', '库存调整', '库存盘点'])
  await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('库存调整')
  await page.evaluate(() => {
    document.querySelector('.business-center').__p0TabMarker = 'warehouse-keep'
  })

  // 再打开库存中心，并打上标记（之后 deny inventory:view 时会被移除）
  await visitCenter(page, '/inventory-center?tab=overview', ['库存总览', '库存明细', '库存预警', '批次追溯'])
  await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('库存总览')
  await page.evaluate(() => {
    document.querySelector('.business-center').__p0TabMarker = 'inventory-old'
  })
  expect(sorted(await topTabTitles(page))).toEqual(sorted(['经营看板', '仓储中心', '库存中心']))

  const storedBefore = await page.evaluate((uid) => JSON.parse(sessionStorage.getItem(`erp.tabs.${uid}`) || '[]'), revokeId)
  expect(storedBefore.map((tab) => tab.path)).toEqual(
    expect.arrayContaining(['/dashboard', '/warehouse-center?tab=adjustments', '/inventory-center?tab=overview']),
  )

  // 管理员 deny inventory:view（影响 inventory-center 菜单与仓储中心「库存调整」内部标签）
  let saved = await request.put(`/api/access/users/${userId}/grants`, {
    headers: adminHeaders,
    data: { grants: [{ permission: 'inventory:view', effect: 'deny', reason: 'P0 tabs E2E revoke' }] },
  })
  expect(saved.ok(), await saved.text()).toBeTruthy()

  // 模拟 403 / 定时刷新 / 焦点恢复：外壳立即拉取最终有效权限
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('erp-perm-changed')))
  await expect(page).not.toHaveURL(/inventory-center/, { timeout: 15_000 })
  await expect(page).toHaveURL(/dashboard/, { timeout: 15_000 })
  const deniedToast = page.locator('.el-message').filter({ hasText: '无权访问' }).first()
  await expect(deniedToast).toBeVisible({ timeout: 8_000 })
  await page.screenshot({ path: resolve(QA_DIR, 'tags-revoke-current-page-redirect.png') })
  await waitToastsGone(page)
  await expect(page.getByRole('heading', { name: '经营看板', exact: false }).first()).toBeVisible({ timeout: 30_000 })

  // 顶部页签：库存中心立即消失；合法页签（仓储中心）保留
  await expect.poll(() => topTabTitles(page), { timeout: 15_000 }).toEqual(['经营看板', '仓储中心'])
  const storedAfterDeny = await page.evaluate((uid) => JSON.parse(sessionStorage.getItem(`erp.tabs.${uid}`) || '[]'), revokeId)
  expect(storedAfterDeny.some((tab) => tab.path.startsWith('/inventory-center'))).toBe(false)
  expect(storedAfterDeny.some((tab) => tab.path.startsWith('/warehouse-center'))).toBe(true)

  // 仓储中心仍可访问，但「库存调整」内部标签随 inventory:view 撤销消失；当前（历史）标签自动切到首个可用标签
  await page.goto('/#/warehouse-center?tab=adjustments')
  await expect(page.locator('.business-center')).toBeVisible({ timeout: 30_000 })
  await expect.poll(async () => outerTabLabels(page), { timeout: 15_000 }).toEqual(['入库单', '库存调拨', '库存盘点'])
  await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('入库单')
  await expect(page).toHaveURL(/warehouse-center\?tab=inbounds/, { timeout: 15_000 })
  // 合法中心实例仍是同一个（筛选/草稿所在的 KeepAlive 实例没有被误清）
  expect(await page.evaluate(() => document.querySelector('.business-center')?.__p0TabMarker || null)).toBe('warehouse-keep')

  // 恢复授权：库存中心重新可访问；旧实例已因撤销时 bump 版本而失效（DOM 标记不存在）
  saved = await request.put(`/api/access/users/${userId}/grants`, { headers: adminHeaders, data: { grants: [] } })
  expect(saved.ok(), await saved.text()).toBeTruthy()
  await page.evaluate(() => window.dispatchEvent(new CustomEvent('erp-perm-changed')))
  await expect(page.locator('.sidenav [data-page="inventory-center"]').first()).toBeVisible({ timeout: 15_000 })
  await waitToastsGone(page)
  await page.goto('/#/inventory-center?tab=overview')
  await expect(page.locator('.business-center')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('.center-tabs .el-tabs__item.is-active')).toHaveText('库存总览')
  expect(await page.evaluate(() => document.querySelector('.business-center')?.__p0TabMarker || null)).toBeNull()
  await expect.poll(async () => (await topTabTitles(page)).includes('库存中心'), { timeout: 15_000 }).toBeTruthy()

  await context.close()
})

test('P0-TABS-04 后端成功空菜单不回退本地全量；菜单同步失败不使用旧账号菜单', async ({ browser }) => {
  test.setTimeout(180_000)

  // 4a) 新会话：/auth/menus 成功返回空菜单 → 外壳显示明确空状态，不渲染经营看板/导航/页签
  const emptyContext = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const emptyPage = await emptyContext.newPage()
  await emptyPage.route('**/api/auth/menus', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        menu: [],
        permissions: [],
        data_scope: 'all',
        perm_version: 77,
        next_expiry: null,
      }),
    }),
  )
  await emptyPage.goto('/#/login')
  await emptyPage.getByPlaceholder('用户名').fill(ADMIN.username)
  await emptyPage.getByPlaceholder('密码').fill(ADMIN.password)
  await emptyPage.getByRole('button', { name: '登 录' }).click()
  await expect(emptyPage.locator('[data-testid="no-accessible-pages"]')).toBeVisible({ timeout: 30_000 })
  await expect(emptyPage.locator('[data-testid="no-accessible-pages"]')).toContainText('当前账号没有可访问的业务页面')
  await expect(emptyPage.locator('[data-testid="nav-state-empty"]')).toBeVisible()
  await expect(emptyPage.locator('.page-tab')).toHaveCount(0)
  await expect(emptyPage.locator('.sidenav [data-page]')).toHaveCount(0)
  await expect(emptyPage.locator('.sidenav .nav-group')).toHaveCount(0)
  await expect(emptyPage.getByRole('heading', { name: '经营看板', exact: false })).toHaveCount(0)
  await expect(emptyPage.getByTestId('topbar-ai')).toHaveCount(0)
  await expect(emptyPage.getByTestId('global-doc-import-entry')).toHaveCount(0)
  await expect(emptyPage.getByTestId('creation-center-trigger')).toHaveCount(0)
  expect(await emptyPage.evaluate(() => JSON.parse(localStorage.getItem('erp_menu') || 'null'))).toEqual([])
  await emptyPage.screenshot({ path: resolve(QA_DIR, 'tags-empty-menu-no-fallback.png') })
  await emptyContext.close()

  // 4b) 网络异常 + 切换账号：管理员登出后，/auth/menus 持续 500 时登录销售账号
  //     登录响应自带销售账号菜单快照；外壳显示同账号快照 + 失败提示，绝不显示管理员菜单
  const staleContext = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const stalePage = await staleContext.newPage()
  await uiLogin(stalePage, ADMIN)
  await visitCenter(stalePage, '/finance-center', [
    '财务分析', '应收与对账', '应付与付款', '对账总览', '发票管理',
    '发票三单匹配', '总账与报表', '税务报表', '银行对账',
  ])
  await expect(stalePage.locator('.sidenav [data-page="finance-center"]').first()).toBeVisible()

  await uiLogout(stalePage)
  await stalePage.route('**/api/auth/menus', (route) =>
    route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'E2E menu sync unavailable' }) }),
  )
  await uiLogin(stalePage, ACCOUNTS.sales)
  await expect(stalePage.getByTestId('nav-stale-banner')).toBeVisible({ timeout: 15_000 })
  await expect(stalePage.locator('.sidenav [data-page="finance-center"]')).toHaveCount(0)
  // 销售管理分组默认折叠：存在即证明菜单已切到销售账号，不存在越权入口
  await expect(stalePage.locator('.sidenav [data-page="sales-center"]').first()).toBeAttached()
  await expect.poll(() => topTabTitles(stalePage), { timeout: 10_000 }).toEqual(['经营看板'])
  await stalePage.screenshot({ path: resolve(QA_DIR, 'tags-menu-sync-failed-sales.png') })

  // 刷新（缓存中的 erp_user 是销售账号快照）+ 菜单仍 500：仍不显示管理员菜单
  await stalePage.reload()
  await expect(stalePage.getByTestId('nav-stale-banner')).toBeVisible({ timeout: 30_000 })
  await expect(stalePage.locator('.sidenav [data-page="finance-center"]')).toHaveCount(0)
  await expect(stalePage.locator('.sidenav [data-page="system-center"]')).toHaveCount(0)
  await expect(stalePage.locator('.sidenav [data-page="sales-center"]').first()).toBeAttached()
  await staleContext.close()
})
