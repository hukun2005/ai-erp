import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// UI/UX 3.0 Batch 3-4：业务中心导航、有限标签缓存、工作台密度、看板密度。
// 全程真实后端（admin 演示账号）+ 真实构建产物，不使用接口 mock。

const ADMIN = { username: 'admin', password: 'admin123' }
const CHECKS_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/UIUX_3_0/checks')
const SNAP = (name) => resolve(CHECKS_DIR, name)

const PRODUCTION_PINNED = ['生产总览', 'AI 智能排程', '生产订单']
const PRODUCTION_GROUPS = {
  execution: { label: '生产执行', items: ['备料与领料', '生产超领', '损坏与退料'] },
  material: { label: '物料与 BOM', items: ['BOM 与工艺', 'MRP 与采购协同'] },
  resource: { label: '设备与人员', items: ['生产线管理', '设备维护', '交接班'] },
  insight: { label: '分析与追溯', items: ['批次追溯', '成本与利润', '异常中心', 'AI 生产知识', 'AI 学习与分析'] },
}
const PRODUCTION_ALL_LABELS = [
  '生产总览', 'AI 智能排程', '生产订单', '生产线管理', 'BOM 与工艺', '设备维护', '批次追溯', '交接班',
  '成本与利润', 'MRP 与采购协同', '备料与领料', '生产超领', '损坏与退料', '异常中心', 'AI 生产知识', 'AI 学习与分析',
]

const CENTER_TABS = [
  { path: '/sales-center', labels: ['销售报价', '销售订单', '销售出库', '退货管理'] },
  { path: '/purchase-center', labels: ['采购申请', '采购询价', '采购订单', '入库结算明细'] },
  { path: '/inventory-center', labels: ['库存总览', '库存明细', '库存预警', '批次追溯'] },
  { path: '/warehouse-center', labels: ['入库单', '库存调拨', '库存调整', '库存盘点', '仓库与库位'] },
  {
    path: '/finance-center',
    labels: ['财务分析', '应收与对账', '应付与付款', '对账总览', '发票管理', '发票三单匹配', '总账与报表', '税务报表', '银行对账'],
  },
  { path: '/ai-hub', labels: ['AI 经营分析', 'AI 助手', 'AI 自动工作', 'AI 模型中心', '风险预警', '自动化规则', '智能文档导入'] },
  { path: '/production-center', labels: ['生产订单', '生产协同'] },
  { path: '/bom-center', labels: ['BOM 清单', 'BOM 工作台'] },
  { path: '/partner-center', labels: ['客户管理', '供应商管理'] },
  {
    path: '/system-center',
    labels: ['用户管理', '角色权限', '数据范围', '审计日志', '系统配置', '自动化管理', '数据交换', '审批与信用', '备份与恢复', '初始化向导', '初始化与数据迁移'],
  },
]

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
  await expect(page.locator('.sidebar')).toBeVisible({ timeout: 20_000 })
}

const centerTabItems = (page) => page.locator('.center-tabs > .el-tabs__header .el-tabs__item')
const centerStage = (page) => page.locator('.center-tab-stage')
const productionStage = (page) => page.locator('.pc-tab-stage')

async function openProductionGroupItem(page, groupKey, label) {
  await page.locator(`[data-group-trigger="${groupKey}"]`).click()
  const menu = page.locator(`[data-group-menu="${groupKey}"]`)
  await expect(menu).toBeVisible()
  await menu.locator('.cgt-item').filter({ hasText: label }).click()
  await expect(menu).toBeHidden()
}

