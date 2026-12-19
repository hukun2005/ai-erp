import { expect, test } from '@playwright/test'
import { mkdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

// 真实 E2E：临时 SQLite + 演示数据（admin/wh01），全部业务数据通过真实 API 创建，不使用 mock。
const ADMIN = { username: 'admin', password: 'admin123' }
const WAREHOUSE = { username: 'wh01', password: '123456' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/BOM_DEEP_FIX')

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function api(request, token, method, path, data) {
  const response = await request.fetch(`/api${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}` },
    data,
  })
  const text = await response.text()
  if (!response.ok()) {
    throw new Error(`${method} ${path} -> ${response.status()} ${text.slice(0, 500)}`)
  }
  return text ? JSON.parse(text) : null
}

async function adminToken(request) {
  const response = await request.post('/api/auth/login', { data: ADMIN })
  expect(response.ok()).toBeTruthy()
  return (await response.json()).access_token
}

async function createApprovedBom(request, token, productId, name, items) {
  const bom = await api(request, token, 'POST', '/boms', {
    product_id: productId,
    name,
    version: 'V1.0',
    items,
  })
  await api(request, token, 'POST', `/boms/${bom.id}/audit`, { action: 'submit' })
  return api(request, token, 'POST', `/boms/${bom.id}/audit`, { action: 'approve' })
}

async function seedScenario(request, suffix = Date.now()) {
  const token = await adminToken(request)
  const warehouses = await api(request, token, 'GET', '/warehouses/options')
  expect(warehouses.length).toBeGreaterThan(0)
  const warehouse = warehouses[0]
  const raw1 = await api(request, token, 'POST', '/products/quick', {
    name: `BOM深修原料甲 ${suffix}`,
    spec: `DF-R1-${suffix}`,
    unit: '个',
    product_type: 'raw_material',
    cost_price: 12.5,
    sale_price: 20,
  })
  const raw2 = await api(request, token, 'POST', '/products/quick', {
    name: `BOM深修原料乙 ${suffix}`,
    spec: `DF-R2-${suffix}`,
    unit: '个',
    product_type: 'raw_material',
    cost_price: 5.5,
    sale_price: 9,
  })
  const semi = await api(request, token, 'POST', '/products/quick', {
    name: `BOM深修半成品 ${suffix}`,
    spec: `DF-SEMI-${suffix}`,
    unit: '件',
    product_type: 'finished_good',
    cost_price: 0,
    sale_price: 0,
  })
  const parent = await api(request, token, 'POST', '/products/quick', {
    name: `BOM深修成品 ${suffix}`,
    spec: `DF-FG-${suffix}`,
    unit: '台',
    product_type: 'finished_good',
    cost_price: 0,
    sale_price: 0,
  })
  const upstream = await api(request, token, 'POST', '/products/quick', {
    name: `BOM深修上层成品 ${suffix}`,
    spec: `DF-UP-${suffix}`,
    unit: '台',
    product_type: 'finished_good',
    cost_price: 0,
    sale_price: 0,
  })
  const childBom = await createApprovedBom(request, token, semi.id, `E2E 深修半成品 BOM ${suffix}`, [
    { product_id: raw1.id, quantity: 3, loss_rate: 0.1 },
  ])
  const parentBom = await createApprovedBom(request, token, parent.id, `E2E 深修成品 BOM ${suffix}`, [
    { product_id: semi.id, quantity: 2, loss_rate: 0.05 },
    { product_id: raw2.id, quantity: 1 },
  ])
  const upstreamBom = await createApprovedBom(request, token, upstream.id, `E2E 深修上层 BOM ${suffix}`, [
    { product_id: parent.id, quantity: 2 },
  ])
  await api(request, token, 'POST', '/inventory/adjust', {
    product_id: raw1.id,
    change_type: 'in',
    quantity: 10,
    warehouse_id: warehouse.id,
    reason: 'E2E BOM deepfix 库存',
  })
  const cost = await api(request, token, 'POST', `/boms/${parentBom.id}/cost`, {
    source: 'moving_average',
    persist: true,
  })
  expect(cost.cost_complete).toBe(true)

  const draft = await api(request, token, 'POST', '/production-orders', {
    product_id: parent.id,
    bom_id: parentBom.id,
    quantity: 5,
    warehouse_id: warehouse.id,
  })
  const toRelease = await api(request, token, 'POST', '/production-orders', {
    product_id: parent.id,
    bom_id: parentBom.id,
    quantity: 3,
    warehouse_id: warehouse.id,
  })
  const released = await api(request, token, 'POST', `/production-orders/${toRelease.id}/status`, {
    action: 'release',
  })
  const upstreamDraft = await api(request, token, 'POST', '/production-orders', {
    product_id: upstream.id,
    bom_id: upstreamBom.id,
    quantity: 2,
    warehouse_id: warehouse.id,
  })
  return {
    token,
    warehouse,
    raw1,
    raw2,
    semi,
    parent,
    upstream,
    childBom,
    parentBom,
    upstreamBom,
    draft,
    released,
    upstreamDraft,
  }
}

