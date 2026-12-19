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

async function pasteText(page, text) {
  await page.evaluate((value) => {
    const data = new DataTransfer()
    data.setData('text/plain', value)
    const root = document.querySelector('.spreadsheet-root')
    root.focus()
    root.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  }, text)
}

test('质量检验工作空间：采购入库自动 IQC、表格登记部分合格、后端判定 NCR 与冻结隔离', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  page.on('dialog', async (dialog) => dialog.accept())
  await login(page, ADMIN)
  const suppliers = await apiGet(page, '/suppliers/all')
  const product = (await apiGet(page, '/products?keyword=RM-1001&page=1&page_size=20')).items.find((item) => item.sku === 'RM-1001')
  const warehouses = await apiGet(page, '/warehouses/options')
  const main = warehouses.find((item) => item.is_default) || warehouses[0]
  const inbound = await apiRequest(page, 'POST', '/inbounds', {
    supplier_id: suppliers[0].id,
    warehouse_id: main.id,
    remark: 'E2E 质量检验源单',
    items: [{ product_id: product.id, quantity: 5, unit_price: 42 }],
  })
  await apiRequest(page, 'POST', `/inbounds/${inbound.id}/status`, { action: 'confirm', remark: '' })
  expect((await apiGet(page, `/inbounds/${inbound.id}`)).status).toBe('confirmed')
  const inspections = await apiGet(page, '/quality/inspections?result=pending&page=1&page_size=100')
  const inspectionRow = inspections.items.find((item) => item.source_no === inbound.inbound_no)
  expect(inspectionRow).toBeTruthy()
  const inspection = await apiGet(page, `/quality/inspections/${inspectionRow.id}`)
  expect(inspection.kind).toBe('iqc')
  expect(inspection.result).toBe('pending')
  expect(inspection.received_qty).toBe(5)

  await page.goto('/#/quality')
  await page.reload({ waitUntil: 'domcontentloaded' })
  const row = page.locator('.el-table__row').filter({ hasText: inbound.inbound_no }).first()
  await expect(row).toContainText('来料检验')
  await expect(row).toContainText('待检')
  await row.getByRole('button', { name: '表格检验' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText(inspection.inspection_no)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('待检')
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
  await expect(cell(page, 0, 'sample_qty')).toHaveText('5')
  await expect(cell(page, 0, 'qualified_qty')).toHaveText('5')
  await expect(cell(page, 0, 'unqualified_qty')).toHaveText('0')

  // 表格填写一行结果：抽检5、合格3、不合格2、备注、不合格原因，提交由后端判定。
  await cell(page, 0, 'sample_qty').click()
  await pasteText(page, '5\t3\t2\tE2E 抽检外观\tE2E 外观划伤')
  await expect(cell(page, 0, 'qualified_qty')).toHaveText('3')
  await expect(cell(page, 0, 'unqualified_qty')).toHaveText('2')
  await expect(cell(page, 0, 'remark')).toHaveText('E2E 抽检外观')
  await expect(cell(page, 0, 'ncr_reason')).toHaveText('E2E 外观划伤')
  await expect(page.locator('.summary-row')).toContainText('抽检 5')
  await expect(page.locator('.summary-row')).toContainText('合格 3')
  await expect(page.locator('.summary-row')).toContainText('不合格 2')
  await expect(page.locator('.summary-row')).toContainText('错误 0')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'quality-inspection-filled.png') })

  const submitFinished = page.waitForResponse(
    (response) => response.url().includes(`/api/quality/inspections/${inspection.id}/submit`) && response.request().method() === 'POST' && response.ok(),
  )
  await page.locator('[data-test="submit-quality-inspection"]').click()
  const response = await submitFinished
  const payload = await response.json()
  expect(payload.inspection.result).toBe('partial')
  expect(payload.inspection.release_status).toBe('held')
  expect(payload.inspection.sample_qty).toBe(5)
  expect(payload.inspection.qualified_qty).toBe(3)
  expect(payload.inspection.unqualified_qty).toBe(2)
  expect(payload.inspection.inspector).toBe('admin')
  expect(payload.inspection.inspected_at).toBeTruthy()
  expect(payload.ncr).toBeTruthy()
  expect(payload.ncr.qty).toBe(2)
  expect(payload.ncr.remaining_qty).toBe(2)
  expect(payload.ncr.isolation_status).toBeTruthy()
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('部分合格')
  await expect(page.locator('.el-alert--error').filter({ hasText: payload.ncr.ncr_no })).toBeVisible()
  const after = await apiGet(page, `/quality/inspections/${inspection.id}`)
  expect(after.result).toBe('partial')
  expect(after.release_status).toBe('held')
  expect(after.qualified_qty).toBe(3)
  expect(after.unqualified_qty).toBe(2)
  expect(after.remark).toBe('E2E 抽检外观')
  const ncrs = await apiGet(page, `/quality/ncrs?keyword=${encodeURIComponent(payload.ncr.ncr_no)}&page=1&page_size=20`)
  const ncr = ncrs.items.find((item) => item.ncr_no === payload.ncr.ncr_no)
  expect(ncr).toBeTruthy()
  expect(ncr.qty).toBe(2)
  expect(ncr.remaining_qty).toBe(2)
  expect(ncr.source_no).toBe(inbound.inbound_no)
  await expect(page.locator('[data-test="submit-quality-inspection"]')).toHaveCount(0)
  await expect(page.locator('.el-message-box')).toHaveCount(0)
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
  await page.screenshot({ path: resolve(QA_DIR, 'quality-inspection-submitted.png') })
})