test.describe.serial('UI/UX 3.0 业务中心导航与密度（Batch 3-4）', () => {
  test('生产协同：16 个原标签按业务域分组可达，分组菜单键盘可操作，隐藏标签可加载且保留编辑状态', async ({ page }) => {
    test.setTimeout(240_000)
    mkdirSync(CHECKS_DIR, { recursive: true })
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    await page.goto('/#/production-center?tab=collab')
    await expect(centerTabItems(page)).toHaveText(['生产订单', '生产协同'])
    await expect(centerTabItems(page).filter({ hasText: '生产协同' })).toHaveClass(/is-active/)
    const grouped = page.locator('.cgt')
    await expect(grouped).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('production-cache-hint')).toContainText('按业务域分组')

    // 常用入口直接可见：生产总览 / AI 智能排程 / 生产订单
    await expect(page.locator('.cgt-pinned')).toHaveText(PRODUCTION_PINNED)
    await expect(productionStage(page)).toHaveAttribute('data-active-tab', 'overview')
    await expect(page.getByText('今日计划产量', { exact: true })).toBeVisible()

    // 分组存在，且每个原标签都能在分组菜单中找到（不丢标签、不改 name/label）
    const labelsInMenus = []
    for (const [key, group] of Object.entries(PRODUCTION_GROUPS)) {
      const trigger = page.locator(`[data-group-trigger="${key}"]`)
      await expect(trigger).toContainText(group.label)
      await expect(trigger).toHaveAttribute('aria-haspopup', 'menu')
      await expect(trigger).toHaveAttribute('aria-expanded', 'false')
      await expect(trigger).toHaveAttribute('aria-controls', `cgt-menu-${key}`)
      await trigger.click()
      await expect(trigger).toHaveAttribute('aria-expanded', 'true')
      const menu = page.locator(`[data-group-menu="${key}"]`)
      await expect(menu).toBeVisible()
      await expect(menu).toHaveAttribute('role', 'menu')
      await expect(menu.locator('.cgt-item')).toHaveText(group.items)
      labelsInMenus.push(...group.items)
      await page.keyboard.press('Escape')
      await expect(menu).toBeHidden()
    }
    const allLabels = [...PRODUCTION_PINNED, ...labelsInMenus]
    expect(allLabels).toHaveLength(16)
    expect(new Set(allLabels).size).toBe(16)
    expect(allLabels.sort()).toEqual([...PRODUCTION_ALL_LABELS].sort())

    await page.screenshot({ path: SNAP('centers-production-collab-1440.png'), fullPage: false })

    // 依次访问全部标签：分组标签经菜单打开，每个都渲染对应内容
    const inlineText = {
      overview: '今日计划产量',
      schedule: '未来 7 天产线时间轴',
      exceptions: '扫描异常',
      learning: '只基于已完工工单的真实结果',
    }
    for (const [key, group] of Object.entries(PRODUCTION_GROUPS)) {
      for (const label of group.items) {
        const trigger = page.locator(`[data-group-trigger="${key}"]`)
        const wasOpen = (await trigger.getAttribute('aria-expanded')) === 'true'
        if (wasOpen) await trigger.click()
        await openProductionGroupItem(page, key, label)
        const tabName = await page.locator(`[data-group-menu="${key}"] .cgt-item`).filter({ hasText: label }).getAttribute('data-tab-name')
        await expect(productionStage(page)).toHaveAttribute('data-active-tab', tabName)
        if (inlineText[tabName]) {
          await expect(page.getByText(inlineText[tabName], { exact: false }).first()).toBeVisible({ timeout: 20_000 })
        } else {
          await expect(productionStage(page).locator(`[data-center-tab="${tabName}"]`)).toBeVisible({ timeout: 20_000 })
        }
        // 当前活动分组保持高亮并显示当前子标签
        await expect(trigger).toHaveClass(/is-active/)
        await expect(trigger).toContainText(label)
        const cached = (await productionStage(page).getAttribute('data-cached-tabs')) || ''
        expect(cached.split(',').filter(Boolean).length).toBeLessThanOrEqual(5)
      }
    }

    await page.screenshot({ path: SNAP('centers-production-grouped-1440.png'), fullPage: false })

    // 生产协同内部也用有限 KeepAlive：切走再切回，真实筛选输入仍保留
    await page.locator('.cgt-pinned').filter({ hasText: '生产订单' }).click()
    await expect(productionStage(page)).toHaveAttribute('data-active-tab', 'orders')
    const ordersInput = page.locator('[data-center-tab="orders"] input[placeholder="工单号 / 产品"]')
    await expect(ordersInput).toBeVisible({ timeout: 20_000 })
    await ordersInput.fill('KEEP-PC-订单')
    await openProductionGroupItem(page, 'insight', '批次追溯')
    await expect(productionStage(page)).toHaveAttribute('data-active-tab', 'trace')
    await page.locator('.cgt-pinned').filter({ hasText: '生产订单' }).click()
    await expect(productionStage(page)).toHaveAttribute('data-active-tab', 'orders')
    await expect(page.locator('[data-center-tab="orders"] input[placeholder="工单号 / 产品"]')).toHaveValue('KEEP-PC-订单')
    const cachedAfterBack = ((await productionStage(page).getAttribute('data-cached-tabs')) || '').split(',').filter(Boolean)
    expect(cachedAfterBack.length).toBeLessThanOrEqual(5)
    expect(cachedAfterBack.slice(-2)).toEqual(['trace', 'orders'])
    await expect(page.getByTestId('production-cache-hint')).toContainText(`已缓存 ${cachedAfterBack.length}/5`)

    // 键盘：ArrowDown 打开并聚焦首项，ArrowUp/End 移动，Escape 关闭并还原焦点，Enter 选中
    const materialTrigger = page.locator('[data-group-trigger="material"]')
    await materialTrigger.focus()
    await page.keyboard.press('ArrowDown')
    const materialItems = page.locator('[data-group-menu="material"] .cgt-item')
    await expect(materialItems.first()).toBeFocused()
    await expect(materialTrigger).toHaveAttribute('aria-expanded', 'true')
    await page.keyboard.press('ArrowDown')
    await expect(materialItems.nth(1)).toBeFocused()
    await page.keyboard.press('Enter')
    await expect(productionStage(page)).toHaveAttribute('data-active-tab', 'mrp')
    await expect(materialItems.first()).toBeHidden()
    await expect(materialTrigger).toBeFocused()

    // 页面整体不横向溢出（分组导航换行而不是撑宽页面）
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1)

    // 窄窗口：分组菜单与原生标签都不导致整体横向滚动
    await page.setViewportSize({ width: 390, height: 844 })
    await materialTrigger.click()
    await expect(page.locator('[data-group-menu="material"]')).toBeVisible()
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(1)
    await page.keyboard.press('Escape')
    await page.setViewportSize({ width: 1440, height: 900 })
  })

  test('业务中心有限 KeepAlive：保留输入与滚动且不重复请求，LRU 最多 5 个并淘汰最早标签', async ({ page }) => {
    test.setTimeout(240_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    const orderListRequests = []
    page.on('request', (request) => {
      if (request.method() === 'GET' && request.url().includes('/api/sales-orders?')) orderListRequests.push(request.url())
    })

    await page.goto('/#/sales-center?tab=orders')
    const search = page.locator('[data-center-tab="orders"] input[placeholder="搜索订单号 / 客户"]')
    await expect(search).toBeVisible({ timeout: 20_000 })
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'orders')
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'orders')

    // 1) 真实可编辑筛选控件：输入不提交，切到「销售报价」再切回，值应保留
    await search.fill('KEEP-E2E-订单号')
    await expect(search).toHaveValue('KEEP-E2E-订单号')
    const requestsBeforeSwitch = orderListRequests.length
    await centerTabItems(page).filter({ hasText: '销售报价' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=quotes/)
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'quotes')
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'orders,quotes')
    await centerTabItems(page).filter({ hasText: '销售订单' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=orders/)
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'orders')
    await expect(page.locator('[data-center-tab="orders"] input[placeholder="搜索订单号 / 客户"]')).toHaveValue('KEEP-E2E-订单号')
    // 没有重新挂载：不会重新拉取订单列表，也不会重新拉取工作台待办计数
    await page.waitForTimeout(600)
    expect(orderListRequests.length, '切回复用 KeepAlive 实例，不应产生新的销售订单请求').toBe(requestsBeforeSwitch)
    // 工作台也保持原实例、仍在
    await expect(page.locator('.center-workbench')).toBeVisible()

    // 2) 滚动位置：外层 .content 是同一个滚动容器，切走再切回应恢复该标签保存的滚动位置
    const scrollTarget = await page.evaluate(() => {
      const main = document.querySelector('.content')
      if (!main) return 0
      const max = main.scrollHeight - main.clientHeight
      const target = Math.min(260, Math.max(0, max))
      main.scrollTop = target
      return main.scrollTop
    })
    expect(scrollTarget, '销售订单页应可滚动以验证滚动位置保留').toBeGreaterThan(0)
    // 点击标签前先让标签进入可点击区域，再记录实际应被保存的滚动位置（点击自动滚动不属于恢复偏差）
    const quoteTab = centerTabItems(page).filter({ hasText: '销售报价' })
    await quoteTab.scrollIntoViewIfNeeded()
    const savedScroll = await page.evaluate(() => document.querySelector('.content')?.scrollTop || 0)
    expect(savedScroll, '切换前应处于可保存的滚动位置').toBeGreaterThan(0)
    await quoteTab.click()
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'quotes')
    await centerTabItems(page).filter({ hasText: '销售订单' }).click()
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'orders')
    await expect(page.locator('[data-center-tab="orders"] input[placeholder="搜索订单号 / 客户"]')).toHaveValue('KEEP-E2E-订单号')
    await expect
      .poll(
        () => page.evaluate((target) => Math.abs((document.querySelector('.content')?.scrollTop || 0) - target), savedScroll),
        { message: '切回后应恢复该标签的滚动位置' },
      )
      .toBeLessThanOrEqual(2)

    // 3) LRU 上限 5：财务中心 9 个标签，访问 5 个其他标签后最早的 finance 被淘汰
    await page.goto('/#/finance-center?tab=finance')
    const financeSelect = page.locator('[data-center-tab="finance"] .page-header .el-select').first()
    await expect(financeSelect).toBeVisible({ timeout: 20_000 })
    await financeSelect.click()
    await page.getByRole('option', { name: '近 7 天', exact: true }).click()
    await expect(financeSelect).toContainText('近 7 天')
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'finance')

    const cacheOrder = []
    for (const label of ['应收与对账', '应付与付款', '对账总览', '发票管理', '发票三单匹配']) {
      await centerTabItems(page).filter({ hasText: label }).click()
      await expect(centerStage(page)).toHaveAttribute('data-active-tab', { '应收与对账': 'receivables', '应付与付款': 'payables', '对账总览': 'reconciliation', '发票管理': 'invoices', '发票三单匹配': 'three-way-match' }[label])
      await expect.poll(async () => (await centerStage(page).getAttribute('data-cached-tabs')) || '').not.toBe('')
      const cached = ((await centerStage(page).getAttribute('data-cached-tabs')) || '').split(',').filter(Boolean)
      cacheOrder.push(label)
      expect(cached.length, `缓存数量不得超过 5（访问 ${cacheOrder.join(' → ')} 后为 ${cached.join(',')}）`).toBeLessThanOrEqual(5)
    }
    // 访问 6 个不同标签后，最早访问的 finance 已被淘汰，缓存保留最近 5 个
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'receivables,payables,reconciliation,invoices,three-way-match')
    await expect(page.getByTestId('center-cache-hint')).toContainText('已缓存 5/5')

    // 被淘汰的 finance 重新进入时是全新实例：筛选回到默认「近 30 天」
    await centerTabItems(page).filter({ hasText: '财务分析' }).click()
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'finance')
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'payables,reconciliation,invoices,three-way-match,finance')
    await expect(page.locator('[data-center-tab="finance"] .page-header .el-select').first()).toContainText('近 30 天', { timeout: 20_000 })

    // 仍在 5 个上限内：切回最近访问过的「发票三单匹配」不需要重新进入 LRU 头部
    await centerTabItems(page).filter({ hasText: '发票三单匹配' }).click()
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'three-way-match')
    const cachedNow = ((await centerStage(page).getAttribute('data-cached-tabs')) || '').split(',').filter(Boolean)
    expect(cachedNow).toHaveLength(5)
    expect(cachedNow[cachedNow.length - 1]).toBe('three-way-match')

    await page.screenshot({ path: SNAP('centers-center-cache-finance-1440.png'), fullPage: false })
  })

  test('URL 直达与浏览器前进后退可用；权限收回时清理不可用标签缓存并归一地址', async ({ page }) => {
    await login(page)
    await page.goto('/#/sales-center?tab=orders')
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'orders', { timeout: 20_000 })
    await centerTabItems(page).filter({ hasText: '销售报价' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=quotes/)
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'quotes')
    // 页签切换是 replace，不新增历史记录；后退离开中心、前进回到替换后的最后一个 tab
    await page.goBack()
    await expect(page).not.toHaveURL(/sales-center\?tab=quotes/)
    await page.goForward()
    await expect(page).toHaveURL(/sales-center\?tab=quotes/)
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'quotes', { timeout: 20_000 })
    await expect(centerTabItems(page)).toHaveText(['销售报价', '销售订单', '销售出库', '退货管理'])

    // 切到一个非默认标签，然后通过真实用户级 deny 收回 return:view（PR99 最终有效权限链路）
    await centerTabItems(page).filter({ hasText: '退货管理' }).click()
    await expect(page).toHaveURL(/sales-center\?tab=returns/)
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'returns', { timeout: 20_000 })
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'orders,quotes,returns')
    const changed = await page.evaluate(async () => {
      const token = localStorage.getItem('erp_token')
      const headers = { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' }
      const me = await (await fetch('/api/auth/me', { headers })).json()
      const response = await fetch(`/api/access/users/${me.id}/grants`, {
        method: 'PUT',
        headers,
        body: JSON.stringify({
          grants: [{ permission: 'return:view', effect: 'deny', reason: 'UIUX3 E2E 临时收回' }],
        }),
      })
      if (response.ok) {
        window.dispatchEvent(new Event('erp:permissions-changed'))
        window.dispatchEvent(new Event('erp-perm-changed'))
      }
      return { ok: response.ok, id: me.id, status: response.status }
    })
    expect(changed.ok, `应能通过真实授权接口收回 return:view 权限（HTTP ${changed.status}）`).toBe(true)
    await expect(centerTabItems(page)).toHaveText(['销售报价', '销售订单', '销售出库'])
    await expect(centerTabItems(page).filter({ hasText: '退货管理' })).toHaveCount(0)
    // 11.0：销售中心默认主业务页签为「销售订单」，不可用标签归一后回到默认页签
    await expect(page).toHaveURL(/sales-center\?tab=orders/)
    await expect(centerStage(page)).toHaveAttribute('data-active-tab', 'orders')
    // 归一后「销售订单」成为最近使用标签，缓存顺序按 LRU 记录
    await expect(centerStage(page)).toHaveAttribute('data-cached-tabs', 'quotes,orders')
    await expect(centerStage(page).locator('[data-center-tab="returns"]')).toHaveCount(0)

    // 工作台待办也按新权限即时重算（仍在的销售待办保留，不再请求无权限入口）
    await expect(page.locator('.center-workbench')).toBeVisible()
    await expect(page.locator('.center-workbench .task-item')).toHaveCount(3)

    // 清理测试授权，避免遗留临时 deny。
    const cleaned = await page.evaluate(async (userId) => {
      const token = localStorage.getItem('erp_token')
      const response = await fetch(`/api/access/users/${userId}/grants`, {
        method: 'PUT',
        headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ grants: [] }),
      })
      return response.ok
    }, changed.id)
    expect(cleaned, '应清理 UIUX3 测试临时 deny').toBe(true)
  })

  test('CenterWorkbench：默认 3 项待办、展开/收起及偏好按用户持久化；折叠时不发起待办请求', async ({ page }) => {
    test.setTimeout(180_000)
    mkdirSync(CHECKS_DIR, { recursive: true })
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)
    const userId = await page.evaluate(() => JSON.parse(localStorage.getItem('erp_user') || '{}').id)
    expect(userId).toBeTruthy()
    const prefKey = `erp.uiux3.centerWorkbench.v1.${userId}.sales`
    const workbenchRequests = []
    page.on('request', (request) => {
      if (request.method() === 'GET' && request.url().includes('/api/sales-orders') && request.url().includes('page_size=1')) {
        workbenchRequests.push(request.url())
      }
    })

    await page.goto('/#/sales-center?tab=orders')
    const workbench = page.locator('.center-workbench')
    await expect(workbench).toBeVisible({ timeout: 20_000 })
    await expect(workbench).toHaveAttribute('data-collapsed', 'false')
    await expect(workbench).toHaveAttribute('data-task-total', '4')
    await expect(workbench).toHaveAttribute('data-visible-tasks', '3')
    await expect(workbench.locator('.task-item')).toHaveCount(3)
    await expect(workbench.locator('.task-item .task-label')).toHaveText(['待审核销售订单', '待出库销售订单', '待发货出库单'])
    await expect(workbench.locator('.task-count').first()).not.toHaveText('…', { timeout: 20_000 })
    // 工作台不占满首屏：首屏高度 900px 内仍能看到标签栏与页面主体
    const workbenchBox = await workbench.boundingBox()
    expect(workbenchBox.height).toBeLessThan(260)

    // 展开其余事项（配置顺序：第 4 项「待客户确认报价」）
    const toggleTasks = page.getByTestId('workbench-toggle-tasks')
    await expect(toggleTasks).toContainText('展开其余 1 项')
    await toggleTasks.click()
    await expect(workbench.locator('.task-item')).toHaveCount(4)
    await expect(workbench.locator('.task-item .task-label').nth(3)).toHaveText('待客户确认报价')
    await expect(toggleTasks).toContainText('收起其余事项')
    expect(JSON.parse(await page.evaluate((key) => localStorage.getItem(key), prefKey))).toMatchObject({ collapsed: false, expanded: true })

    // 收起整个工作台：仅保留紧凑摘要条
    await workbench.getByRole('button', { name: '收起工作台' }).click()
    await expect(workbench).toHaveAttribute('data-collapsed', 'true')
    await expect(workbench.locator('.task-item')).toHaveCount(0)
    await expect(workbench).toContainText('已收起')
    await expect(workbench.getByRole('button', { name: '展开工作台' })).toBeVisible()
    expect(JSON.parse(await page.evaluate((key) => localStorage.getItem(key), prefKey))).toEqual({ collapsed: true, expanded: true })
    await page.screenshot({ path: SNAP('centers-workbench-collapsed-1440.png'), fullPage: false })

    // 写入另一个用户的偏好，不能影响 admin 的偏好（按用户隔离）
    await page.evaluate(() => {
      localStorage.setItem('erp.uiux3.centerWorkbench.v1.999999.sales', JSON.stringify({ collapsed: false, expanded: false }))
    })

    // 刷新后：折叠偏好恢复；折叠状态下不发起工作台计数请求（page_size=1）
    workbenchRequests.length = 0
    await page.reload()
    await expect(workbench).toBeVisible({ timeout: 20_000 })
    await expect(workbench).toHaveAttribute('data-collapsed', 'true')
    await expect(workbench.locator('.task-item')).toHaveCount(0)
    await expect(workbench.getByRole('button', { name: '展开工作台' })).toBeVisible()
    await expect(page.locator('[data-center-tab="orders"]')).toBeVisible({ timeout: 20_000 })
    await page.waitForTimeout(800)
    expect(workbenchRequests, '折叠时不应请求工作台待办计数').toHaveLength(0)

    // 展开：折叠偏好解除，同时恢复「展开其余事项」状态并重新拉取真实待办
    await workbench.getByRole('button', { name: '展开工作台' }).click()
    await expect(workbench).toHaveAttribute('data-collapsed', 'false')
    await expect(workbench.locator('.task-item')).toHaveCount(4, { timeout: 20_000 })
    await expect(workbench.locator('.task-count').first()).not.toHaveText('…', { timeout: 20_000 })
    await expect.poll(() => workbenchRequests.length).toBeGreaterThan(0)
    await expect(page.getByTestId('workbench-toggle-tasks')).toContainText('收起其余事项')

    await page.getByTestId('workbench-toggle-tasks').click()
    await expect(workbench.locator('.task-item')).toHaveCount(3)
    expect(JSON.parse(await page.evaluate((key) => localStorage.getItem(key), prefKey))).toEqual({ collapsed: false, expanded: false })
    await expect(workbench.getByTestId('workbench-toggle-tasks')).toContainText('展开其余 1 项')
  })

  test('Dashboard / DecisionCenter：分区与真实/预测标识保留，长列表可收敛，各分辨率无整体横向滚动', async ({ page }) => {
    test.setTimeout(240_000)
    mkdirSync(CHECKS_DIR, { recursive: true })
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    await page.goto('/#/dashboard')
    await expect(page.getByRole('heading', { name: '经营看板', exact: true })).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('#dash-kpi-title')).toHaveText('核心经营指标')
    await expect(page.locator('#dash-trend-title')).toHaveText('销售趋势与今日待办')
    await expect(page.locator('#dash-finance-title')).toHaveText('利润与成本')
    await expect(page.locator('#dash-workflow-title')).toHaveText('业务链路')
    await expect(page.locator('#dash-insight-title')).toHaveText('经营洞察与结构')

    // KPI 去重：4 个核心指标；库存预警/待收货只在「今日待办」出现（点击仍可到明细）
    const statGrid = page.locator('.stat-grid')
    await expect(statGrid.locator('.metric-card')).toHaveCount(4)
    await expect(statGrid.locator('.metric-label')).toHaveText(['今日销售额', '本月销售额', '今日有效订单', '库存资金占用'])
    await expect(statGrid).not.toContainText('库存预警商品')
    await expect(page.locator('.todo-card')).toContainText('库存预警商品')
    await expect(page.locator('.todo-card')).toContainText('待收货采购单')
    await expect(page.locator('.todo-card .todo-item')).toHaveCount(4)
    await expect(page.locator('.todo-card .todo-item').filter({ hasText: '库存预警商品' })).toHaveAttribute('href', /\/inventory\?low=1/)

    // 真实/建议标识：核心指标与趋势标“真实数据”，AI 洞察明确“建议·非预测”
    await expect(page.locator('.dash-zone--kpi .data-tag--real')).toHaveText('真实数据')
    const aiCard = page.locator('.dash-zone .card').filter({ hasText: 'AI 经营洞察' }).first()
    await expect(aiCard).toContainText('AI 建议 · 非预测')
    await expect(aiCard).toContainText('AI 经营洞察')
    await expect(page.getByRole('heading', { name: '销售趋势', exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: '业务流程总览', exact: true })).toBeVisible()
    await expect(page.getByRole('heading', { name: '品类销售占比', exact: true })).toBeVisible()
    await expect(page.getByPlaceholder('搜索单据号、客户、物料或批次')).toBeVisible()
    await page.waitForTimeout(900)
    await page.screenshot({ path: SNAP('centers-dashboard-1440.png'), fullPage: true })

    await page.goto('/#/decision-center')
    await expect(page.getByRole('heading', { name: '经营驾驶舱', exact: true })).toBeVisible({ timeout: 30_000 })
    await expect(page.locator('#decision-kpi-title')).toHaveText('核心经营指标')
    await expect(page.locator('.kpis .metric-card')).toHaveCount(10)
    await expect(page.locator('.decision-zone .data-tag--real')).toHaveText('真实单据')
    await expect(page.locator('.kpis .metric-label')).toContainText(['销售额', '毛利', '现金余额', '经营异常'])

    // 预测区：明确标识 + A/B/C 分层仍可见（沿用原口径与情景切换）
    const forecast = page.locator('[data-zone="forecast"]')
    await expect(forecast.locator('.card-title')).toContainText('现金流预测')
    await expect(forecast.locator('.data-tag--forecast')).toContainText('预测')
    await expect(forecast.locator('.forecast-note')).toContainText('均为预测值')
    await expect(page.getByText('确定性资金', { exact: true })).toBeVisible()
    await expect(page.getByText('概率性资金', { exact: true })).toBeVisible()
    await expect(page.getByText('趋势预测', { exact: true }).first()).toBeVisible()
    await page.getByRole('button', { name: '保守', exact: true }).click()
    await expect(page.getByText('回款平均推迟 20%', { exact: false }).first()).toBeVisible()

    // 经营异常默认只露出前 3 项，其余可展开（数据未删除）
    const anomalyToggle = page.getByTestId('decision-anomaly-toggle')
    if (await anomalyToggle.count()) {
      const collapsedCount = await page.locator('.anomaly').count()
      expect(collapsedCount).toBe(3)
      await anomalyToggle.click()
      await expect(anomalyToggle).toContainText('收起')
      await expect.poll(() => page.locator('.anomaly').count()).toBeGreaterThan(3)
      await anomalyToggle.click()
      await expect(page.locator('.anomaly')).toHaveCount(3)
    }
    await page.waitForTimeout(800)
    await page.screenshot({ path: SNAP('centers-decision-1440.png'), fullPage: true })

    // 无整体横向滚动：桌面 / 小桌面 / 平板 / 手机
    for (const viewport of [{ width: 1440, height: 900 }, { width: 1280, height: 800 }, { width: 1024, height: 768 }, { width: 768, height: 900 }, { width: 390, height: 844 }]) {
      await page.setViewportSize(viewport)
      for (const path of ['/#/dashboard', '/#/decision-center']) {
        await page.goto(path)
        await expect(page.locator('.page-title').first()).toBeVisible({ timeout: 30_000 })
        await page.waitForTimeout(700)
        await expect
          .poll(() => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth), { message: `${viewport.width}px ${path} 整体横向溢出`, timeout: 15_000 })
          .toBeLessThanOrEqual(1)
      }
    }
    await page.setViewportSize({ width: 1440, height: 900 })
  })

  test('其他中心标签无丢失：9 个中心的原标签清单逐项保留，工作台/快速搜索/文档入口仍在', async ({ page }) => {
    test.setTimeout(240_000)
    await page.setViewportSize({ width: 1440, height: 900 })
    await login(page)

    for (const center of CENTER_TABS) {
      await page.goto(`/#${center.path}`)
      await expect(centerTabItems(page)).toHaveText(center.labels, { timeout: 30_000 })
      await expect(page.locator('.center-tabs')).toBeVisible()
      await expect(page.locator('.center-workbench')).toBeVisible({ timeout: 20_000 })
    }
    // 标签较多的中心展示有限缓存提示（不隐藏任何标签）
    await page.goto('/#/finance-center')
    await expect(centerTabItems(page)).toHaveCount(9)
    await expect(page.getByTestId('center-cache-hint')).toContainText('最近访问的 5 个标签')
    await page.goto('/#/ai-hub')
    await expect(centerTabItems(page)).toHaveCount(7)
    await expect(page.getByTestId('center-cache-hint')).toContainText('最近访问的 5 个标签')

    // 文档入口与快速搜索仍保留（由 MainLayout/业务中心头部提供）
    await page.goto('/#/inventory-center?tab=overview')
    await expect(page.getByPlaceholder('搜索单据号、客户、物料或批次')).toBeVisible({ timeout: 20_000 })
    await expect(page.getByTestId('global-doc-import-entry')).toBeVisible()
    await page.goto('/#/ai-hub?tab=document-import')
    await expect(page.locator('.center-tab-stage [data-center-tab="document-import"]')).toBeVisible({ timeout: 30_000 })

    // 中心内部标签的原有 role=tab 语义保留（Element Plus el-tabs 仍负责一级导航）
    await page.goto('/#/finance-center?tab=finance')
    await expect(page.getByRole('tab', { name: '财务分析' })).toBeVisible({ timeout: 20_000 })
  })
})