async function openProBomBom(page, bomNo) {
  await page.goto('/#/bom-center?tab=workspace')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('heading', { name: 'BOM 主从表与编辑工作台' })).toBeVisible({ timeout: 30_000 })
  const search = page.getByPlaceholder('BOM 编号 / 成品编码 / 名称 / 型号')
  await expect(search).toBeVisible({ timeout: 20_000 })
  await search.fill(bomNo)
  await page.getByRole('button', { name: '查询', exact: true }).click()
  const link = page.locator(`[data-testid="probom-select-${bomNo}"]`)
  await expect(link).toBeVisible({ timeout: 20_000 })
  await link.click()
  await expect(page.locator('.detail-head, .section-head').filter({ hasText: bomNo }).first()).toBeVisible({ timeout: 20_000 })
}

async function chooseSelect(page, testId, text) {
  const select = page.locator(`[data-testid="${testId}"]`)
  await expect(select).toBeVisible()
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

test('ProBom 多级 BOM 树表：真实层级、展开收起、搜索、导出 CSV 与物料详情', async ({ page, request }) => {
  test.setTimeout(150_000)
  mkdirSync(QA_DIR, { recursive: true })
  const scenario = await seedScenario(request)
  await login(page, ADMIN)
  await openProBomBom(page, scenario.parentBom.bom_no)

  await page.locator('[data-testid="probom-tree"]').click()
  const explorer = page.locator('[data-testid="bom-tree-explorer"]')
  await expect(explorer).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="bom-tree-summary"]')).toContainText(scenario.parent.sku, { timeout: 30_000 })
  await expect(explorer).not.toContainText('{"')
  await expect(page.locator('pre.json')).toHaveCount(0)
  // 业务表头齐全，不是 JSON / code
  for (const header of ['层级', 'SKU', '名称', '规格', '单位', '本层/单台用量', '累计用量', '损耗率', '库存', '可用库存', '物料状态', '子级状态']) {
    await expect(explorer.locator('.el-table__header')).toContainText(header)
  }
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.semi.sku}"]`)).toHaveText('L2')
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toHaveText('L3')
  await expect(page.locator(`[data-testid="bom-tree-cumulative-${scenario.raw1.sku}"]`)).toHaveText('6.93')
  await expect(page.locator(`[data-testid="bom-tree-stock-${scenario.raw1.sku}"]`)).toHaveText('10')

  // 计划数量改 4：累计 = 4 × 2 × 1.05 × 3 × 1.1 = 27.72
  const qtyInput = page.locator('[data-testid="bom-tree-qty"] input')
  await qtyInput.fill('4')
  await qtyInput.press('Enter')
  await qtyInput.blur()
  await expect(page.locator(`[data-testid="bom-tree-cumulative-${scenario.raw1.sku}"]`)).toHaveText('27.72', { timeout: 20_000 })

  // 单节点收起 / 展开
  await page.locator(`[data-testid="bom-tree-toggle-${scenario.semi.sku}"]`).click()
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toHaveCount(0)
  await page.locator(`[data-testid="bom-tree-toggle-${scenario.semi.sku}"]`).click()
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toBeVisible()

  // 全部收起 / 全部展开
  await page.locator('[data-testid="bom-tree-collapse-all"]').click()
  await expect(page.locator('[data-testid="bom-tree-table"] .el-table__row')).toHaveCount(1)
  await page.locator('[data-testid="bom-tree-expand-all"]').click()
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toBeVisible()
  await expect(page.locator('[data-testid="bom-tree-table"] .el-table__row')).toHaveCount(4)

  // 按 SKU 搜索：命中节点 + 其路径
  const searchInput = page.locator('input[data-testid="bom-tree-search"], [data-testid="bom-tree-search"] input').first()
  await searchInput.fill(scenario.raw1.sku)
  await expect(page.locator('[data-testid="bom-tree-search-summary"]')).toContainText('匹配 1 个节点')
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toBeVisible()
  await expect(page.locator('[data-testid="bom-tree-table"] .el-table__row')).toHaveCount(3)
  await searchInput.fill('')
  await expect(page.locator('[data-testid="bom-tree-table"] .el-table__row')).toHaveCount(4)

  // 导出真实 CSV 文件
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('[data-testid="bom-tree-export"]').click(),
  ])
  expect(download.suggestedFilename()).toContain('BOM多级展开')
  const csvPath = await download.path()
  const csvText = readFileSync(csvPath, 'utf8')
  expect(csvText).toContain('层级,物料编码,物料名称')
  expect(csvText).toContain(scenario.raw1.sku)
  expect(csvText).toContain('27.72')
  expect(csvText).toContain('L3')

  await page.screenshot({ path: resolve(QA_DIR, '01-probom-tree.png') })

  // 点击物料 SKU 打开物料详情抽屉（复用 StockDetailPanel）
  await page.locator(`[data-testid="bom-tree-sku-${scenario.raw1.sku}"]`).click()
  await expect(page.locator('[data-testid="bom-material-drawer"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="bom-material-title"]')).toContainText(scenario.raw1.sku, { timeout: 20_000 })
  await expect(page.locator('[data-testid="bom-material-title"]')).toContainText(scenario.raw1.name)
  await page.screenshot({ path: resolve(QA_DIR, '02-probom-material-drawer.png') })
  await page.keyboard.press('Escape')
  await expect(page.locator('[data-testid="bom-material-drawer"]')).toBeHidden()
  await page.keyboard.press('Escape')
  await expect(explorer).toBeHidden()
})

