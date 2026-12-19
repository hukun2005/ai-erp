import { expect, test } from '@playwright/test'
import { mkdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ADMIN = { username: 'admin', password: 'admin123' }
const QA_DIR = resolve(fileURLToPath(new URL('.', import.meta.url)), '../../docs/qa/HYBRID_ERP')

async function login(page, account) {
  await page.goto('/#/login')
  await page.getByPlaceholder('用户名').fill(account.username)
  await page.getByPlaceholder('密码').fill(account.password)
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

async function pasteText(page, text) {
  await page.evaluate((value) => {
    const data = new DataTransfer()
    data.setData('text/plain', value)
    const root = document.querySelector('.spreadsheet-root')
    root.focus()
    root.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }))
  }, text)
}

async function confirmMessageBox(page) {
  const box = page.locator('.el-message-box__btns')
  await expect(box).toBeVisible()
  await box.locator('.el-button--primary').click()
}

test('BOM 网格：新建成品 BOM、两行粘贴自动补全、草稿 PUT 更新、提交审核与审核通过生效', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  page.on('dialog', async (dialog) => dialog.accept())
  await login(page, ADMIN)
  const parent = await apiRequest(page, 'POST', '/products/quick', {
    name: 'E2E 混合交互成品',
    spec: '表格测试规格',
    unit: '件',
    product_type: 'finished_good',
    cost_price: 50,
    sale_price: 100,
  })
  const beforeStock = await apiGet(page, `/products?keyword=${encodeURIComponent(parent.sku)}&page=1&page_size=20`)
  const parentStockBefore = Number(beforeStock.items.find((item) => item.id === parent.id)?.stock_qty || 0)

  await page.goto('/#/bom-center?tab=list')
  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.getByRole('button', { name: '新建 BOM' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('[data-test="bom-product"]')).toHaveAttribute('data-products-ready', '1')
  await chooseSelect(page, 'bom-product', parent.sku)
  await expect(page.getByPlaceholder('例如：工业级螺丝刀套装 BOM')).toHaveValue('E2E 混合交互成品 BOM')

  await cell(page, 0, 'product_sku').click()
  await pasteText(page, 'RM-1001\t2\t0.05\t下料\t钢板\nRM-2001\t1.5\t0\t\t纸张')
  await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
  await expect(cell(page, 0, 'product_name')).toContainText('冷轧钢板 Q235')
  await expect(cell(page, 1, 'product_name')).toContainText('原木浆纸张 70g')
  await expect(cell(page, 0, 'quantity')).toHaveText('2')
  await expect(cell(page, 1, 'quantity')).toHaveText('1.5')
  await expect(cell(page, 0, 'loss_rate')).toHaveText('0.05')
  await expect(cell(page, 0, 'process_name')).toHaveText('下料')
  await expect(page.locator('.summary-row')).toContainText('子件 2 行')
  await expect(page.locator('.summary-row')).toContainText('单位用量合计 3.5')
  await expect(page.locator('.summary-row')).toContainText('错误 0')
  mkdirSync(QA_DIR, { recursive: true })
  await page.screenshot({ path: resolve(QA_DIR, 'bom-pasted.png') })

  await page.locator('[data-test="save-bom"]').click()
  await expect(page.locator('.workspace-no')).toHaveText(/^BOM\d+$/)
  const bomNo = (await page.locator('.workspace-no').textContent()).trim()
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('草稿')
  const list = await apiGet(page, `/boms?keyword=${encodeURIComponent(bomNo)}&page=1&page_size=20`)
  expect(list.total).toBe(1)
  const bomRow = list.items[0]
  const detail = await apiGet(page, `/boms/${bomRow.id}`)
  expect(detail.product_id).toBe(parent.id)
  expect(detail.name).toBe('E2E 混合交互成品 BOM')
  expect(detail.audit_status).toBe('draft')
  expect(detail.status).toBe('inactive')
  expect(detail.items.map((item) => [item.product_sku, item.quantity, item.loss_rate, item.process_name])).toEqual([
    ['RM-1001', 2, 0.05, '下料'],
    ['RM-2001', 1.5, 0, ''],
  ])

  // 草稿 PUT 更新同一 id（不触发版本复制），再提交审核和审核通过。
  await cell(page, 0, 'quantity').dblclick()
  const editor = page.locator('.spreadsheet-editor')
  await expect(editor).toBeVisible()
  await editor.fill('2.5')
  await page.keyboard.press('Enter')
  await expect(cell(page, 0, 'quantity')).toHaveText('2.5')
  await expect(page.locator('.summary-row')).toContainText('单位用量合计 4')
  const updateFinished = page.waitForResponse(
    (response) => response.url().includes(`/api/boms/${detail.id}`) && response.request().method() === 'PUT' && response.ok(),
  )
  await page.locator('[data-test="save-bom"]').click()
  await updateFinished
  await expect(page.locator('.el-message--success').last()).toContainText(`BOM ${bomNo} 已保存为草稿`)
  const updated = await apiGet(page, `/boms/${detail.id}`)
  expect(updated.id).toBe(detail.id)
  expect(updated.audit_status).toBe('draft')
  expect(updated.items[0].quantity).toBe(2.5)

  await page.locator('[data-test="submit-bom"]').click()
  await confirmMessageBox(page)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('待审核')
  const pending = await apiGet(page, `/boms/${detail.id}`)
  expect(pending.audit_status).toBe('pending')
  expect(pending.status).toBe('inactive')
  await expect(page.locator('[data-test="save-bom"]')).toHaveCount(0)

  await page.locator('[data-test="approve-bom"]').click()
  await confirmMessageBox(page)
  await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已审核')
  const approved = await apiGet(page, `/boms/${detail.id}`)
  expect(approved.audit_status).toBe('approved')
  expect(approved.status).toBe('active')
  expect(approved.auditor).toBe('admin')
  expect(approved.audited_at).toBeTruthy()
  expect(approved.items[0].quantity).toBe(2.5)
  const after = await apiGet(page, `/products?keyword=${encodeURIComponent(parent.sku)}&page=1&page_size=20`)
  expect(Number(after.items.find((item) => item.id === parent.id)?.stock_qty || 0)).toBe(parentStockBefore)
  await expect(page.locator('.el-message-box')).toHaveCount(0)
  await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
  await page.screenshot({ path: resolve(QA_DIR, 'bom-approved.png') })
})
