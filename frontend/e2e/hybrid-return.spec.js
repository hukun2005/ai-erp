import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const FINANCE = { username: 'fin01', password: '123456' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page, account, { fresh = true } = {}) {
  if (fresh) await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
}

async function relogin(page, account) {
  await page.evaluate(() => localStorage.clear())
  await page.goto('/#/login')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await login(page, account, { fresh: false })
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
    if (!response.ok) throw new Error(`${response.status} ${response.statusText} ${text}`)
    return text ? JSON.parse(text) : null
  }, { method, path, body })
}
const apiGet = (page, path) => apiRequest(page, 'GET', path)

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function chooseSelect(page, testId, text) {
  const select = page.locator(`[data-test="${testId}"]`)
  await expect(select).toBeVisible()
  await select.click()
  const popperId = await select.locator('input').first().getAttribute('aria-controls')
  expect(popperId).toBeTruthy()
  const option = page.locator(`#${popperId} .el-select-dropdown__item`).filter({ hasText: text }).first()
  await expect(option).toBeVisible()
  await option.click()
}

async function confirmMessageBox(page) {
  const box = page.locator('.el-message-box__btns')
  await expect(box).toBeVisible()
  await box.locator('.el-button--primary').click()
}

function qtyOf(rows, sku) {
  return rows.filter((item) => item.product_sku === sku).reduce((sum, item) => sum + Number(item.quantity || 0), 0)
}