test('ProBom 影响分析：五类统计卡、工单阶段筛选、物料→BOM→成品→工单下钻与导出', async ({ page, request }) => {
  test.setTimeout(180_000)
  mkdirSync(QA_DIR, { recursive: true })
  const scenario = await seedScenario(request)
  await login(page, ADMIN)
  await openProBomBom(page, scenario.parentBom.bom_no)

  await page.locator('[data-testid="probom-impact"]').click()
  const panel = page.locator('[data-testid="bom-impact-panel"]')
  await expect(panel).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="impact-card-base"]')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('pre.json')).toHaveCount(0)
  for (const card of ['impact-card-base', 'impact-card-upstream', 'impact-card-orders', 'impact-card-stock', 'impact-card-cost']) {
    await expect(page.locator(`[data-testid="${card}"]`)).toBeVisible()
  }
  await expect(page.locator('[data-testid="impact-card-base"]')).toContainText(scenario.parent.name)
  await expect(page.locator('[data-testid="impact-card-upstream"]')).toContainText('个上层成品')
  await expect(page.locator('[data-testid="impact-card-orders"]')).toContainText('张关联工单')
  await expect(page.locator('[data-testid="impact-card-stock"]')).toContainText('预计缺料')
  await expect(page.locator('[data-testid="impact-card-cost"]')).toBeVisible()
  // 成本已按真实价格完整计算：显示金额、来源与计算时间
  await expect(page.locator('[data-testid="impact-cost-material"]')).toContainText('¥', { timeout: 20_000 })
  await expect(page.locator('[data-testid="impact-card-cost"]')).toContainText('移动加权均价')
  await expect(page.locator('[data-testid="impact-card-cost"]')).toContainText('计算时间')

  // 工单按阶段分类：未开始（父成品草稿 + 上层草稿）、待领料（已下达未领料）
  await expect(page.locator('[data-testid="impact-stage-not_started"]')).toContainText('2')
  await expect(page.locator('[data-testid="impact-stage-waiting_issue"]')).toContainText('1')
  await expect(page.locator('[data-testid="impact-orders-filter-summary"]')).toContainText('共 3 张工单')

  // 上游产品与 BOM 展示
  await expect(page.locator('[data-testid="impact-upstream-table"]')).toContainText(scenario.upstreamBom.bom_no)
  await expect(page.locator('[data-testid="impact-upstream-table"]')).toContainText(scenario.upstream.sku)

  // 状态筛选：待领料
  await chooseSelect(page, 'impact-filter-stage', '待领料')
  await expect(page.locator('[data-testid="impact-orders-filter-summary"]')).toContainText('筛选后 1 / 共 3')
  await expect(page.locator('[data-testid="impact-orders-table"]')).toContainText(scenario.released.order_no)
  await page.locator('[data-testid="impact-filter-reset"]').click()
  await expect(page.locator('[data-testid="impact-orders-filter-summary"]')).toContainText('筛选后 3 / 共 3')

  // 点击上层行按产品筛选工单
  await page.locator('[data-testid="impact-upstream-table"] .el-table__row').first().locator('td').nth(1).click()
  await expect(page.locator('[data-testid="impact-orders-filter-summary"]')).toContainText('筛选后 1 / 共 3')
  await expect(page.locator('[data-testid="impact-orders-table"]')).toContainText(scenario.upstreamDraft.order_no)
  await page.locator('[data-testid="impact-filter-reset"]').click()

  await page.locator('[data-testid="impact-orders-section"]').scrollIntoViewIfNeeded()
  await page.screenshot({ path: resolve(QA_DIR, '04-probom-impact-orders.png') })
  await panel.evaluate((el) => el.closest('.el-overlay-dialog')?.scrollTo(0, 0))
  await page.screenshot({ path: resolve(QA_DIR, '03-probom-impact.png') })

  // 物料下钻：物料 → 受影响 BOM → 成品 → 工单
  await page.locator('[data-testid="impact-materials-section"]').scrollIntoViewIfNeeded()
  await expect(page.locator('[data-testid="impact-materials-table"]')).toContainText(scenario.raw2.sku)
  await page.locator(`[data-testid="impact-material-drill-${scenario.raw2.sku}"]`).click()
  await expect(page.locator('[data-testid="impact-material-focus"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="impact-material-focus"]')).toContainText(scenario.raw2.name)
  await expect(page.locator('[data-testid="impact-card-base"]')).toContainText(scenario.raw2.name, { timeout: 20_000 })
  await expect(page.locator('[data-testid="impact-upstream-table"]')).toContainText(scenario.parentBom.bom_no)
  await page.screenshot({ path: resolve(QA_DIR, '05-probom-impact-material-drill.png') })
  await page.locator('[data-testid="impact-clear-material"]').click()
  await expect(page.locator('[data-testid="impact-material-focus"]')).toHaveCount(0, { timeout: 20_000 })

  // 向上钻取受影响上层 BOM，再返回
  await page.locator('[data-testid="impact-upstream-section"]').scrollIntoViewIfNeeded()
  await page.locator(`[data-testid="impact-drill-bom-${scenario.upstreamBom.id}"]`).click()
  await expect(page.locator('[data-testid="impact-breadcrumb"]')).toContainText(scenario.upstreamBom.bom_no, { timeout: 20_000 })
  await expect(page.locator('[data-testid="impact-card-base"]')).toContainText(scenario.upstream.name, { timeout: 20_000 })
  await page.locator('[data-testid="impact-go-back"]').click()
  await expect(page.locator('[data-testid="impact-card-base"]')).toContainText(scenario.parent.name, { timeout: 20_000 })

  // 导出真实影响分析 CSV
  await panel.evaluate((el) => el.closest('.el-overlay-dialog')?.scrollTo(0, 0))
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.locator('[data-testid="impact-export"]').click(),
  ])
  expect(download.suggestedFilename()).toContain('BOM影响分析')
  const csvText = readFileSync(await download.path(), 'utf8')
  expect(csvText).toContain('A 物料基础')
  expect(csvText).toContain('B 受影响上层产品')
  expect(csvText).toContain('C 生产工单')
  expect(csvText).toContain('D 库存与采购影响')
  expect(csvText).toContain('E 成本影响')
  expect(csvText).toContain(scenario.parentBom.bom_no)
  expect(csvText).toContain(scenario.released.order_no)

  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()
})

