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

test('生产订单执行工作空间：BOM 计划预览、草稿下达、网格部分领料扣库存/流水、工序报工', async ({ page }) => {
  page.on('dialog', async (dialog) => dialog.accept())
  await login(page)
  const warehouses = await apiGet(page, '/warehouses/options')
  const main = warehouses.find((item) => item.is_default) || warehouses[0]
  const parent = await apiRequest(page, 'POST', '/products/quick', {
    name: 'E2E 混合生产成品',
    spec: '生产执行测试',
    unit: '件',
    product_type: 'finished_good',
    cost_price: 20,
    sale_price: 50,
  })
  const raw1 = (await apiGet(page, '/products?keyword=RM-1001&page=1&page_size=20')).items.find((item) => item.sku === 'RM-1001')
  const raw2 = (await apiGet(page, '/products?keyword=RM-2001&page=1&page_size=20')).items.find((item) => item.sku === 'RM-2001')
  const bom = await apiRequest(page, 'POST', '/boms', {
    product_id: parent.id,
    name: 'E2E 混合生产成品 BOM',
    version: 'V1.0',
    base_qty: 1,
    items: [
      { product_id: raw1.id, quantity: 2, loss_rate: 0 },
      { product_id: raw2.id, quantity: 1.5, loss_rate: 0 },
    ],
  })
  await apiRequest(page, 'POST', `/boms/${bom.id}/audit`, { action: 'submit', comment: '' })
  await apiRequest(page, 'POST', `/boms/${bom.id}/audit`, { action: 'approve', comment: '' })
  expect((await apiGet(page, `/boms/${bom.id}`)).audit_status).toBe('approved')
  const beforeStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  const beforeRaw1 = qtyOf(beforeStock, 'RM-1001')
  const beforeRaw2 = qtyOf(beforeStock, 'RM-2001')

  await page.goto('/#/production-center?tab=orders')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '新建生产订单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('[data-test="production-product"]')).toHaveAttribute('data-products-ready', '1')
  await chooseSelect(page, 'production-product', parent.sku)
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
  expect(await cell(page, 0, 'product_sku').textContent()).toBe('RM-1001')
  await expect(cell(page, 0, 'planned_demand')).toHaveText('2')
  await expect(cell(page, 1, 'planned_demand')).toHaveText('2')
  const quantityInput = page.locator('[data-test="production-quantity"] input')
  await quantityInput.fill('2')
  await quantityInput.press('Tab')
  await expect(cell(page, 0, 'planned_demand')).toHaveText('4')
  await expect(cell(page, 1, 'planned_demand')).toHaveText('3')
  await expect(page.locator('.summary-row')).toContainText('计划用料 2 行')
  await expect(page.locator('.summary-row')).toContainText('计划总需求 7')
  await page.getByPlaceholder('例如：生产备注 / 客户要求').fill('E2E 生产领料报工')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'production-planned.png') })

  await page.locator('[data-test="create-production"]').click()
  await expect(page.locator('.workspace-no')).toHaveText(/^MO\d+$/)
  const orderNo = (await page.locator('.workspace-no').textContent()).trim()
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('草稿')
  const list = await apiGet(page, `/production-orders?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=20`)
  expect(list.total).toBe(1)
  const orderId = list.items[0].id
  const draft = await apiGet(page, `/production-orders/${orderId}`)
  expect(draft.status).toBe('draft')
  expect(draft.product_id).toBe(parent.id)
  expect(draft.quantity).toBe(2)
  expect(draft.remark).toBe('E2E 生产领料报工')
  expect(draft.materials).toEqual([])

  await page.locator('[data-test="release-production"]').click()
  await confirmMessageBox(page)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已下达')
  await expect(page.locator('[data-test="production-issue-ready"]')).toHaveAttribute('data-ready', '1')
  const released = await apiGet(page, `/production-orders/${orderId}`)
  expect(released.status).toBe('released')
  expect(released.bom_id).toBe(bom.id)
  expect(released.materials.map((item) => [item.product_sku, item.required_qty, item.issued_qty])).toEqual([
    ['RM-1001', 4, 0],
    ['RM-2001', 3, 0],
  ])
  expect(released.process_total).toBeGreaterThan(0)
  expect(released.process_done).toBe(0)
  expect(released.processes[0].status).toBe('pending')
  const beforeIssueStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  expect(qtyOf(beforeIssueStock, 'RM-1001')).toBe(beforeRaw1)
  expect(qtyOf(beforeIssueStock, 'RM-2001')).toBe(beforeRaw2)
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
  await expect(cell(page, 0, 'product_sku')).toHaveText('RM-1001')
  await expect(cell(page, 0, 'issue_qty')).toHaveText('4')
  await expect(cell(page, 1, 'issue_qty')).toHaveText('3')

  // 部分领料：RM-1001 本次只领 2，RM-2001 领 3，真实扣库存与流水。
  await cell(page, 0, 'issue_qty').scrollIntoViewIfNeeded()
  await cell(page, 0, 'issue_qty').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('2')
  await page.keyboard.press('Enter')
  await expect(cell(page, 0, 'issue_qty')).toHaveText('2')
  await expect(page.locator('.summary-row')).toContainText('本次领料 5')
  await page.screenshot({ path: resolve(QA_DIR, 'production-issue-grid.png') })
  const issueFinished = page.waitForResponse(
    (response) => response.url().includes(`/api/production-orders/${orderId}/issue`) && response.request().method() === 'POST' && response.ok(),
  )
  await page.locator('[data-test="issue-production"]').click()
  await issueFinished
  await expect(page.locator('.el-message--success').last()).toContainText('领料已过账')
  await expect(page.locator('[data-test="production-issue-ready"]')).toHaveAttribute('data-ready', '1')
  await expect.poll(async () => (await apiGet(page, `/production-orders/${orderId}`)).materials[0].issued_qty).toBe(2)
  await expect(cell(page, 0, 'issued_qty')).toHaveText('2')
  await expect(cell(page, 0, 'remaining_qty')).toHaveText('2')
  await expect(cell(page, 1, 'issued_qty')).toHaveText('3')
  await expect(cell(page, 1, 'remaining_qty')).toHaveText('0')
  const afterIssue = await apiGet(page, `/production-orders/${orderId}`)
  expect(afterIssue.materials.map((item) => [item.product_sku, item.issued_qty, item.remaining_qty])).toEqual([
    ['RM-1001', 2, 2],
    ['RM-2001', 3, 0],
  ])
  const afterIssueStock = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
  expect(qtyOf(afterIssueStock, 'RM-1001')).toBe(beforeRaw1 - 2)
  expect(qtyOf(afterIssueStock, 'RM-2001')).toBe(beforeRaw2 - 3)
  const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(orderNo)}&page=1&page_size=50`)
  const issueLogs = logs.items.filter((item) => item.biz_type === '生产领料' && (item.ref_no === orderNo || String(item.reason || '').includes(orderNo)))
  expect(issueLogs).toHaveLength(2)
  expect(issueLogs.reduce((sum, item) => sum + Math.abs(Number(item.change_qty || 0)), 0)).toBe(5)

  // 工序报工下一步：真实 scanProcess，记录报工人/时间并触发既有 IPQC。
  await expect(page.locator('[data-test="report-production-process"]')).toBeVisible()
  const scanFinished = page.waitForResponse(
    (response) => response.url().includes(`/api/production-orders/${orderId}/processes/`) && response.url().endsWith('/scan') && response.request().method() === 'POST' && response.ok(),
  )
  await page.locator('[data-test="report-production-process"]').click()
  await confirmMessageBox(page)
  await scanFinished
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('生产中')
  await expect.poll(async () => (await apiGet(page, `/production-orders/${orderId}`)).process_done).toBe(1)
  const progress = await apiGet(page, `/production-orders/${orderId}`)
  expect(progress.status).toBe('in_progress')
  expect(progress.process_done).toBe(1)
  expect(progress.processes[0].status).toBe('completed')
  expect(progress.processes[0].operator).toBe('admin')
  expect(progress.processes[0].scanned_at).toBeTruthy()
  await expect(page.locator('.el-message-box')).toHaveCount(0)
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
  await page.screenshot({ path: resolve(QA_DIR, 'production-progress.png') })
})
