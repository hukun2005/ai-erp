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

async function apiGet(page, path) {
  return page.evaluate(async (url) => {
    const response = await fetch(`/api${url}`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('erp_token')}` },
    })
    if (!response.ok) throw new Error(`${response.status} ${response.statusText} ${await response.text()}`)
    return response.json()
  }, path)
}

const cell = (page, row, column) =>
  page.locator(`.spreadsheet-cell[data-row="${row}"][data-col="${column}"]`)

async function openAdjustments(page) {
  await login(page, ADMIN)
  await page.goto('/#/warehouse-center?tab=adjustments')
  await expect(page.getByRole('button', { name: '新建调整单' })).toBeVisible()
  await expect(page.locator('.document-workspace')).toHaveCount(0)
}

async function openNewWorkspace(page) {
  await page.getByRole('button', { name: '新建调整单' }).click()
  await expect(page.locator('.document-workspace')).toBeVisible()
  await expect(page.locator('.workspace-no')).toHaveText('未保存')
  await expect(page.locator('.spreadsheet-table tbody tr').first()).toBeVisible()
}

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

function qtyOf(rows, sku) {
  return rows.filter((item) => item.product_sku === sku).reduce((sum, item) => sum + Number(item.quantity || 0), 0)
}

test.describe.serial('混合式电子表格 — 库存调整单真实闭环', () => {
  test('盘盈调整单：粘贴/自动补全/本地草稿恢复/保存只读草稿/过账增加库存与流水', async ({ page, context }) => {
    await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    page.on('dialog', async (dialog) => dialog.accept())
    await openAdjustments(page)
    await openNewWorkspace(page)
    await page.getByPlaceholder('如：盘点差异、报废、成本重估').fill('E2E 盘盈调整')

    const warehouses = await apiGet(page, '/warehouses/options')
    const main = warehouses.find((item) => item.code === 'MAIN')
    const before = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    const beforeOne = qtyOf(before, 'SKU-1001')
    const beforeTwo = qtyOf(before, 'SKU-1002')

    await cell(page, 0, 'product_sku').click()
    await pasteText(page, 'SKU-1001\t2\nSKU-1002\t1')
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
    await expect(cell(page, 1, 'product_name')).toContainText('不锈钢扳手 12寸')
    await expect(cell(page, 0, 'quantity')).toHaveText('2')
    await expect(cell(page, 1, 'quantity')).toHaveText('1')
    await expect(cell(page, 0, 'cost_price')).toHaveText('45')
    await expect(cell(page, 1, 'cost_price')).toHaveText('18')
    await expect(page.locator('.summary-row')).toContainText('金额影响 ¥ 108.00')
    await expect(page.locator('.summary-row')).toContainText('错误 0')

    await page.waitForFunction(() =>
      Object.keys(localStorage).some((key) => key.endsWith(':adjustment:new') && localStorage.getItem(key)?.includes('SKU-1002')),
    )
    await page.reload({ waitUntil: 'domcontentloaded' })
    await expect(page.getByRole('button', { name: '新建调整单' })).toBeVisible()
    let listBefore = await apiGet(page, '/stock-adjustments?page=1&page_size=20')
    expect(listBefore.total).toBe(0)
    await openNewWorkspace(page)
    await expect(page.locator('[data-test="restore-adjustment-local"]')).toBeVisible()
    await page.locator('[data-test="restore-adjustment-local"]').click()
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(2)
    await expect(cell(page, 0, 'product_sku')).toHaveText('SKU-1001')
    await expect(page.locator('.summary-row')).toContainText('金额影响 ¥ 108.00')

    mkdirSync(QA_DIR, { recursive: true })
    await page.screenshot({ path: resolve(QA_DIR, 'adjustment-gain-pasted.png') })

    await page.locator('[data-test="save-adjustment"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^ADJ\d+$/)
    const adjustNo = (await page.locator('.workspace-no').textContent()).trim()
    const list = await apiGet(page, `/stock-adjustments?keyword=${encodeURIComponent(adjustNo)}&page=1&page_size=20`)
    expect(list.total).toBe(1)
    const doc = list.items[0]
    expect(doc.status).toBe('draft')
    expect(doc.adjust_type).toBe('gain')
    expect(doc.reason).toBe('E2E 盘盈调整')
    expect(doc.total_amount).toBe(108)
    expect(doc.items.map((item) => [item.product_sku, item.quantity, item.unit_cost])).toEqual([
      ['SKU-1001', 2, 45],
      ['SKU-1002', 1, 18],
    ])
    await expect(page.locator('[data-test="save-adjustment"]')).toHaveCount(0)
    await expect(page.locator('.spreadsheet-root')).not.toHaveClass(/editable/)
    await expect(cell(page, 0, 'product_sku')).toBeVisible()
    const afterDraft = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterDraft, 'SKU-1001')).toBe(beforeOne)
    expect(qtyOf(afterDraft, 'SKU-1002')).toBe(beforeTwo)

    await page.locator('[data-test="post-adjustment"]').click()
    await confirmMessageBox(page)
    await expect(page.locator('.workspace-title-row .el-tag')).toHaveText('已过账')
    const posted = await apiGet(page, `/stock-adjustments/${doc.id}`)
    expect(posted.status).toBe('posted')
    expect(posted.posted_at).toBeTruthy()
    const afterPost = await apiGet(page, `/transfers/source-stock?warehouse_id=${main.id}`)
    expect(qtyOf(afterPost, 'SKU-1001')).toBe(beforeOne + 2)
    expect(qtyOf(afterPost, 'SKU-1002')).toBe(beforeTwo + 1)
    const logs = await apiGet(page, `/inventory/logs?keyword=${encodeURIComponent(adjustNo)}&page=1&page_size=50`)
    expect(logs.items.filter((item) => item.biz_type === '盘盈入库' && item.ref_no === adjustNo)).toHaveLength(2)
    await expect(page.locator('.el-message-box')).toHaveCount(0)
    await expect(page.locator('.el-message')).toHaveCount(0, { timeout: 6000 })
    await page.screenshot({ path: resolve(QA_DIR, 'adjustment-gain-posted.png') })
  })

  test('成本调整：切换类型后只可编辑调整后成本，粘贴/过账前草稿不改商品成本', async ({ page }) => {
    await openAdjustments(page)
    await openNewWorkspace(page)
    await chooseSelect(page, 'adjust-type', '成本调整')
    await page.getByPlaceholder('如：盘点差异、报废、成本重估').fill('E2E 成本重估草稿')
    await cell(page, 0, 'product_sku').click()
    await pasteText(page, 'SKU-1001\t47')
    await expect(page.locator('.spreadsheet-table tbody tr')).toHaveCount(1)
    await expect(cell(page, 0, 'product_name')).toContainText('工业级螺丝刀套装')
    await expect(cell(page, 0, 'unit_cost')).toHaveText('47')
    const stock = Number((await cell(page, 0, 'stock_qty').textContent()).trim())
    expect(stock).toBeGreaterThan(0)
    const expected = (47 - 45) * stock
    const money = `¥ ${Number(expected).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
    await expect(page.locator('.summary-row')).toContainText(`金额影响 ${money}`)
    await page.locator('[data-test="save-adjustment"]').click()
    await expect(page.locator('.workspace-no')).toHaveText(/^ADJ\d+$/)
    const adjustNo = (await page.locator('.workspace-no').textContent()).trim()
    const list = await apiGet(page, `/stock-adjustments?keyword=${encodeURIComponent(adjustNo)}&page=1&page_size=20`)
    const doc = list.items[0]
    expect(doc.adjust_type).toBe('cost')
    expect(doc.status).toBe('draft')
    expect(doc.total_amount).toBe(expected)
    expect(doc.items[0].quantity).toBe(0)
    expect(doc.items[0].unit_cost).toBe(47)
    const products = await apiGet(page, '/products?keyword=SKU-1001&page=1&page_size=20')
    const product = products.items.find((item) => item.sku === 'SKU-1001')
    expect(product.cost_price).toBe(45)
  })
})