test('经典 BOM 清单入口：树形展开与影响分析同样展示业务 UI', async ({ page, request }) => {
  test.setTimeout(150_000)
  mkdirSync(QA_DIR, { recursive: true })
  const scenario = await seedScenario(request)
  await login(page, ADMIN)
  await page.goto('/#/bom-center?tab=list')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.locator('[data-testid="bom-toggle-classic"]').click()
  const search = page.getByPlaceholder('搜索 BOM 编号 / 成品')
  await expect(search).toBeVisible({ timeout: 20_000 })
  await search.fill(scenario.parentBom.bom_no)
  await page.getByRole('button', { name: '查询', exact: true }).click()
  const row = page.locator('.el-table__row').filter({ hasText: scenario.parentBom.bom_no }).first()
  await expect(row).toBeVisible({ timeout: 20_000 })

  await row.getByRole('button', { name: '更多' }).click()
  await page.locator('.el-dropdown-menu__item').filter({ hasText: '树形展开' }).click()
  const explorer = page.locator('[data-testid="bom-tree-explorer"]')
  await expect(explorer).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="bom-tree-summary"]')).toContainText(scenario.parent.sku, { timeout: 30_000 })
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toBeVisible()
  await expect(page.locator('pre.json')).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, '06-bom-list-tree.png') })
  await page.keyboard.press('Escape')
  await expect(explorer).toBeHidden()

  await row.getByRole('button', { name: '更多' }).click()
  await page.locator('.el-dropdown-menu__item').filter({ hasText: '影响分析' }).click()
  const panel = page.locator('[data-testid="bom-impact-panel"]')
  await expect(panel).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="impact-card-base"]')).toBeVisible({ timeout: 30_000 })
  await expect(page.locator('[data-testid="impact-card-cost"]')).toBeVisible()
  await expect(page.locator('pre.json')).toHaveCount(0)
  await page.screenshot({ path: resolve(QA_DIR, '07-bom-list-impact.png') })
  await page.keyboard.press('Escape')
  await expect(panel).toBeHidden()
})