test.describe.serial('混合式电子表格 — 退货真实闭环', () => {
  test('销售退货：按已发货可退数量网格录入、草稿不改库存、确认后回补库存与流水', async ({ page }) => {
    await login(page, ADMIN)
    const customers = await apiGet(page, '/customers/all')
    const products = await apiGet(page, '/products?keyword=SKU-1001&page=1&page_size=20')
    const product = products.items.find((item) => item.sku === 'SKU-1001')
    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const originalQty = qtyOf(beforeStock, 'SKU-1001')

    const order = await apiRequest(page, 'POST', '/sales-orders', {
      customer_id: customers[0].id,
      discount_amount: 0,
      tax_rate: 0,
      remark: 'E2E 销售退货源单',
      items: [{ product_id: product.id, quantity: 3, unit_price: 89 }],
    })
    await apiRequest(page, 'POST', `/sales-orders/${order.id}/status`, { action: 'submit', comment: '' })
    await relogin(page, FINANCE)
    await apiRequest(page, 'POST', `/sales-orders/${order.id}/status`, { action: 'approve', comment: '' })
    await relogin(page, ADMIN)
    const outbound = await apiRequest(page, 'POST', '/outbounds', { sales_order_id: order.id })
    await apiRequest(page, 'POST', `/outbounds/${outbound.id}/status`, { action: 'ship', comment: '' })
    const afterShip = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterShip, 'SKU-1001')).toBe(originalQty - 3)

    await page.goto('/#/sales-center?tab=returns')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建销售退货' })).toBeVisible()
    await page.getByRole('button', { name: '新建销售退货' }).click()
    await expect(page.locator('.document-workspace')).toBeVisible()
    await expect(page.locator('[data-test="return-order"]')).toHaveAttribute('data-orders-ready', '1')
    await chooseSelect(page, 'return-order', order.order_no)
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
    await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
    await expect(cell(page, 0, 'quantity')).toHaveText('3')
    await expect(cell(page, 0, 'remaining_qty')).toHaveText('3')
    await expect(cell(page, 0, 'return_qty')).toHaveText('3')
    await page.getByPlaceholder('例如：质量异常、规格不符、客户退回').fill('E2E 客户退货')
    await cell(page, 0, 'return_qty').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('2')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'return_qty')).toHaveText('2')
    await expect(page.locator('.summary-row')).toContainText('本次退货 2 件')
    await expect(page.locator('.summary-row')).toContainText('退货金额 ¥ 178.00')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'return-sales-pasted.png') })

    await page.locator('[data-test="create-return"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^SR\d+$/)
    const returnNo = (await page.locator('.workspace-no').textContent()).trim()
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('草稿')
    const list = await apiGet(page, `/returns/sales?keyword=${encodeURIComponent(returnNo)}&page=1&page_size=20`)
    expect(list.total).toBe(1)
    const doc = list.items[0]
    expect(doc.status).toBe('draft')
    expect(doc.total_amount).toBe(178)
    const detail = await apiGet(page, `/returns/sales/${doc.id}`)
    expect(detail.items.map((item) => [item.product_sku, item.quantity, item.unit_price])).toEqual([['SKU-1001', 2, 89]])
    expect(qtyOf(await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`), 'SKU-1001')).toBe(originalQty - 3)
    const returnWarehouseId = doc.warehouse_id
    expect(returnWarehouseId).toBeTruthy()
    const beforeReturnStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${returnWarehouseId}`)
    const beforeReturnQty = qtyOf(beforeReturnStock, 'SKU-1001')

    await page.locator('[data-test="confirm-return"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已确认')
    const confirmed = await apiGet(page, `/returns/sales/${doc.id}`)
    expect(confirmed.status).toBe('confirmed')
    expect(confirmed.confirmed_at).toBeTruthy()
    const afterReturn = await apiGet(page, `/transfers/source-stock?warehouse_id=${returnWarehouseId}`)
    expect(qtyOf(afterReturn, 'SKU-1001')).toBe(beforeReturnQty + 2)
    expect(qtyOf(await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`), 'SKU-1001')).toBe(originalQty - 3)
    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(returnNo)}&page=1&page_size=50`)
    const returnLogs = logs.items.filter((item) => item.biz_type === '销售退货入库' && item.ref_no === returnNo)
    expect(returnLogs).toHaveLength(1)
    expect(Math.abs(Number(returnLogs[0].change_qty))).toBe(2)
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'return-sales-confirmed.png') })
  })

  test('采购退货：已入库采购订单可退数量、草稿不改库存、确认后扣减库存与流水', async ({ page }) => {
    await login(page, ADMIN)
    const suppliers = await apiGet(page, '/suppliers/all')
    const products = await apiGet(page, '/products?keyword=RM-1001&page=1&page_size=20')
    const product = products.items.find((item) => item.sku === 'RM-1001')
    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const originalQty = qtyOf(beforeStock, 'RM-1001')

    const order = await apiRequest(page, 'POST', '/purchase-orders', {
      supplier_id: suppliers[0].id,
      tax_rate: 0,
      remark: 'E2E 采购退货源单',
      items: [{ product_id: product.id, quantity: 2, unit_price: 42 }],
    })
    await apiRequest(page, 'POST', `/purchase-orders/${order.id}/status`, { action: 'submit', comment: '' })
    await relogin(page, FINANCE)
    await apiRequest(page, 'POST', `/purchase-orders/${order.id}/status`, { action: 'approve', comment: '' })
    await relogin(page, ADMIN)
    await apiRequest(page, 'POST', `/purchase-orders/${order.id}/status`, { action: 'receive', comment: '' })
    const afterReceive = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterReceive, 'RM-1001')).toBe(originalQty + 2)

    await page.goto('/#/sales-center?tab=returns')
    await page.reload({ waitUntil: 'domcontentloaded' })
    await page.locator('.el-radio-button').filter({ hasText: '采购退货' }).click()
    await expect(page.getByRole('button', { name: '新建采购退货' })).toBeVisible()
    await page.getByRole('button', { name: '新建采购退货' }).click()
    await expect(page.locator('.document-workspace')).toBeVisible()
    await expect(page.locator('.document-workspace')).toContainText('采购退货单')
    await expect(page.locator('[data-test="return-order"]')).toHaveAttribute('data-orders-ready', '1')
    await chooseSelect(page, 'return-order', order.order_no)
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
    await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
    await expect(cell(page, 0, 'remaining_qty')).toHaveText('2')
    await expect(cell(page, 0, 'return_qty')).toHaveText('2')
    await page.getByPlaceholder('例如：质量异常、规格不符、客户退回').fill('E2E 供应批次不符')
    await cell(page, 0, 'return_qty').dblclick()
    const editor = page.locator('.spreadsheet-editor')
    await expect(editor).toBeVisible()
    await editor.fill('1')
    await page.keyboard.press('Enter')
    await expect(cell(page, 0, 'return_qty')).toHaveText('1')
    await expect(page.locator('.summary-row')).toContainText('退货金额 ¥ 42.00')
    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'return-purchase-pasted.png') })

    await page.locator('[data-test="create-return"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^PR\d+$/)
    const returnNo = (await page.locator('.workspace-no').textContent()).trim()
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('草稿')
    const list = await apiGet(page, `/returns/purchase?keyword=${encodeURIComponent(returnNo)}&page=1&page_size=20`)
    expect(list.total).toBe(1)
    const doc = list.items[0]
    expect(doc.status).toBe('draft')
    expect(doc.total_amount).toBe(42)
    expect(qtyOf(await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`), 'RM-1001')).toBe(originalQty + 2)

    await page.locator('[data-test="confirm-return"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已确认')
    const confirmed = await apiGet(page, `/returns/purchase/${doc.id}`)
    expect(confirmed.status).toBe('confirmed')
    expect(confirmed.confirmed_at).toBeTruthy()
    const afterReturn = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterReturn, 'RM-1001')).toBe(originalQty + 2 - 1)
    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(returnNo)}&page=1&page_size=50`)
    const returnLogs = logs.items.filter((item) => item.biz_type === '采购退货出库' && item.ref_no === returnNo)
    expect(returnLogs).toHaveLength(1)
    expect(Math.abs(Number(returnLogs[0].change_qty))).toBe(1)
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'return-purchase-confirmed.png') })
  })
})
