import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const FINANCE = { username: 'fin01', password: '123456' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/UIUX_3_0/checks')
const VIEWPORTS = [
  { key: '1920x1080', width: 1920, height: 1080 },
  { key: '1440x900', width: 1440, height: 900 },
  { key: '1366x768', width: 1366, height: 768 },
  { key: '1280x800', width: 1280, height: 800 },
]

async function login(page, account = ADMIN) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function relogin(page, account) {
  await page.evaluate(() => localStorage.clear())
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await login(page, account)
}

async function apiRequest(page, method, path, body) {
  return page.evaluate(async ({ method, path, body }) => {
    const response = await fetch(`/api${path}`, {
      method,
      headers: {
        Authorization: `Bearer ${localStorage.getItem('erp_token')}`,
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    const text = await response.text()
    let data = null
    try {
      data = text ? JSON.parse(text) : null
    } catch {
      data = text
    }
    return { status: response.status, data }
  }, { method, path, body })
}
const apiGet = async (page, path) => {
  const result = await apiRequest(page, 'GET', path)
  if (result.status >= 400) throw new Error(`${result.status} GET ${path} ${JSON.stringify(result.data)}`)
  return result.data
}
const apiOk = async (page, method, path, body) => {
  const result = await apiRequest(page, method, path, body)
  if (result.status >= 400) throw new Error(`${result.status} ${method} ${path} ${JSON.stringify(result.data)}`)
  return result.data
}

async function createSalesOrder(page, { submit = false, remark = 'UIUX3 E2E' } = {}) {
  const customers = await apiGet(page, '/customers/all')
  const products = await apiGet(page, '/products?page_size=5&product_type=finished_good')
  const created = await apiOk(page, 'POST', '/sales-orders', {
    customer_id: customers[0].id,
    remark,
    discount_amount: 0,
    tax_rate: 0,
    items: [{ product_id: products.items[0].id, quantity: 2, unit_price: 10 }],
  })
  if (submit) {
    await apiOk(page, 'POST', `/sales-orders/${created.id}/status`, { action: 'submit', comment: 'UIUX3 生命周期' })
  }
  return { created, customers, products }
}

async function createPurchaseOrder(page, { submit = false, remark = 'UIUX3 E2E' } = {}) {
  const suppliers = await apiGet(page, '/suppliers/all')
  const products = await apiGet(page, '/products?page_size=5&product_type=raw_material')
  const created = await apiOk(page, 'POST', '/purchase-orders', {
    supplier_id: suppliers[0].id,
    remark,
    tax_rate: 0,
    items: [{ product_id: products.items[0].id, quantity: 2, unit_price: 10 }],
  })
  if (submit) {
    await apiOk(page, 'POST', `/purchase-orders/${created.id}/status`, { action: 'submit', comment: 'UIUX3 生命周期' })
  }
  return { created, suppliers, products }
}

async function openSalesList(page) {
  await page.goto('/#/sales-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.document-workspace')).toHaveCount(0)
  await expect(page.locator('[data-test="sales-toolbar"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.el-table').first()).toBeVisible()
}

async function openPurchaseList(page) {
  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.document-workspace')).toHaveCount(0)
  await expect(page.locator('[data-test="purchase-toolbar"]')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.el-table').first()).toBeVisible()
}

async function searchOrders(page, { placeholder, queryTestId, keyword, apiPath }) {
  const input = page.getByPlaceholder(placeholder).first()
  await input.fill(keyword)
  const filtered = page.waitForResponse(
    (response) => response.url().includes(apiPath) && response.url().includes(encodeURIComponent(keyword)) && response.ok(),
  )
  await page.locator(`[data-test="${queryTestId}"]`).click()
  await filtered
}

async function chooseFirstOption(page, select) {
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item:not(.is-disabled)`).first()
  await expect(option).toBeVisible()
  await option.click()
  await expect(option).toBeHidden()
}

async function clearSelect(page, select) {
  await select.hover()
  await select.locator('.el-select__clear').click()
}

async function clickVisibleDropdownItem(page, text) {
  const item = page.locator('.el-dropdown-menu__item:visible').filter({ hasText: text }).first()
  await expect(item).toBeVisible()
  await item.click()
}

const overflowDelta = (page) =>
  page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)

async function expectNoPageOverflow(page, label) {
  await expect
    .poll(() => overflowDelta(page), { message: `${label} 整体横向溢出`, timeout: 10_000 })
    .toBeLessThanOrEqual(1)
}

async function expectToolbarFits(page, selector, label) {
  const overflow = await page.locator(selector).first().evaluate((node) => node.scrollWidth - node.clientWidth)
  expect(overflow, `${label} 工具栏横向溢出`).toBeLessThanOrEqual(1)
}

test.describe.configure({ mode: 'serial' })

test('全局表格工具栏统一：销售/采购/ProTable 分组入口、渲染响应式与列设置筛选可用', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  mkdirSync(QA_DIR, { recursive: true })

  // ── 销售订单列表工具栏 ──
  await openSalesList(page)
  const salesToolbar = page.locator('[data-test="sales-toolbar"]')
  await expect(salesToolbar.getByPlaceholder('搜索订单号 / 客户')).toBeVisible()
  await expect(salesToolbar.getByRole('button', { name: '查询', exact: true })).toBeVisible()
  await expect(salesToolbar.getByRole('button', { name: /^高级筛选/ })).toBeVisible()
  await expect(salesToolbar.getByRole('button', { name: '刷新', exact: true })).toBeVisible()
  await expect(salesToolbar.getByRole('button', { name: '更多', exact: true })).toBeVisible()
  await expect(salesToolbar.locator('[data-test="sales-toolbar-advanced"]')).toHaveAttribute('aria-expanded', 'false')
  await expect(page.locator('[data-test="sales-advanced-filters"]')).toHaveCount(0)
  await salesToolbar.getByRole('button', { name: /^高级筛选/ }).click()
  const salesAdvanced = page.locator('[data-test="sales-advanced-filters"]')
  await expect(salesAdvanced).toBeVisible()
  await expect(salesAdvanced.getByPlaceholder('下单开始日')).toBeVisible()
  await expect(salesAdvanced.getByPlaceholder('金额下限')).toBeVisible()
  await expect(salesAdvanced.getByPlaceholder('金额上限')).toBeVisible()
  await salesToolbar.getByRole('button', { name: /^高级筛选/ }).click()
  await expect(salesAdvanced).toHaveCount(0)
  await salesToolbar.getByRole('button', { name: '更多', exact: true }).click()
  await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: '打印本页 PDF' })).toBeVisible()
  await page.keyboard.press('Escape')

  for (const viewport of VIEWPORTS) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await expectNoPageOverflow(page, `${viewport.key} 销售订单`)
    await expectToolbarFits(page, '[data-test="sales-toolbar"]', `${viewport.key} 销售订单`)
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.screenshot({ path: resolve(QA_DIR, 'sales-toolbar-1440.png'), fullPage: false })

  // ── 采购订单列表工具栏 ──
  await openPurchaseList(page)
  const purchaseToolbar = page.locator('[data-test="purchase-toolbar"]')
  await expect(purchaseToolbar.getByPlaceholder('搜索采购单号 / 供应商')).toBeVisible()
  await expect(purchaseToolbar.locator('.el-select').filter({ hasText: '全部状态' })).toBeVisible()
  await expect(purchaseToolbar.locator('.el-select').filter({ hasText: '全部供应商' })).toBeVisible()
  await expect(purchaseToolbar.getByRole('button', { name: '查询', exact: true })).toBeVisible()
  await expect(purchaseToolbar.getByRole('button', { name: /^高级筛选/ })).toBeVisible()
  await expect(purchaseToolbar.getByRole('button', { name: '刷新', exact: true })).toBeVisible()
  await expect(purchaseToolbar.getByRole('button', { name: '更多', exact: true })).toBeVisible()
  await purchaseToolbar.getByRole('button', { name: /^高级筛选/ }).click()
  const purchaseAdvanced = page.locator('[data-test="purchase-advanced-filters"]')
  await expect(purchaseAdvanced).toBeVisible()
  await expect(purchaseAdvanced.getByPlaceholder('下单开始日')).toBeVisible()
  await expect(purchaseAdvanced.getByPlaceholder('金额下限')).toBeVisible()
  await expect(purchaseAdvanced.getByPlaceholder('金额上限')).toBeVisible()
  await purchaseToolbar.getByRole('button', { name: /^高级筛选/ }).click()
  await expect(purchaseAdvanced).toHaveCount(0)
  await purchaseToolbar.getByRole('button', { name: '更多', exact: true }).click()
  await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: '打印本页 PDF' })).toBeVisible()
  await page.keyboard.press('Escape')
  for (const viewport of VIEWPORTS) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await expectNoPageOverflow(page, `${viewport.key} 采购订单`)
    await expectToolbarFits(page, '[data-test="purchase-toolbar"]', `${viewport.key} 采购订单`)
  }
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.screenshot({ path: resolve(QA_DIR, 'purchase-toolbar-1440.png'), fullPage: false })

  // ── ProTable：统一工具栏 + 列设置 + 高级筛选仍可用 ──
  await page.goto('/#/inventory-center?tab=detail')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('.pro-table')).toBeVisible({ timeout: 20_000 })
  const proToolbar = page.locator('[data-test="protable-toolbar"]')
  await expect(proToolbar).toBeVisible()
  await expect(proToolbar.getByRole('button', { name: /^高级筛选/ })).toBeVisible()
  await expect(proToolbar.getByRole('button', { name: '刷新', exact: true })).toBeVisible()
  const columnButton = proToolbar.getByRole('button', { name: /^列设置/ })
  await expect(columnButton).toBeVisible()
  await columnButton.click()
  const settingsDrawer = page.locator('.el-drawer').filter({ hasText: '列设置' }).last()
  await expect(settingsDrawer).toBeVisible()
  const columnRows = settingsDrawer.locator('.column-row')
  await expect(columnRows.first()).toBeVisible()
  const firstColumnLabel = (await columnRows.first().locator('.el-checkbox__label').innerText()).trim()
  expect(firstColumnLabel.length).toBeGreaterThan(0)
  await columnRows.first().locator('.el-checkbox').click()
  await settingsDrawer.locator('.el-drawer__close-btn').click()
  await expect(settingsDrawer).toBeHidden()
  await expect(page.locator('.pro-table .el-table__header-wrapper').first()).not.toContainText(firstColumnLabel)

  await proToolbar.getByRole('button', { name: /^高级筛选/ }).click()
  const filterPanel = page.locator('.filter-panel')
  await expect(filterPanel).toBeVisible()
  const statusField = filterPanel.locator('.filter-field').filter({ hasText: '库存状态' })
  await statusField.locator('.el-select').click()
  await page.getByRole('option', { name: '有库存', exact: true }).click()
  const applied = page.waitForResponse(
    (response) => response.url().includes('/api/pro-data/inventory-lines') && response.url().includes('stock_status=in_stock') && response.ok(),
  )
  await filterPanel.getByRole('button', { name: '应用筛选' }).click()
  await applied
  await expect(page.locator('.filter-panel')).toHaveCount(0)
  await expectNoPageOverflow(page, '1440 ProTable')
})

test('5000 行虚拟滚动网格：统一工具栏、选区摘要、查找定位、编辑撤销重做仍可用', async ({ page }) => {
  test.setTimeout(120_000)
  await page.goto('/e2e/fixtures/spreadsheet-benchmark.html')
  await page.waitForFunction(() => window.__spreadsheetBenchReady)
  const renderMs = await page.evaluate(() => window.__spreadsheetBench.render(5000))
  expect(renderMs).toBeGreaterThan(0)
  const metrics = await page.evaluate(() => window.__spreadsheetBench.metrics())
  expect(metrics.totalRows).toBe(5000)
  expect(metrics.domCells).toBeLessThan(1000)
  expect(metrics.domRows).toBeGreaterThan(5)
  expect(metrics.domRows).toBeLessThan(120)
  expect(metrics.spacerRows).toBeGreaterThanOrEqual(1)

  const toolbar = page.locator('[data-test="grid-toolbar"]')
  await expect(toolbar).toBeVisible()
  await expect(toolbar.locator('[data-test="grid-row-count"]')).toHaveText('共 5000 行')
  await expect(toolbar.locator('[data-test="grid-selection-info"]')).toContainText('已选 1 格')
  await expect(toolbar.locator('[data-test="grid-undo"]')).toBeDisabled()
  await expect(toolbar.locator('[data-test="grid-redo"]')).toBeDisabled()
  await expect(toolbar.locator('[data-test="grid-copy"]')).toBeEnabled()
  await expect(toolbar.getByPlaceholder('在表格中查找…')).toBeVisible()

  const cell = (row, column) => page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)
  await expect(cell(0, 'sku')).toHaveText('SKU-000001')
  await expect(cell(4999, 'sku')).toHaveCount(0)

  // 工具栏查找：从当前单元格顺序查找到最后一个真实模型行，虚拟窗口与活动单元格同步定位。
  await toolbar.getByPlaceholder('在表格中查找…').fill('SKU-005000')
  await toolbar.getByRole('button', { name: '查找', exact: true }).click()
  await expect(cell(4999, 'sku')).toBeVisible()
  await expect(cell(4999, 'sku')).toHaveText('SKU-005000')
  await expect(toolbar.locator('[data-test="grid-selection-info"]')).toContainText('已选 1 格')
  await expect(toolbar.locator('[data-test="grid-active-cell"]')).toContainText('第 5000 行')
  const bottomMetrics = await page.evaluate(() => window.__spreadsheetBench.metrics())
  expect(bottomMetrics.domCells).toBeLessThan(1000)
  expect(bottomMetrics.spacerRows).toBeGreaterThanOrEqual(1)

  // 回到首行并选中首格后批量粘贴 → 工具栏撤销 → 工具栏重做，首行真实模型值随之变化。
  await page.evaluate(() => {
    const scroller = document.querySelector('.spreadsheet-scroll')
    if (scroller) scroller.scrollTop = 0
  })
  await expect(cell(0, 'sku')).toBeVisible()
  await cell(0, 'sku').click()
  const paste = await page.evaluate(() => window.__spreadsheetBench.paste(3))
  expect(paste.changedRows).toBe(3)
  await expect(toolbar.locator('[data-test="grid-undo"]')).toBeEnabled()
  await toolbar.locator('[data-test="grid-undo"]').click()
  await expect(cell(0, 'sku')).toHaveText('SKU-000001')
  await expect(toolbar.locator('[data-test="grid-redo"]')).toBeEnabled()
  await toolbar.locator('[data-test="grid-redo"]').click()
  await expect(cell(0, 'sku')).toHaveText('SKU-P-1')
  await toolbar.locator('[data-test="grid-undo"]').click()
  await expect(cell(0, 'sku')).toHaveText('SKU-000001')

  // 底部真实行仍可编辑并写回原模型行。
  await page.evaluate(() => {
    const scroller = document.querySelector('.spreadsheet-scroll')
    if (scroller) scroller.scrollTop = scroller.scrollHeight
  })
  await expect(cell(4999, 'quantity')).toBeVisible()
  await cell(4999, 'quantity').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('777')
  await page.keyboard.press('Enter')
  await expect(cell(4999, 'quantity')).toHaveText('777')
  await expect(toolbar.locator('[data-test="grid-undo"]')).toBeEnabled()
})

test('录入工作空间：统一表格/文件工具栏、选区数量清晰、四分辨率不溢出、深色主题可读', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await openSalesList(page)
  await page
    .locator('.erp-page-header .header-actions-primary')
    .getByRole('button', { name: '新建销售订单' })
    .click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.spreadsheet-table tbody tr').first()).toBeVisible()

  const gridToolbar = page.locator('[data-test="grid-toolbar"]')
  await expect(gridToolbar).toBeVisible()
  await expect(gridToolbar.locator('[data-test="grid-row-count"]')).toHaveText('共 1 行')
  await expect(gridToolbar.locator('[data-test="grid-selection-info"]')).toContainText('已选 1 格')
  await expect(gridToolbar.getByPlaceholder('在表格中查找…')).toBeVisible()
  await expect(gridToolbar.locator('[data-test="grid-undo"]')).toBeDisabled()
  const io = page.locator('[data-test="spreadsheet-io-toolbar"]')
  await expect(io).toBeVisible()
  await expect(io.locator('[data-test="excel-import"]')).toBeVisible()
  await expect(io.locator('[data-test="excel-export"]')).toBeVisible()

  // 多单元格选区数量清晰。
  const cell = (row, column) => page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)
  await cell(0, 'quantity').click()
  await cell(0, 'unit_price').click({ modifiers: ['Shift'] })
  await expect(gridToolbar.locator('[data-test="grid-selection-info"]')).toContainText('已选 2 格（1 行 × 2 列）')

  for (const viewport of VIEWPORTS) {
    await page.setViewportSize({ width: viewport.width, height: viewport.height })
    await expectNoPageOverflow(page, `${viewport.key} 销售订单录入工作空间`)
    await expectToolbarFits(page, '[data-test="grid-toolbar"]', `${viewport.key} 电子表格`)
    await expectToolbarFits(page, '[data-test="spreadsheet-io-toolbar"]', `${viewport.key} 文件工具栏`)
  }
  await page.setViewportSize({ width: 1440, height: 900 })

  // 深色主题：网格边框/表头/正文/工具栏摘要保持可读（基于令牌切换，无需刷新）。
  await page.evaluate(() => {
    localStorage.setItem('erp.ui.theme', 'dark')
    document.documentElement.dataset.theme = 'dark'
  })
  const contrast = await page.evaluate(() => {
    const parse = (value) => {
      const match = String(value).match(/rgba?\(([^)]+)\)/)
      if (!match) return null
      return match[1].split(',').slice(0, 3).map((part) => Number(part.trim()))
    }
    const luminance = (rgb) => {
      if (!rgb) return null
      const channels = rgb.map((value) => {
        const normalized = value / 255
        return normalized <= 0.03928 ? normalized / 12.92 : ((normalized + 0.055) / 1.055) ** 2.4
      })
      return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    }
    const ratio = (foreground, background) => {
      const a = luminance(parse(foreground))
      const b = luminance(parse(background))
      if (a === null || b === null) return 0
      const light = Math.max(a, b)
      const dark = Math.min(a, b)
      return (light + 0.05) / (dark + 0.05)
    }
    const backgroundOf = (element) => {
      let node = element
      while (node) {
        const bg = getComputedStyle(node).backgroundColor
        if (bg && bg !== 'rgba(0, 0, 0, 0)' && bg !== 'transparent') return bg
        node = node.parentElement
      }
      return 'rgb(255, 255, 255)'
    }
    const measure = (selector) => {
      const element = document.querySelector(selector)
      if (!element) return null
      const style = getComputedStyle(element)
      const background = backgroundOf(element)
      return { color: style.color, background, ratio: ratio(style.color, background) }
    }
    const root = document.querySelector('.spreadsheet-root')
    const border = root ? getComputedStyle(root).borderTopColor : ''
    return {
      header: measure('.spreadsheet-table th'),
      cell: measure('.spreadsheet-cell'),
      info: measure('.spreadsheet-toolbar__info'),
      border: { value: border, luminance: luminance(parse(border)) },
    }
  })
  expect(contrast.header).not.toBeNull()
  expect(contrast.cell).not.toBeNull()
  expect(contrast.header.ratio).toBeGreaterThanOrEqual(4.5)
  expect(contrast.cell.ratio).toBeGreaterThanOrEqual(4.5)
  expect(contrast.info.ratio).toBeGreaterThanOrEqual(4.5)
  expect(contrast.border.luminance).toBeLessThan(0.4)
  await page.screenshot({ path: resolve(QA_DIR, 'workspace-dark-1440.png'), fullPage: false })
})

test('销售订单详情抽屉：生命周期来自真实详情/审批/审计，关闭后筛选与滚动保持', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { created } = await createSalesOrder(page, { submit: true, remark: 'UIUX3 生命周期销售' })
  const orderNo = created.order_no
  await openSalesList(page)
  await searchOrders(page, {
    placeholder: '搜索订单号 / 客户',
    queryTestId: 'sales-toolbar-query',
    keyword: orderNo,
    apiPath: '/api/sales-orders?',
  })
  const row = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
  await expect(row).toBeVisible()

  const detail = await apiGet(page, `/sales-orders/${created.id}`)
  const approvals = await apiGet(page, `/sales-orders/${created.id}/approvals`)
  const audit = await apiGet(page, `/audit-logs?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=100`)
  const auditCreate = (audit.items || []).find((item) => String(item.resource || '').includes(orderNo) && item.action === '创建销售订单')
  const auditStatus = (audit.items || []).find((item) => String(item.resource || '').includes(orderNo) && item.action === '销售订单状态变更')
  expect(approvals.length).toBeGreaterThan(0)
  expect(approvals[0].action).toBe('submit')
  const approvalActor = approvals[0].principal || approvals[0].operator

  await row.getByRole('button', { name: '详情', exact: true }).click()
  const drawer = page.locator('.el-drawer').filter({ hasText: '订单详情' }).last()
  await expect(drawer).toBeVisible()
  const lifecycle = drawer.locator('[data-test="sales-lifecycle"]')
  await expect(lifecycle).toBeVisible()
  await expect(lifecycle.locator('[data-test="lifecycle-current"]')).toContainText('当前状态')
  await expect(lifecycle.locator('[data-test="lifecycle-item"]').first()).toBeVisible({ timeout: 20_000 })

  // 真实创建记录（审计日志或详情字段）、审批记录与审批人必须出现在生命周期中。
  if (auditCreate) await expect(lifecycle).toContainText(auditCreate.action)
  else await expect(lifecycle).toContainText(detail.created_at ? '创建单据' : '单据日期（下单时间）')
  await expect(lifecycle).toContainText('提交审批')
  await expect(lifecycle).toContainText(String(approvalActor))
  await expect(lifecycle).toContainText(String(detail.created_by))
  if (auditStatus) await expect(lifecycle).toContainText(auditStatus.action)
  await expect(lifecycle).toContainText('审批记录')
  if ((audit.items || []).some((item) => String(item.resource || '').includes(orderNo))) {
    await expect(lifecycle).toContainText('审计日志')
  } else {
    await expect(lifecycle).toContainText('单据详情字段')
  }
  await page.screenshot({ path: resolve(QA_DIR, 'sales-detail-lifecycle-1440.png') })

  await drawer.getByRole('button', { name: '关闭', exact: true }).click()
  await expect(drawer).toBeHidden()
  // 关闭详情不重置筛选条件，列表仍是同一筛选结果。
  await expect(page.getByPlaceholder('搜索订单号 / 客户').first()).toHaveValue(orderNo)
  await expect(page.locator('.el-table__row').filter({ hasText: orderNo }).first()).toBeVisible()

  // 清除筛选后滚动页面，再打开/关闭详情，滚动位置恢复。
  const resetLoaded = page.waitForResponse(
    (response) => response.url().includes('/api/sales-orders?') && !response.url().includes(orderNo) && response.ok(),
  )
  await page.locator('[data-test="sales-toolbar-reset"]').click()
  await resetLoaded
  await expect(page.getByPlaceholder('搜索订单号 / 客户').first()).toHaveValue('')
  await expect(page.locator('.el-table__row').first()).toBeVisible()
  await expect(page.locator('.el-table__row').nth(3)).toBeVisible()
  await page.evaluate(() => {
    const content = document.querySelector('main.content')
    if (content) content.scrollTop = 260
  })
  await expect.poll(() => page.evaluate(() => document.querySelector('main.content')?.scrollTop || 0)).toBeGreaterThan(0)
  const secondRow = page.locator('.el-table__row').nth(1)
  await secondRow.scrollIntoViewIfNeeded()
  await secondRow.getByRole('button', { name: '详情', exact: true }).click()
  const secondDrawer = page.locator('.el-drawer').filter({ hasText: '订单详情' }).last()
  await expect(secondDrawer).toBeVisible()
  const scrollAtOpen = await page.evaluate(() => document.querySelector('main.content')?.scrollTop || 0)
  await secondDrawer.getByRole('button', { name: '关闭', exact: true }).click()
  await expect(secondDrawer).toBeHidden()
  if (scrollAtOpen > 0) {
    await expect
      .poll(async () => Math.abs(
        (await page.evaluate(() => document.querySelector('main.content')?.scrollTop || 0)) - scrollAtOpen,
      ))
      .toBeLessThanOrEqual(2)
  }
})

test('采购订单详情抽屉与生命周期：真实详情字段/审批/审计文本、关闭后筛选保持', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { created } = await createPurchaseOrder(page, { submit: true, remark: 'UIUX3 生命周期采购' })
  const orderNo = created.order_no
  await openPurchaseList(page)
  await searchOrders(page, {
    placeholder: '搜索采购单号 / 供应商',
    queryTestId: 'purchase-toolbar-query',
    keyword: orderNo,
    apiPath: '/api/purchase-orders?',
  })
  const row = page.locator('.el-table__row').filter({ hasText: orderNo }).first()
  await expect(row).toBeVisible()

  const detail = await apiGet(page, `/purchase-orders/${created.id}`)
  const approvals = await apiGet(page, `/purchase-orders/${created.id}/approvals`)
  const audit = await apiGet(page, `/audit-logs?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=100`)
  const auditCreate = (audit.items || []).find((item) => String(item.resource || '').includes(orderNo) && item.action === '创建采购订单')
  expect(approvals.length).toBeGreaterThan(0)
  const approvalActor = approvals[0].principal || approvals[0].operator

  await row.getByRole('button', { name: '详情', exact: true }).click()
  const drawer = page.locator('.el-drawer').filter({ hasText: '采购单详情' }).last()
  await expect(drawer).toBeVisible()
  await expect(drawer).toContainText(String(detail.created_by))
  await expect(drawer).toContainText(String(detail.supplier_name))
  const lifecycle = drawer.locator('[data-test="purchase-lifecycle"]')
  await expect(lifecycle).toBeVisible()
  await expect(lifecycle.locator('[data-test="lifecycle-current"]')).toContainText('当前状态')
  await expect(lifecycle.locator('[data-test="lifecycle-item"]').first()).toBeVisible({ timeout: 20_000 })
  if (auditCreate) await expect(lifecycle).toContainText(auditCreate.action)
  else await expect(lifecycle).toContainText(detail.created_at ? '创建单据' : '单据日期（下单时间）')
  await expect(lifecycle).toContainText('提交审批')
  await expect(lifecycle).toContainText(String(approvalActor))
  await expect(lifecycle).toContainText(String(detail.created_by))
  await expect(lifecycle).toContainText('审批记录')
  if ((audit.items || []).some((item) => String(item.resource || '').includes(orderNo))) {
    await expect(lifecycle).toContainText('审计日志')
  } else {
    await expect(lifecycle).toContainText('单据详情字段')
  }
  await page.screenshot({ path: resolve(QA_DIR, 'purchase-detail-lifecycle-1440.png') })

  await drawer.getByRole('button', { name: '关闭', exact: true }).click()
  await expect(drawer).toBeHidden()
  await expect(page.getByPlaceholder('搜索采购单号 / 供应商').first()).toHaveValue(orderNo)
  await expect(page.locator('.el-table__row').filter({ hasText: orderNo }).first()).toBeVisible()
})

test('行操作收敛：常用直接展示、低频进更多、危险操作仍确认、批量数量清晰、无权限不显示', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  const draftSales = await createSalesOrder(page, { remark: 'UIUX3 行操作销售草稿' })
  const draftPurchase = await createPurchaseOrder(page, { remark: 'UIUX3 行操作采购草稿' })

  // ── 销售订单：详情 + 主操作直接显示，低频在更多里；批量选中数量明确 ──
  await openSalesList(page)
  await searchOrders(page, {
    placeholder: '搜索订单号 / 客户',
    queryTestId: 'sales-toolbar-query',
    keyword: draftSales.created.order_no,
    apiPath: '/api/sales-orders?',
  })
  const salesRow = page.locator('.el-table__row').filter({ hasText: draftSales.created.order_no }).first()
  await expect(salesRow).toBeVisible()
  await expect(salesRow.getByRole('button', { name: '详情', exact: true })).toBeVisible()
  await expect(salesRow.getByRole('button', { name: '提交审批', exact: true })).toBeVisible()
  await expect(salesRow.getByRole('button', { name: '打印 Word 单据', exact: true })).toHaveCount(0)
  await salesRow.getByRole('button', { name: '更多', exact: true }).click()
  for (const label of ['编辑草稿', '复制为新订单', '取消订单', '删除订单', '打印 Word 单据', '打印送货单']) {
    await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: label })).toBeVisible()
  }
  await page.keyboard.press('Escape')

  // 勾选草稿订单 → 批量栏显示明确数量；取消选择后批量栏消失。
  await salesRow.locator('.el-checkbox').first().click()
  const batchBar = page.locator('[data-test="sales-batch-bar"]')
  await expect(batchBar).toBeVisible()
  await expect(batchBar).toContainText('已选 1 张草稿订单')
  await expect(batchBar.getByRole('button', { name: '批量提交审批' })).toBeVisible()
  await expect(batchBar.getByRole('button', { name: '批量删除' })).toBeVisible()
  await batchBar.getByRole('button', { name: '取消选择' }).click()
  await expect(batchBar).toBeHidden()

  // ── 采购草稿：详情/编辑/提交审批直接显示，低频在更多里，删除仍需确认 ──
  await openPurchaseList(page)
  await searchOrders(page, {
    placeholder: '搜索采购单号 / 供应商',
    queryTestId: 'purchase-toolbar-query',
    keyword: draftPurchase.created.order_no,
    apiPath: '/api/purchase-orders?',
  })
  const purchaseRow = page.locator('.el-table__row').filter({ hasText: draftPurchase.created.order_no }).first()
  await expect(purchaseRow).toBeVisible()
  await expect(purchaseRow.getByRole('button', { name: '详情', exact: true })).toBeVisible()
  await expect(purchaseRow.getByRole('button', { name: '编辑', exact: true })).toBeVisible()
  await expect(purchaseRow.getByRole('button', { name: '提交审批', exact: true })).toBeVisible()
  await expect(purchaseRow.getByRole('button', { name: '打印 Word', exact: true })).toHaveCount(0)
  await expect(purchaseRow.getByRole('button', { name: '到货进度', exact: true })).toHaveCount(0)
  await expect(purchaseRow.getByRole('button', { name: '删除', exact: true })).toHaveCount(0)
  await purchaseRow.locator('[data-test="purchase-row-more"]').click()
  for (const label of ['到货进度', '打印 Word', '取消采购单', '删除采购单']) {
    await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: label })).toBeVisible()
  }
  await clickVisibleDropdownItem(page, '删除采购单')
  const confirmBox = page.locator('.el-message-box').filter({ hasText: '删除确认' }).last()
  await expect(confirmBox).toBeVisible()
  await expect(confirmBox).toContainText(draftPurchase.created.order_no)
  await confirmBox.getByRole('button', { name: '取消' }).click()
  await expect(confirmBox).toBeHidden()
  await expect(purchaseRow).toBeVisible()

  // ── 无 purchase:manage 的财务账号：草稿行不显示编辑/提交审批/删除等管理动作 ──
  await relogin(page, FINANCE)
  await openPurchaseList(page)
  await searchOrders(page, {
    placeholder: '搜索采购单号 / 供应商',
    queryTestId: 'purchase-toolbar-query',
    keyword: draftPurchase.created.order_no,
    apiPath: '/api/purchase-orders?',
  })
  const financeRow = page.locator('.el-table__row').filter({ hasText: draftPurchase.created.order_no }).first()
  await expect(financeRow).toBeVisible()
  await expect(financeRow.getByRole('button', { name: '详情', exact: true })).toBeVisible()
  await expect(financeRow.getByRole('button', { name: '编辑', exact: true })).toHaveCount(0)
  await expect(financeRow.getByRole('button', { name: '提交审批', exact: true })).toHaveCount(0)
  await financeRow.locator('[data-test="purchase-row-more"]').click()
  await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: '打印 Word' })).toBeVisible()
  await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: '删除采购单' })).toHaveCount(0)
  await expect(page.locator('.el-dropdown-menu__item:visible').filter({ hasText: '取消采购单' })).toHaveCount(0)
})

test('销售订单复制表单：字段分组、必填/明细就近提示、失败保留输入、loading、离开未保存保护', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  const { created, customers } = await createSalesOrder(page, { remark: 'UIUX3 表单源单' })
  const sourceNo = created.order_no
  await openSalesList(page)
  await searchOrders(page, {
    placeholder: '搜索订单号 / 客户',
    queryTestId: 'sales-toolbar-query',
    keyword: sourceNo,
    apiPath: '/api/sales-orders?',
  })
  const row = page.locator('.el-table__row').filter({ hasText: sourceNo }).first()
  await row.getByRole('button', { name: '更多', exact: true }).click()
  await clickVisibleDropdownItem(page, '复制为新订单')

  const dialog = page.locator('.el-dialog').filter({ hasText: '新建销售订单' }).last()
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('.form-section-title').filter({ hasText: '基本信息' })).toBeVisible()
  await expect(dialog.locator('.items-title').filter({ hasText: '订单明细' })).toBeVisible()
  await expect(dialog.locator('.form-section-title').filter({ hasText: '备注与金额' })).toBeVisible()
  await expect(dialog).toContainText('带 * 为必填项')
  await page.screenshot({ path: resolve(QA_DIR, 'sales-copy-form-1440.png') })

  // 必填：清空客户后保存 → 错误紧邻字段显示，弹窗保持打开。
  const customerItem = dialog.locator('.el-form-item').filter({ hasText: '客户' }).first()
  const customerSelect = customerItem.locator('.el-select').first()
  await clearSelect(page, customerSelect)
  await dialog.locator('[data-test="sales-dialog-save"]').click()
  await expect(customerItem.locator('.el-form-item__error')).toContainText('请选择客户')
  await expect(dialog).toBeVisible()
  await chooseFirstOption(page, customerSelect)
  await expect(customerSelect).toContainText(customers[0].name)

  // 明细必填：清空商品 → 行下方就近提示，重新选择真实商品。
  const firstItemRow = dialog.locator('.item-grid-row').first()
  const productSelect = firstItemRow.locator('.el-select').first()
  await clearSelect(page, productSelect)
  await dialog.locator('[data-test="sales-dialog-save"]').click()
  const itemError = dialog.locator('[data-test="sales-item-error-0"]')
  await expect(itemError).toBeVisible()
  await expect(itemError).toContainText('第 1 行：请选择商品')
  await chooseFirstOption(page, productSelect)
  await expect(itemError).toHaveCount(0)

  const remarkInput = dialog.getByPlaceholder('选填，例如发货要求、交付说明')
  await remarkInput.fill('UIUX3 失败保留输入')

  // 第一次 POST 返回真实错误体（仅拦截注入失败），输入必须完整保留；第二次延迟放行观察 loading。
  let attempts = 0
  await page.route('**/api/sales-orders', async (route) => {
    if (route.request().method() !== 'POST') return route.continue()
    attempts += 1
    if (attempts === 1) {
      return route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'E2E 保存失败注入，请重试' }),
      })
    }
    if (attempts === 2) await new Promise((resolveDelay) => setTimeout(resolveDelay, 900))
    return route.continue()
  })

  await dialog.locator('[data-test="sales-dialog-save"]').click()
  const submitError = dialog.locator('[data-test="sales-submit-error"]')
  await expect(submitError).toBeVisible()
  await expect(submitError).toContainText('E2E 保存失败注入，请重试')
  await expect(dialog).toBeVisible()
  await expect(remarkInput).toHaveValue('UIUX3 失败保留输入')
  await expect(customerSelect).toContainText(customers[0].name)
  expect(await dialog.locator('.item-grid-row').count()).toBeGreaterThan(0)
  const productLabel = (await dialog.locator('.item-grid-row').first().locator('.el-select').first()
    .locator('.el-select__selected-item.el-select__placeholder').innerText()).trim()
  expect(productLabel.length).toBeGreaterThan(0)
  expect(productLabel).not.toBe('选择商品')

  const saved = page.waitForResponse(
    (response) => response.url().endsWith('/api/sales-orders') && response.request().method() === 'POST' && response.ok(),
  )
  await dialog.locator('[data-test="sales-dialog-save"]').click()
  await expect(dialog.locator('[data-test="sales-dialog-save"]')).toHaveClass(/is-loading/)
  const savedOrder = await (await saved).json()
  expect(savedOrder.status).toBe('draft')
  expect(savedOrder.remark).toBe('UIUX3 失败保留输入')
  await expect(dialog).toBeHidden({ timeout: 15_000 })
  await page.unroute('**/api/sales-orders')

  // 离开未保存保护：取消 → 继续编辑保留输入；beforeunload 被阻止；再次取消并放弃后关闭。
  await searchOrders(page, {
    placeholder: '搜索订单号 / 客户',
    queryTestId: 'sales-toolbar-query',
    keyword: sourceNo,
    apiPath: '/api/sales-orders?',
  })
  await row.getByRole('button', { name: '更多', exact: true }).click()
  await clickVisibleDropdownItem(page, '复制为新订单')
  const dialogAgain = page.locator('.el-dialog').filter({ hasText: '新建销售订单' }).last()
  await expect(dialogAgain).toBeVisible()
  const remarkAgain = dialogAgain.getByPlaceholder('选填，例如发货要求、交付说明')
  await remarkAgain.fill('UIUX3 未保存离开测试')
  await dialogAgain.getByRole('button', { name: '取消', exact: true }).click()
  const leaveBox = page.locator('.el-message-box').filter({ hasText: '离开确认' }).last()
  await expect(leaveBox).toBeVisible()
  await leaveBox.getByRole('button', { name: '继续编辑' }).click()
  await expect(leaveBox).toBeHidden()
  await expect(dialogAgain).toBeVisible()
  await expect(remarkAgain).toHaveValue('UIUX3 未保存离开测试')
  const unloadPrevented = await page.evaluate(() => {
    const event = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(event)
    return event.defaultPrevented
  })
  expect(unloadPrevented).toBe(true)
  await dialogAgain.getByRole('button', { name: '取消', exact: true }).click()
  const leaveBoxAgain = page.locator('.el-message-box').filter({ hasText: '离开确认' }).last()
  await expect(leaveBoxAgain).toBeVisible()
  await leaveBoxAgain.getByRole('button', { name: '放弃修改' }).click()
  await expect(leaveBoxAgain).toBeHidden()
  await expect(dialogAgain).toBeHidden()
})