test('仓管员 wh01 登录后可在 BOM 工作台打开多级树表', async ({ page, request }) => {
  test.setTimeout(150_000)
  mkdirSync(QA_DIR, { recursive: true })
  const scenario = await seedScenario(request)
  await login(page, WAREHOUSE)
  await page.goto('/#/bom-center?tab=workspace')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.getByRole('heading', { name: 'BOM 主从表与编辑工作台' })).toBeVisible({ timeout: 30_000 })
  const search = page.getByPlaceholder('BOM 编号 / 成品编码 / 名称 / 型号')
  await expect(search).toBeVisible({ timeout: 20_000 })
  await search.fill(scenario.parentBom.bom_no)
  await page.getByRole('button', { name: '查询', exact: true }).click()
  const link = page.locator(`[data-testid="probom-select-${scenario.parentBom.bom_no}"]`)
  await expect(link).toBeVisible({ timeout: 20_000 })
  await link.click()
  await page.locator('[data-testid="probom-tree"]').click()
  const explorer = page.locator('[data-testid="bom-tree-explorer"]')
  await expect(explorer).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('[data-testid="bom-tree-summary"]')).toContainText(scenario.parent.sku, { timeout: 30_000 })
  await expect(page.locator(`[data-testid="bom-tree-level-${scenario.raw1.sku}"]`)).toBeVisible()
  await expect(explorer).not.toContainText('{"')
  await page.screenshot({ path: resolve(QA_DIR, '08-wh01-bom-tree.png') })
})
