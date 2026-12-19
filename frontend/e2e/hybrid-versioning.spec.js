import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(ADMIN.username)
  await page.getByPlaceholder('密码').fill(ADMIN.password)
  await page.getByRole('button', { name: '登 录' }).click()
  await expect(page).toHaveURL(/dashboard/, { timeout: 30_000 })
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
    try { data = text ? JSON.parse(text) : null } catch { data = text }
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

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

test('服务器草稿乐观锁：采购工作空间 409 冲突不覆盖他人更新，销售/入库/盘点 API 旧版本被拒且版本递增', async ({ page }) => {
  await login(page)
  const suppliers = await apiGet(page, '/suppliers/all')
  const customers = await apiGet(page, '/customers/all')
  const rawProduct = (await apiGet(page, '/products?keyword=RM-1001&page=1&page_size=20')).items.find((item) => item.sku === 'RM-1001')
  const finishedProduct = (await apiGet(page, '/products?keyword=SKU-1001&page=1&page_size=20')).items.find((item) => item.sku === 'SKU-1001')
  const main = (await apiGet(page, '/warehouses/options')).find((item) => item.is_default)

  // ---------- 采购工作空间 UI：加载 v1 → 修改；另一用户 PUT v1 成功 → UI 保存仍是 v1，后端 409 ----------
  const purchase = await apiOk(page, 'POST', '/purchase-orders', {
    supplier_id: suppliers[0].id,
    tax_rate: 0,
    remark: '乐观锁初始',
    items: [{ product_id: rawProduct.id, quantity: 2, unit_price: 42 }],
  })
  expect(purchase.row_version).toBe(1)
  await page.goto('/#/purchase-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const purchaseRow = page.locator('.el-table__row').filter({ hasText: purchase.order_no }).first()
  await expect(purchaseRow).toContainText('草稿')
  await purchaseRow.getByRole('button', { name: '编辑' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText(purchase.order_no)
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
  await expect(cell(page, 0, 'quantity')).toHaveText('2')
  await cell(page, 0, 'quantity').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('3')
  await page.keyboard.press('Enter')
  await expect(cell(page, 0, 'quantity')).toHaveText('3')

  const competing = await apiOk(page, 'PUT', `/purchase-orders/${purchase.id}`, {
    expected_version: 1,
    remark: '另一用户已更新',
    items: [{ product_id: rawProduct.id, quantity: 5, unit_price: 42 }],
  })
  expect(competing.row_version).toBe(2)
  expect(competing.remark).toBe('另一用户已更新')
  expect(competing.items[0].quantity).toBe(5)

  const conflictResponse = page.waitForResponse(
    (response) => response.url().includes(`/api/purchase-orders/${purchase.id}`) && response.request().method() === 'PUT',
  )
  await page.locator('[data-test="save-purchase"]').click()
  const conflict = await conflictResponse
  expect(conflict.status()).toBe(409)
  const conflictBody = await conflict.json()
  expect(conflictBody.detail).toContain('已被其他用户更新')
  await expect(page.locator('.el-message--error').last()).toContainText('已被其他用户更新')
  const afterConflict = await apiGet(page, `/purchase-orders/${purchase.id}`)
  expect(afterConflict.row_version).toBe(2)
  expect(afterConflict.remark).toBe('另一用户已更新')
  expect(afterConflict.items[0].quantity).toBe(5)
  expect(afterConflict.total_amount).toBe(210)
  // 冲突时本地输入仍保留在网格，未被服务器旧数据/他人数据覆盖；本地草稿也保留供恢复。
  await expect(cell(page, 0, 'quantity')).toHaveText('3')
  await page.waitForFunction(
    (orderId) => Object.entries(localStorage).some(([key, value]) =>
      key.endsWith(`:purchase:${orderId}`) && typeof value === 'string' && value.includes('"quantity":3')),
    purchase.id,
  )
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'version-conflict-purchase.png') })

  // ---------- 销售订单 API：成功更新版本1→2；旧版本再次更新409且不覆盖 ----------
  const sales = await apiOk(page, 'POST', '/sales-orders', {
    customer_id: customers[0].id,
    tax_rate: 0,
    discount_amount: 0,
    remark: '销售锁初始',
    items: [{ product_id: finishedProduct.id, quantity: 1, unit_price: 89 }],
  })
  expect(sales.row_version).toBe(1)
  const salesUpdated = await apiOk(page, 'PUT', `/sales-orders/${sales.id}`, {
    expected_version: 1,
    remark: '销售锁成功更新',
    items: [{ product_id: finishedProduct.id, quantity: 2, unit_price: 89 }],
  })
  expect(salesUpdated.row_version).toBe(2)
  const salesStale = await apiRequest(page, 'PUT', `/sales-orders/${sales.id}`, {
    expected_version: 1,
    remark: '销售旧版本覆盖',
    items: [{ product_id: finishedProduct.id, quantity: 9, unit_price: 89 }],
  })
  expect(salesStale.status).toBe(409)
  const salesAfter = await apiGet(page, `/sales-orders/${sales.id}`)
  expect(salesAfter.row_version).toBe(2)
  expect(salesAfter.remark).toBe('销售锁成功更新')
  expect(salesAfter.items[0].quantity).toBe(2)
  expect(salesAfter.total_amount).toBe(178)

  // ---------- 入库草稿 API ----------
  const inbound = await apiOk(page, 'POST', '/inbounds', {
    supplier_id: suppliers[0].id,
    warehouse_id: main.id,
    remark: '入库锁初始',
    items: [{ product_id: rawProduct.id, quantity: 1, unit_price: 42 }],
  })
  expect(inbound.row_version).toBe(1)
  const inboundBody = {
    supplier_id: suppliers[0].id,
    warehouse_id: main.id,
    items: [{ product_id: rawProduct.id, quantity: 1, unit_price: 42 }],
  }
  const inboundUpdated = await apiOk(page, 'PUT', `/inbounds/${inbound.id}`, { ...inboundBody, expected_version: 1, remark: '入库锁成功更新' })
  expect(inboundUpdated.row_version).toBe(2)
  const inboundStale = await apiRequest(page, 'PUT', `/inbounds/${inbound.id}`, { ...inboundBody, expected_version: 1, remark: '入库旧版本覆盖' })
  expect(inboundStale.status).toBe(409)
  const inboundAfter = await apiGet(page, `/inbounds/${inbound.id}`)
  expect(inboundAfter.row_version).toBe(2)
  expect(inboundAfter.remark).toBe('入库锁成功更新')

  // ---------- 盘点草稿 API ----------
  const stocktake = await apiOk(page, 'POST', '/stocktakes', { warehouse_id: main.id, remark: '盘点锁初始' })
  expect(stocktake.row_version).toBe(1)
  const item = stocktake.items[0]
  expect(item).toBeTruthy()
  const target = Number(item.actual_qty || 0) + 1
  const stocktakeUpdated = await apiOk(page, 'POST', `/stocktakes/${stocktake.id}/items`, {
    expected_version: 1,
    items: [{ item_id: item.id, actual_qty: target }],
  })
  expect(stocktakeUpdated.row_version).toBe(2)
  expect(stocktakeUpdated.items.find((row) => row.id === item.id).actual_qty).toBe(target)
  const stocktakeStale = await apiRequest(page, 'POST', `/stocktakes/${stocktake.id}/items`, {
    expected_version: 1,
    items: [{ item_id: item.id, actual_qty: target + 5 }],
  })
  expect(stocktakeStale.status).toBe(409)
  const stocktakeAfter = await apiGet(page, `/stocktakes/${stocktake.id}`)
  expect(stocktakeAfter.row_version).toBe(2)
  expect(stocktakeAfter.items.find((row) => row.id === item.id).actual_qty).toBe(target)
})
