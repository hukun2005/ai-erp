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

test('销售出库网格：分批发货创建草稿、确认出库真实扣库存/流水、签收与超发校验', async ({ page }) => {
  page.on('dialog', async (dialog) => dialog.accept())
  await login(page, ADMIN)
  const customers = await apiGet(page, '/customers/all')
  const products = await apiGet(page, '/products?keyword=SKU-1001&page=1&page_size=20')
  const product = products.items.find((item) => item.sku === 'SKU-1001')
  expect(product).toBeTruthy()
  const warehouses = await apiGet(page, '/warehouses/options')
  const main = warehouses.find((item) => item.code === 'MAIN')
  const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  const beforeQty = qtyOf(beforeStock, 'SKU-1001')

  // 使用已验证的销售订单流程准备一张已确认订单（后续全部通过真实出库 UI 完成）。
  const order = await apiRequest(page, 'POST', '/sales-orders', {
    customer_id: customers[0].id,
    tax_rate: 0,
    discount_amount: 0,
    remark: 'E2E 销售出库库存闭环',
    items: [{ product_id: product.id, quantity: 3, unit_price: 89 }],
  })
  await apiRequest(page, 'POST', `/sales-orders/${order.id}/status`, { action: 'submit', comment: '' })
  await relogin(page, FINANCE)
  await apiRequest(page, 'POST', `/sales-orders/${order.id}/status`, { action: 'approve', comment: '' })
  expect((await apiGet(page, `/sales-orders/${order.id}`)).status).toBe('confirmed')
  const approvedStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  expect(qtyOf(approvedStock, 'SKU-1001')).toBe(beforeQty)

  await relogin(page, ADMIN)
  await page.goto('/#/sales-center?tab=outbounds')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await expect(page.locator('[data-test="new-outbound"]')).toBeVisible()
  await page.locator('[data-test="new-outbound"]').click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('[data-test="outbound-sales-order"]')).toHaveAttribute('data-orders-ready', '1')
  await chooseSelect(page, 'outbound-sales-order', order.order_no)
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
  await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
  await expect(cell(page, 0, 'quantity')).toHaveText('3')
  await expect(cell(page, 0, 'unshipped_quantity')).toHaveText('3')
  await expect(cell(page, 0, 'outbound_qty')).toHaveText('3')
  await expect(page.locator('.summary-row')).toContainText('本次出库 3 件')

  // 分批发货：本次出库改为 2 件，创建草稿后库存不变。
  await cell(page, 0, 'outbound_qty').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('2')
  await page.keyboard.press('Enter')
  await expect(cell(page, 0, 'outbound_qty')).toHaveText('2')
  await expect(page.locator('.summary-row')).toContainText('本次出库 2 件')
  await expect(page.locator('.summary-row')).toContainText('出库金额 ¥ 178.00')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'outbound-pasted.png') })

  await page.locator('[data-test="create-outbound"]').click()
  await expect(page.locator('.workspace-no')).toHaveText(/^OB\d+$/)
  const outboundNo = (await page.locator('.workspace-no').textContent()).trim()
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('待发货')
  let list = await apiGet(page, `/outbounds?keyword=${encodeURIComponent(outboundNo)}&page=1&page_size=20`)
  expect(list.total).toBe(1)
  const outbound = list.items[0]
  expect(outbound.status).toBe('draft')
  expect(Number(outbound.total_quantity)).toBe(2)
  expect(Number(outbound.total_amount)).toBe(178)
  const draftStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  expect(qtyOf(draftStock, 'SKU-1001')).toBe(beforeQty)
  const draftDetail = await apiGet(page, `/outbounds/${outbound.id}`)
  expect(draftDetail.items[0].quantity).toBe(2)

  // 确认出库：真实扣库存并写销售出库流水。
  await page.locator('[data-test="ship-outbound"]').click()
  await confirmMessageBox(page)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已出库')
  const shipped = await apiGet(page, `/outbounds/${outbound.id}`)
  expect(shipped.status).toBe('shipped')
  expect(shipped.shipped_at).toBeTruthy()
  const afterShip = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  expect(qtyOf(afterShip, 'SKU-1001')).toBe(beforeQty - 2)
  const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(outboundNo)}&page=1&page_size=50`)
  const shipLogs = logs.items.filter((item) => item.biz_type === '销售出库' && item.ref_no === outboundNo)
  expect(shipLogs).toHaveLength(1)
  expect(Math.abs(Number(shipLogs[0].change_qty))).toBe(2)
  const progress = await apiGet(page, `/outbounds/progress/${order.id}`)
  expect(progress.items[0].shipped_quantity).toBe(2)
  expect(progress.items[0].unshipped_quantity).toBe(1)
  await expect(page.locator('.el-message-box')).toHaveCount(0)
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
  await page.screenshot({ path: resolve(QA_DIR, 'outbound-shipped.png') })

  // 签收只留交付凭证，不重复扣库存。
  await page.locator('[data-test="sign-outbound"]').click()
  await confirmMessageBox(page)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已签收')
  const signed = await apiGet(page, `/outbounds/${outbound.id}`)
  expect(signed.status).toBe('signed')
  expect(signed.signed_at).toBeTruthy()
  const afterSign = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  expect(qtyOf(afterSign, 'SKU-1001')).toBe(beforeQty - 2)
  const logsAfterSign = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(outboundNo)}&page=1&page_size=50`)
  expect(logsAfterSign.items.filter((item) => item.biz_type === '销售出库' && item.ref_no === outboundNo)).toHaveLength(1)

  // 同一订单剩余 1 件可继续出库；超发即时校验拦截。
  await page.getByRole('button', { name: '返回列表' }).click()
  await expect(page.locator('[data-test="new-outbound"]')).toBeVisible()
  await page.locator('[data-test="new-outbound"]').click()
  await expect(page.locator('[data-test="outbound-sales-order"]')).toHaveAttribute('data-orders-ready', '1')
  await chooseSelect(page, 'outbound-sales-order', order.order_no)
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
  await expect(cell(page, 0, 'shipped_quantity')).toHaveText('2')
  await expect(cell(page, 0, 'unshipped_quantity')).toHaveText('1')
  await expect(cell(page, 0, 'outbound_qty')).toHaveText('1')
  await cell(page, 0, 'outbound_qty').dblclick()
  await expect(editor).toBeVisible()
  await editor.fill('5')
  await page.keyboard.press('Enter')
  await expect(cell(page, 0, 'outbound_qty')).toHaveClass(/is-error/)
  await expect(page.locator('.error-list')).toContainText('不能超过可发数量 1')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'outbound-validation.png') })
})
